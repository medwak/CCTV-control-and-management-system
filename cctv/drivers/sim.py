"""Simulated camera: synthetic scene with moving 'people' and a PTZ lens.
Lets you run and test the whole system without any hardware."""
import time
import numpy as np
import cv2
from .base import CameraDriver, DriverError

WORLD_W, WORLD_H = 1280, 720
VIEW_W, VIEW_H = 640, 360


class SimDriver(CameraDriver):
    supports_ptz = True

    def __init__(self, name="sim", seed=0, fail=False, **_):
        self.name = name
        self.rng = np.random.default_rng(seed)
        self.fail = fail
        self.pan = 0.5      # 0..1 across world
        self.tilt = 0.5
        self.zoom = 0.0     # 0..1
        self.v = (0.0, 0.0, 0.0)
        self.presets = {}
        self.t0 = time.time()
        self.last = self.t0
        self.actors = []
        self.next_actor = self.t0 + 3
        self.world = self._make_world(seed)

    def _make_world(self, seed):
        w = np.zeros((WORLD_H, WORLD_W, 3), np.uint8)
        for y in range(WORLD_H):
            w[y, :] = (60 + y // 8, 55 + y // 10, 50)
        rng = np.random.default_rng(seed + 100)
        for _ in range(14):  # static background objects
            x, y = int(rng.integers(0, WORLD_W - 120)), int(rng.integers(200, WORLD_H - 80))
            cv2.rectangle(w, (x, y), (x + int(rng.integers(40, 120)), y + int(rng.integers(30, 70))),
                          tuple(int(c) for c in rng.integers(40, 160, 3)), -1)
        cv2.line(w, (0, 400), (WORLD_W, 400), (200, 200, 200), 2)
        return w

    def _step(self):
        now = time.time()
        dt = min(now - self.last, 0.5)
        self.last = now
        vp, vt, vz = self.v
        self.pan = min(1, max(0, self.pan + vp * dt * 0.3))
        self.tilt = min(1, max(0, self.tilt + vt * dt * 0.3))
        self.zoom = min(1, max(0, self.zoom + vz * dt * 0.3))
        if now >= self.next_actor:  # spawn a walker every so often
            self.actors.append({"x": -40.0, "y": float(self.rng.integers(380, 600)),
                                "vx": float(self.rng.uniform(80, 200))})
            self.next_actor = now + float(self.rng.uniform(6, 14))
        for a in self.actors:
            a["x"] += a["vx"] * dt
        self.actors = [a for a in self.actors if a["x"] < WORLD_W + 40]
        return now

    def read(self):
        if self.fail:
            raise DriverError("simulated failure")
        now = self._step()
        scene = self.world.copy()
        for a in self.actors:
            x, y = int(a["x"]), int(a["y"])
            cv2.rectangle(scene, (x, y - 80), (x + 30, y), (40, 40, 220), -1)
            cv2.circle(scene, (x + 15, y - 95), 14, (170, 200, 240), -1)
        scale = 1.0 - 0.6 * self.zoom
        vw, vh = int(WORLD_W * scale * VIEW_W / WORLD_W * 2), int(WORLD_H * scale * VIEW_H / WORLD_H * 2)
        vw, vh = min(vw, WORLD_W), min(vh, WORLD_H)
        x0 = int((WORLD_W - vw) * self.pan)
        y0 = int((WORLD_H - vh) * self.tilt)
        view = cv2.resize(scene[y0:y0 + vh, x0:x0 + vw], (VIEW_W, VIEW_H))
        noise = self.rng.integers(-3, 4, view.shape, dtype=np.int16)
        view = np.clip(view.astype(np.int16) + noise, 0, 255).astype(np.uint8)
        cv2.putText(view, f"{self.name}  SIM", (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.putText(view, time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
                    (10, VIEW_H - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
        return view

    def ptz_move(self, pan=0.0, tilt=0.0, zoom=0.0):
        self.v = (float(pan), float(tilt), float(zoom))

    def ptz_stop(self):
        self.v = (0.0, 0.0, 0.0)

    def ptz_set_preset(self, n):
        self.presets[int(n)] = (self.pan, self.tilt, self.zoom)

    def ptz_goto_preset(self, n):
        p = self.presets.get(int(n))
        if not p:
            raise DriverError(f"preset {n} not set")
        self.pan, self.tilt, self.zoom = p

    def ptz_state(self):
        return {"pan": round(self.pan, 3), "tilt": round(self.tilt, 3), "zoom": round(self.zoom, 3),
                "presets": sorted(self.presets)}
