# CCTV Control & Management System

Python (Flask + SQLite + OpenCV). Manage many IP cameras from one web dashboard: live view, recording,
motion events, PTZ, users with roles, alerts and an audit log. Includes a **simulated camera** so you can
run everything with no hardware.

## Features
- **Live view**: multi-camera grid, per-camera page, MJPEG stream, snapshot download
- **Cameras**: add/edit/disable from the UI. Drivers: `sim`, `rtsp` (any RTSP/HTTP stream, DVR/NVR channels), `onvif` (RTSP video + ONVIF PTZ)
- **Recording**: off / continuous / motion-triggered (3 s pre-roll, 8 s post-roll), 5-minute MP4 segments, H.264 re-encode when `ffmpeg` is installed (browser playback)
- **Motion detection** with per-camera sensitivity (1-10), snapshot saved with each event
- **Events**: motion, camera offline/online (auto-reconnect with backoff), acknowledge individually or all
- **PTZ**: pan/tilt/zoom, 255 presets (simulated driver + ONVIF)
- **Retention**: per-camera days; recordings can be **locked** to protect evidence; hourly cleanup
- **Users**: admin / operator (PTZ, ack, lock) / viewer (watch only); password hashing, login throttling, CSRF protection
- **Alerts**: JSON webhook for motion/offline/online
- **Audit log**: logins, downloads, camera/user changes, PTZ presets

## Quick start
```bash
pip install -r requirements.txt            # optional: waitress (production server), onvif-zeep (ONVIF PTZ)
python -m cctv init --demo                 # creates data/, admin user (password printed once), 4 simulated cameras
python -m cctv run                         # http://127.0.0.1:8080
```
Other commands: `python -m cctv create-user NAME ROLE`, `python -m cctv prune`. Tests: `pytest`.

## Adding a real camera
Admin > Cameras > driver `rtsp`, URL e.g. `rtsp://192.168.1.20:554/Streaming/Channels/101`
(Hikvision) or `rtsp://192.168.1.20:554/cam/realmonitor?channel=1&subtype=0` (Dahua), with the camera's
username and password in the separate fields. For ONVIF PTZ use driver `onvif` (same URL; add `#onvif=8000` if the ONVIF port isn't 80).

## Configuration (environment variables)
`CCTV_DATA_DIR` (data), `CCTV_REC_DIR` (recordings location, e.g. a big disk), `CCTV_HOST` (127.0.0.1), `CCTV_PORT` (8080),
`CCTV_FPS` (10), `CCTV_SEGMENT_SECONDS` (300), `CCTV_FFMPEG` (1), `CCTV_ADMIN_PASSWORD` (initial admin password).

## Security notes
- Binds to localhost by default. To expose it, put it behind HTTPS (Nginx/Caddy reverse proxy) - logins and streams are otherwise unencrypted.
- Camera passwords are stored in plain text in `data/cctv.db` (they must be sent to the camera); the file is chmod 600. Protect the data directory and back it up securely.
- Use strong, unique credentials on the cameras themselves and keep them off the public internet.
- Only monitor places where you have the right to; many jurisdictions (including Kenya's Data Protection Act) require signage and lawful handling of footage.

## Layout
`cctv/drivers/` camera drivers - `motion.py` detector - `recorder.py` segments/retention - `manager.py` per-camera workers - `web/` UI and API - `tests/`
