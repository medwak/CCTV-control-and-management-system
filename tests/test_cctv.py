import re
import time
import pytest
from werkzeug.security import generate_password_hash
from cctv.config import Config
from cctv.db import DB
from cctv.drivers.sim import SimDriver
from cctv.manager import CameraManager
from cctv.motion import MotionDetector
from cctv.recorder import apply_retention
from cctv.web.app import create_app


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CCTV_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CCTV_FPS", "20")
    monkeypatch.setenv("CCTV_FFMPEG", "0")
    cfg = Config(); cfg.ensure_dirs()
    db = DB(cfg.db_path); db.init()
    for n, r in (("admin", "admin"), ("op", "operator"), ("view", "viewer")):
        db.x("INSERT INTO users(username,pw_hash,role,created) VALUES(?,?,?,?)",
             (n, generate_password_hash("password123"), r, time.time()))
    mgr = CameraManager(db, cfg)
    app = create_app(db, cfg, mgr)
    yield cfg, db, mgr, app
    mgr.shutdown()


def login(app, user):
    c = app.test_client()
    page = c.get("/login").get_data(as_text=True)
    tok = re.search(r'name="csrf" value="(\w+)"', page).group(1)
    r = c.post("/login", data={"username": user, "password": "password123", "csrf": tok})
    assert r.status_code == 302
    return c


def csrf(c):
    return re.search(r'name=csrf content="?(\w+)', c.get("/").get_data(as_text=True).replace('"', "")).group(1)


def add_cam(db, **kw):
    d = dict(name="Cam", location="", driver="sim", url="", username="", password="", enabled=1,
             record_mode="motion", motion_sensitivity=5, retention_days=14, created=time.time())
    d.update(kw)
    return db.x(
        "INSERT INTO cameras(name,location,driver,url,username,password,enabled,record_mode,motion_sensitivity,"
        "retention_days,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (d["name"], d["location"], d["driver"], d["url"], d["username"], d["password"], d["enabled"],
         d["record_mode"], d["motion_sensitivity"], d["retention_days"], d["created"]))


def test_sim_driver_ptz_changes_view():
    d = SimDriver(seed=1)
    a = d.read()
    d.ptz_move(1, 0, 0); time.sleep(0.3); d.read(); d.ptz_stop()
    assert d.ptz_state()["pan"] > 0.5
    d.ptz_set_preset(2); d.pan = 0.1; d.ptz_goto_preset(2)
    assert d.pan > 0.5 and a.shape == (360, 640, 3)


def test_motion_detector_triggers_on_change():
    import numpy as np
    m = MotionDetector(5)
    still = np.full((360, 640, 3), 80, np.uint8)
    assert m.update(still)[0] is False
    assert m.update(still)[0] is False
    moved = still.copy(); moved[100:300, 100:400] = 255
    assert m.update(moved)[0] is True


def test_auth_required_and_roles(env):
    cfg, db, mgr, app = env
    c = app.test_client()
    assert c.get("/").status_code == 302
    assert c.get("/api/cameras").status_code == 401
    v = login(app, "view")
    assert v.get("/").status_code == 200
    assert v.get("/admin/users").status_code == 403
    assert v.post("/api/cameras/1/ptz", json={"action": "stop"}).status_code in (400, 403)  # CSRF or role
    assert login(app, "admin").get("/admin/users").status_code == 200


def test_csrf_enforced(env):
    cfg, db, mgr, app = env
    cid = add_cam(db)
    a = login(app, "admin")
    assert a.post(f"/admin/cameras/{cid}/delete").status_code == 400


def test_bad_login_and_throttle(env):
    cfg, db, mgr, app = env
    c = app.test_client()
    tok = re.search(r'name="csrf" value="(\w+)"', c.get("/login").get_data(as_text=True)).group(1)
    codes = [c.post("/login", data={"username": "admin", "password": "x", "csrf": tok}).status_code for _ in range(7)]
    assert codes[0] == 200 and codes[-1] == 429


def test_camera_validation(env):
    cfg, db, mgr, app = env
    a = login(app, "admin"); t = csrf(a)
    r = a.post("/admin/cameras/save", data={"csrf": t, "name": "X", "driver": "rtsp", "url": "file:///etc/passwd",
                                           "record_mode": "off", "motion_sensitivity": 5, "retention_days": 7})
    assert r.status_code == 302 and db.q("SELECT * FROM cameras") == []
    a.post("/admin/cameras/save", data={"csrf": t, "name": "OK", "driver": "sim", "record_mode": "off",
                                        "motion_sensitivity": 5, "retention_days": 7, "enabled": "1"})
    assert len(db.q("SELECT * FROM cameras")) == 1


def test_live_stream_ptz_and_record(env):
    cfg, db, mgr, app = env
    cid = add_cam(db, record_mode="continuous")
    mgr.start()
    time.sleep(2.0)
    assert mgr.status(cid)["online"]
    op = login(app, "op"); t = csrf(op)
    assert op.get(f"/snapshot/{cid}.jpg").data[:2] == b"\xff\xd8"
    r = op.post(f"/api/cameras/{cid}/ptz", json={"action": "move", "pan": 1, "tilt": 0, "zoom": 0},
                headers={"X-CSRF-Token": t})
    assert r.status_code == 200 and r.json["ok"]
    assert op.post(f"/api/cameras/{cid}/ptz", json={"action": "bogus"}, headers={"X-CSRF-Token": t}).status_code == 400
    mgr.stop_camera(cid)  # closes the recording
    rec = db.q("SELECT * FROM recordings")
    assert rec and rec[0]["ended"] and rec[0]["size"] > 0
    f = op.get(f"/recordings/{rec[0]['id']}/file")
    assert f.status_code == 200 and f.mimetype == "video/mp4"


def test_offline_event_and_recovery(env):
    cfg, db, mgr, app = env
    cid = add_cam(db, url="fail", record_mode="off")
    mgr.start()
    time.sleep(0.2)
    # failures back off 2,3,4,5s...; speed up by shortening wait: just check worker marked offline eventually
    deadline = time.time() + 20
    while time.time() < deadline and not db.q("SELECT 1 FROM events WHERE kind='offline'"):
        time.sleep(0.5)
    assert db.q("SELECT 1 FROM events WHERE kind='offline'")


def test_retention_keeps_locked(env):
    cfg, db, mgr, app = env
    cid = add_cam(db, retention_days=1)
    old = time.time() - 5 * 86400
    for i, lock in enumerate((0, 1)):
        p = cfg.rec_dir / f"old{i}.mp4"; p.write_bytes(b"x")
        db.x("INSERT INTO recordings(camera_id,path,started,ended,locked) VALUES(?,?,?,?,?)", (cid, p.name, old, old + 5, lock))
    assert apply_retention(db, cfg) == 1
    assert len(db.q("SELECT * FROM recordings")) == 1 and (cfg.rec_dir / "old1.mp4").exists()


def test_path_traversal_blocked(env):
    cfg, db, mgr, app = env
    cid = add_cam(db)
    db.x("INSERT INTO recordings(camera_id,path,started,ended) VALUES(?,?,?,?)", (cid, "../../../etc/passwd", 1, 2))
    assert login(app, "admin").get("/recordings/1/file").status_code == 404
