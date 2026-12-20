"""Alert dispatch: webhook (JSON POST) configured in settings. Never blocks the camera loop."""
import json
import logging
import threading
import urllib.request

log = logging.getLogger("cctv.alerts")


def _post(url, payload):
    try:
        req = urllib.request.Request(url, json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception as e:
        log.warning("webhook failed: %s", type(e).__name__)


def dispatch(db, cam, kind, detail=""):
    url = db.get_setting("webhook_url")
    wanted = [k for k in db.get_setting("webhook_kinds", "motion,offline").split(",") if k]
    if not url or kind not in wanted or not url.startswith(("http://", "https://")):
        return
    payload = {"camera": cam["name"], "location": cam["location"], "kind": kind, "detail": detail}
    threading.Thread(target=_post, args=(url, payload), daemon=True).start()
