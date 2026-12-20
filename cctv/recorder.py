"""Segmented video recorder with a pre-roll buffer, DB indexing and retention."""
import collections
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
import cv2

log = logging.getLogger("cctv.recorder")


def _transcode_h264(path):
    """Re-encode mp4v -> H.264 so browsers can play it. Silent no-op if ffmpeg/libx264 missing."""
    if not shutil.which("ffmpeg"):
        return
    tmp = path.with_suffix(".h264.mp4")
    try:
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-c:v", "libx264",
                            "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", str(tmp)], capture_output=True, timeout=600)
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, path)
        elif tmp.exists():
            tmp.unlink()
    except (subprocess.SubprocessError, OSError):
        if tmp.exists():
            tmp.unlink(missing_ok=True)


class Recorder:
    def __init__(self, db, cfg, camera_id, fps):
        self.db, self.cfg, self.cid, self.fps = db, cfg, camera_id, max(1.0, fps)
        self.preroll = collections.deque(maxlen=int(self.fps * 3))
        self.writer = None
        self.row_id = None
        self.path = None
        self.started = 0.0
        self.trigger = "continuous"

    @property
    def active(self):
        return self.writer is not None

    def _open(self, frame, trigger):
        now = time.time()
        d = self.cfg.rec_dir / str(self.cid) / time.strftime("%Y-%m-%d", time.localtime(now))
        d.mkdir(parents=True, exist_ok=True)
        self.path = d / (time.strftime("%H%M%S", time.localtime(now)) + ".mp4")
        h, w = frame.shape[:2]
        self.writer = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*"mp4v"), self.fps, (w, h))
        if not self.writer.isOpened():
            self.writer = None
            raise RuntimeError("cannot open video writer")
        self.started, self.trigger = now, trigger
        self.row_id = self.db.x(
            "INSERT INTO recordings(camera_id,path,started,trigger) VALUES(?,?,?,?)",
            (self.cid, str(self.path.relative_to(self.cfg.rec_dir)), now, trigger))
        for f in self.preroll:  # include the few seconds before the trigger
            self.writer.write(f)
        self.preroll.clear()

    def write(self, frame, want, trigger="continuous"):
        """Call for every frame. `want` says whether we should currently be recording."""
        if want:
            if self.writer is None:
                self._open(frame, trigger)
            elif time.time() - self.started >= self.cfg.segment_seconds:
                self.stop()
                self._open(frame, trigger)
            self.writer.write(frame)
        else:
            if self.writer is not None:
                self.stop()
            self.preroll.append(frame)

    def stop(self):
        if self.writer is None:
            return
        self.writer.release()
        self.writer = None
        path, rid = self.path, self.row_id
        if self.cfg.use_ffmpeg:
            _transcode_h264(path)
        size = path.stat().st_size if path.exists() else 0
        self.db.x("UPDATE recordings SET ended=?, size=? WHERE id=?", (time.time(), size, rid))


def apply_retention(db, cfg):
    """Delete unlocked recordings older than each camera's retention_days. Returns files removed."""
    removed = 0
    for cam in db.q("SELECT id, retention_days FROM cameras"):
        cutoff = time.time() - cam["retention_days"] * 86400
        for r in db.q("SELECT id, path FROM recordings WHERE camera_id=? AND started<? AND locked=0 AND ended IS NOT NULL",
                      (cam["id"], cutoff)):
            _delete_file(cfg, r["path"])
            db.x("DELETE FROM recordings WHERE id=?", (r["id"],))
            removed += 1
    return removed


def _delete_file(cfg, rel):
    p = (cfg.rec_dir / rel).resolve()
    if cfg.rec_dir in p.parents:  # never delete outside the recordings dir
        p.unlink(missing_ok=True)


def delete_recording(db, cfg, rec_id):
    r = db.one("SELECT path FROM recordings WHERE id=?", (rec_id,))
    if r:
        _delete_file(cfg, r["path"])
        db.x("DELETE FROM recordings WHERE id=?", (rec_id,))
    return bool(r)


def disk_usage(cfg):
    u = shutil.disk_usage(cfg.rec_dir)
    return {"total": u.total, "used": u.used, "free": u.free}
