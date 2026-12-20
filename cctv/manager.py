"""CameraManager: one worker thread per enabled camera. Grabs frames, detects motion,
records, raises events, auto-reconnects, and serves latest JPEGs to the web layer."""
import logging
import threading
import time
import cv2
from . import alerts
from .drivers import make_driver, DriverError
from .motion import MotionDetector
from .recorder import Recorder, apply_retention

log = logging.getLogger("cctv.manager")
MOTION_HOLD = 8          # seconds to keep recording after last motion
MOTION_EVENT_GAP = 30    # min seconds between motion events per camera
OFFLINE_AFTER = 5        # consecutive failures before 'offline'


class Worker(threading.Thread):
    def __init__(self, mgr, cam):
        super().__init__(daemon=True, name=f"cam{cam['id']}")
        self.mgr, self.cam = mgr, cam
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()
        self.jpeg = None
        self.online = False
        self.fps = 0.0
        self.motion_now = False
        self.driver = None
        self.ptz_lock = threading.Lock()

    def snapshot_file(self, frame):
        p = self.mgr.cfg.snap_dir / f"{self.cam['id']}_{int(time.time())}.jpg"
        cv2.imwrite(str(p), frame)
        return p.name

    def run(self):
        db, cfg, cam = self.mgr.db, self.mgr.cfg, self.cam
        det = MotionDetector(cam["motion_sensitivity"])
        rec = Recorder(db, cfg, cam["id"], cfg.target_fps)
        period = 1.0 / cfg.target_fps
        fails, last_motion, last_event, frames, t_fps = 0, 0.0, 0.0, 0, time.time()
        while not self.stop_flag.is_set():
            t0 = time.time()
            try:
                if self.driver is None:
                    self.driver = make_driver(cam)
                    self.driver.open()
                frame = self.driver.read()
            except DriverError as e:
                fails += 1
                if self.driver is not None:
                    try:
                        self.driver.close()
                    except Exception:
                        pass
                if fails == OFFLINE_AFTER:
                    self.online = False
                    db.add_event(cam["id"], "offline", str(e)[:200])
                    alerts.dispatch(db, cam, "offline", str(e)[:200])
                    rec.stop()
                if fails >= OFFLINE_AFTER:
                    det.reset()
                self.stop_flag.wait(min(30, 1 + fails))   # backoff
                continue
            except Exception:
                log.exception("camera %s crashed in driver", cam["id"])
                self.driver = None
                self.stop_flag.wait(5)
                continue
            if fails >= OFFLINE_AFTER:
                db.add_event(cam["id"], "online", "camera reconnected")
                alerts.dispatch(db, cam, "online")
            fails, self.online = 0, True

            now = time.time()
            moving, ratio = det.update(frame)
            self.motion_now = moving
            if moving:
                last_motion = now
                if now - last_event > MOTION_EVENT_GAP:
                    last_event = now
                    snap = self.snapshot_file(frame)
                    db.add_event(cam["id"], "motion", f"changed area {ratio*100:.1f}%", snap)
                    alerts.dispatch(db, cam, "motion", f"{ratio*100:.1f}%")
            mode = cam["record_mode"]
            try:
                if mode == "continuous":
                    rec.write(frame, True, "continuous")
                elif mode == "motion":
                    rec.write(frame, now - last_motion < MOTION_HOLD and last_motion > 0, "motion")
                else:
                    rec.write(frame, False)
            except Exception:
                log.exception("recording failed on camera %s", cam["id"])

            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok:
                with self.lock:
                    self.jpeg = buf.tobytes()
            frames += 1
            if now - t_fps >= 2:
                self.fps, frames, t_fps = frames / (now - t_fps), 0, now
            self.stop_flag.wait(max(0, period - (time.time() - t0)))
        rec.stop()
        if self.driver:
            try:
                self.driver.close()
            except Exception:
                pass

    def stop(self):
        self.stop_flag.set()


class CameraManager:
    def __init__(self, db, cfg):
        self.db, self.cfg = db, cfg
        self.workers = {}
        self._lock = threading.Lock()
        self._janitor = None
        self._stop = threading.Event()

    def start(self):
        for cam in self.db.q("SELECT * FROM cameras WHERE enabled=1"):
            self.start_camera(cam)
        self._janitor = threading.Thread(target=self._janitor_loop, daemon=True)
        self._janitor.start()

    def _janitor_loop(self):
        while not self._stop.wait(3600):
            try:
                apply_retention(self.db, self.cfg)
            except Exception:
                log.exception("retention failed")

    def start_camera(self, cam):
        with self._lock:
            self.stop_camera(cam["id"], _locked=True)
            w = Worker(self, cam)
            self.workers[cam["id"]] = w
            w.start()

    def stop_camera(self, cid, _locked=False):
        w = self.workers.pop(cid, None)
        if w:
            w.stop()
            w.join(timeout=5)

    def reload_camera(self, cid):
        cam = self.db.one("SELECT * FROM cameras WHERE id=?", (cid,))
        if cam and cam["enabled"]:
            self.start_camera(cam)
        else:
            self.stop_camera(cid)

    def shutdown(self):
        self._stop.set()
        for cid in list(self.workers):
            self.stop_camera(cid)

    def status(self, cid):
        w = self.workers.get(cid)
        if not w:
            return {"running": False, "online": False, "fps": 0, "motion": False}
        return {"running": True, "online": w.online, "fps": round(w.fps, 1), "motion": w.motion_now,
                "ptz": bool(w.driver and w.driver.supports_ptz)}

    def jpeg(self, cid):
        w = self.workers.get(cid)
        if not w:
            return None
        with w.lock:
            return w.jpeg

    def ptz(self, cid, action, **kw):
        """action: move|stop|goto|set. Raises DriverError."""
        w = self.workers.get(cid)
        if not w or w.driver is None:
            raise DriverError("camera not connected")
        if not w.driver.supports_ptz:
            raise DriverError("camera has no PTZ")
        with w.ptz_lock:
            d = w.driver
            if action == "move":
                d.ptz_move(**kw)
            elif action == "stop":
                d.ptz_stop()
            elif action == "goto":
                d.ptz_goto_preset(kw["preset"])
            elif action == "set":
                d.ptz_set_preset(kw["preset"])
            else:
                raise DriverError("bad PTZ action")
            return d.ptz_state()
