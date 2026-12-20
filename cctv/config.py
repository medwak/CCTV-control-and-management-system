"""Runtime configuration, read from environment variables."""
import os
import secrets
from pathlib import Path


class Config:
    def __init__(self):
        self.data_dir = Path(os.environ.get("CCTV_DATA_DIR", "data")).resolve()
        self.db_path = self.data_dir / "cctv.db"
        self.rec_dir = Path(os.environ.get("CCTV_REC_DIR", self.data_dir / "recordings")).resolve()
        self.snap_dir = self.data_dir / "snapshots"
        self.host = os.environ.get("CCTV_HOST", "127.0.0.1")
        self.port = int(os.environ.get("CCTV_PORT", "8080"))
        self.segment_seconds = int(os.environ.get("CCTV_SEGMENT_SECONDS", "300"))
        self.target_fps = float(os.environ.get("CCTV_FPS", "10"))
        self.use_ffmpeg = os.environ.get("CCTV_FFMPEG", "1") == "1"

    def ensure_dirs(self):
        for d in (self.data_dir, self.rec_dir, self.snap_dir):
            d.mkdir(parents=True, exist_ok=True)

    def secret_key(self):
        """Persistent random secret for sessions."""
        self.ensure_dirs()
        p = self.data_dir / "secret.key"
        if not p.exists():
            p.write_text(secrets.token_hex(32))
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass
        return p.read_text().strip()
