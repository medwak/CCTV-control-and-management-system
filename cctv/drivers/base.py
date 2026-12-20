"""Camera driver interface. Frames are BGR numpy arrays."""


class DriverError(Exception):
    pass


class CameraDriver:
    supports_ptz = False

    def open(self):
        pass

    def read(self):
        """Return a BGR frame (numpy array) or raise DriverError."""
        raise NotImplementedError

    def close(self):
        pass

    # PTZ: pan/tilt/zoom are in -1..1 velocities; presets are small ints.
    def ptz_move(self, pan=0.0, tilt=0.0, zoom=0.0):
        raise DriverError("PTZ not supported")

    def ptz_stop(self):
        pass

    def ptz_goto_preset(self, n):
        raise DriverError("PTZ not supported")

    def ptz_set_preset(self, n):
        raise DriverError("PTZ not supported")

    def ptz_state(self):
        return {}
