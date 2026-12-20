"""RTSP/HTTP stream driver using OpenCV (FFmpeg backend). Works with most IP cameras and DVR/NVRs."""
import os
from urllib.parse import urlsplit, urlunsplit, quote
import cv2
from .base import CameraDriver, DriverError


def with_credentials(url, user, password):
    """Inject credentials into the URL, URL-encoded. Never log the result."""
    if not user:
        return url
    p = urlsplit(url)
    if "@" in p.netloc:
        return url
    host = p.netloc
    return urlunsplit((p.scheme, f"{quote(user, safe='')}:{quote(password, safe='')}@{host}",
                       p.path, p.query, p.fragment))


class RtspDriver(CameraDriver):
    def __init__(self, url="", username="", password="", **_):
        if not url.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
            raise DriverError("RTSP driver needs an rtsp:// or http(s):// URL")
        self.url = with_credentials(url, username, password)
        self.cap = None

    def open(self):
        # TCP transport is far more reliable than UDP over Wi-Fi/WAN; 5s timeouts
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS",
                              "rtsp_transport;tcp|stimeout;5000000")
        self.cap = cv2.VideoCapture(self.url, cv2.CAP_FFMPEG)
        if not self.cap.isOpened():
            self.close()
            raise DriverError("cannot open stream")

    def read(self):
        if self.cap is None:
            self.open()
        ok, frame = self.cap.read()
        if not ok or frame is None:
            self.close()
            raise DriverError("stream read failed")
        return frame

    def close(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None
