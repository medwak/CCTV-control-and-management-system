from .base import CameraDriver, DriverError


def make_driver(cam):
    """Build a driver from a camera DB row."""
    kind = cam["driver"]
    if kind == "sim":
        from .sim import SimDriver
        return SimDriver(name=cam["name"], seed=cam["id"], fail=(cam["url"] == "fail"))
    if kind == "rtsp":
        from .rtsp import RtspDriver
        return RtspDriver(url=cam["url"], username=cam["username"], password=cam["password"])
    if kind == "onvif":
        from .onvif_ptz import OnvifDriver
        return OnvifDriver(url=cam["url"], username=cam["username"], password=cam["password"])
    raise DriverError(f"unknown driver {kind!r}")


DRIVERS = ("sim", "rtsp", "onvif")
