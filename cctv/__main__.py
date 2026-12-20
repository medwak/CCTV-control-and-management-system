"""Command line:  python -m cctv init [--demo] | run | create-user NAME ROLE | prune"""
import argparse
import getpass
import logging
import os
import secrets
import sys
import time
from werkzeug.security import generate_password_hash
from .config import Config
from .db import DB
from .manager import CameraManager
from .recorder import apply_retention


def setup():
    cfg = Config()
    cfg.ensure_dirs()
    db = DB(cfg.db_path)
    db.init()
    try:
        os.chmod(cfg.db_path, 0o600)  # DB holds camera passwords
    except OSError:
        pass
    return cfg, db


def seed_admin(db):
    if db.one("SELECT 1 FROM users LIMIT 1"):
        return None
    pw = os.environ.get("CCTV_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
    db.x("INSERT INTO users(username,pw_hash,role,created) VALUES('admin',?,'admin',?)",
         (generate_password_hash(pw), time.time()))
    return pw


def seed_demo(db):
    if db.one("SELECT 1 FROM cameras LIMIT 1"):
        return
    for name, loc in (("Front Gate", "Entrance"), ("Parking", "North lot"),
                      ("Reception", "Lobby"), ("Back Yard", "Rear")):
        db.x("INSERT INTO cameras(name,location,driver,record_mode,created) VALUES(?,?,?,?,?)",
             (name, loc, "sim", "motion", time.time()))


def main():
    ap = argparse.ArgumentParser(prog="cctv")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init"); i.add_argument("--demo", action="store_true", help="add 4 simulated cameras")
    sub.add_parser("run")
    sub.add_parser("prune")
    u = sub.add_parser("create-user"); u.add_argument("username"); u.add_argument("role", choices=["admin", "operator", "viewer"])
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg, db = setup()

    if a.cmd == "init":
        pw = seed_admin(db)
        if a.demo:
            seed_demo(db)
        if pw:
            print(f"Created user 'admin' with password: {pw}\n(change it in Users; shown only once)")
        print("Initialised", cfg.data_dir)
    elif a.cmd == "create-user":
        pw = getpass.getpass("Password (8+ chars): ")
        if len(pw) < 8:
            sys.exit("password too short")
        db.x("INSERT INTO users(username,pw_hash,role,created) VALUES(?,?,?,?)",
             (a.username, generate_password_hash(pw), a.role, time.time()))
        print("created")
    elif a.cmd == "prune":
        print("removed", apply_retention(db, cfg), "recordings")
    elif a.cmd == "run":
        from .web.app import create_app
        pw = seed_admin(db)
        if pw:
            print(f"First run: created user 'admin' with password: {pw}")
        mgr = CameraManager(db, cfg)
        mgr.start()
        app = create_app(db, cfg, mgr)
        print(f"Open http://{cfg.host}:{cfg.port}")
        try:
            try:
                from waitress import serve
                serve(app, host=cfg.host, port=cfg.port, threads=32)
            except ImportError:
                app.run(host=cfg.host, port=cfg.port, threaded=True)
        finally:
            mgr.shutdown()


if __name__ == "__main__":
    main()
