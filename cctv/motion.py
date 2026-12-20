"""Frame-differencing motion detector against a slowly adapting background."""
import cv2
import numpy as np


class MotionDetector:
    def __init__(self, sensitivity=5):
        self.set_sensitivity(sensitivity)
        self.bg = None

    def set_sensitivity(self, s):
        s = max(1, min(10, int(s)))
        # higher sensitivity -> smaller changed-area ratio triggers
        self.min_ratio = 0.02 / s
        self.pix_thresh = 30

    def update(self, frame):
        """Returns (motion: bool, changed_ratio: float)."""
        g = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
        g = cv2.GaussianBlur(g, (7, 7), 0).astype(np.float32)
        if self.bg is None:
            self.bg = g
            return False, 0.0
        diff = cv2.absdiff(g, self.bg)
        ratio = float((diff > self.pix_thresh).mean())
        cv2.accumulateWeighted(g, self.bg, 0.05)
        return ratio >= self.min_ratio, ratio

    def reset(self):
        self.bg = None
