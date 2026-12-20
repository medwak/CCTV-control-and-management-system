"""RTSP video + ONVIF PTZ control. Requires:  pip install onvif-zeep
The `url` field is the RTSP URL; the ONVIF device is assumed at the same host, port 80
(override with 'onvif_port' via URL fragment, e.g. rtsp://host/stream#onvif=8000)."""
from urllib.parse import urlsplit
from .base import DriverError
from .rtsp import RtspDriver


class OnvifDriver(RtspDriver):
    supports_ptz = True

    def __init__(self, url="", username="", password="", **kw):
        super().__init__(url=url, username=username, password=password, **kw)
        p = urlsplit(url)
        self.host = p.hostname
        self.onvif_port = 80
        if p.fragment.startswith("onvif="):
            self.onvif_port = int(p.fragment[6:])
        self.user, self.pw = username, password
        self._ptz = self._profile = None

    def _connect(self):
        if self._ptz:
            return
        try:
            from onvif import ONVIFCamera
        except ImportError:
            raise DriverError("install onvif-zeep for ONVIF PTZ")
        try:
            cam = ONVIFCamera(self.host, self.onvif_port, self.user, self.pw)
            self._ptz = cam.create_ptz_service()
            self._profile = cam.create_media_service().GetProfiles()[0].token
        except Exception as e:
            raise DriverError(f"ONVIF connect failed: {type(e).__name__}")

    def ptz_move(self, pan=0.0, tilt=0.0, zoom=0.0):
        self._connect()
        req = self._ptz.create_type("ContinuousMove")
        req.ProfileToken = self._profile
        req.Velocity = {"PanTilt": {"x": pan, "y": tilt}, "Zoom": {"x": zoom}}
        self._ptz.ContinuousMove(req)

    def ptz_stop(self):
        self._connect()
        self._ptz.Stop({"ProfileToken": self._profile})

    def ptz_goto_preset(self, n):
        self._connect()
        self._ptz.GotoPreset({"ProfileToken": self._profile, "PresetToken": str(n)})

    def ptz_set_preset(self, n):
        self._connect()
        self._ptz.SetPreset({"ProfileToken": self._profile, "PresetToken": str(n)})
