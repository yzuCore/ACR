"""Widgets that show the drawn pictures: any frame, and the living machine eye."""

from collections import deque
import os
import time

import numpy as np
from rich.color import Color
from rich.segment import Segment
from rich.style import Style
from textual.strip import Strip
from textual.widget import Widget

from ..art import machine_eye
from ..art.glyphs import to_frame
from ..art.metal import bloom
from .themes import VIEWPORT

DARK = np.array(Color.parse(VIEWPORT).triplet, np.int64)

MOODS = {  # state: (colour, shutter, how fast it lives)
    "ok": ((0.60, 0.42, 1.00), 0.80, 1.0),
    "paused": ((0.50, 0.50, 0.95), 0.45, 0.5),
    "unknown": ((0.50, 0.48, 0.62), 0.30, 0.6),
    "degraded": ((1.00, 0.62, 0.20), 0.62, 1.4),
    "down": ((1.00, 0.20, 0.26), 0.50, 1.8),
}


def cell_aspect():
    """How much taller than wide a character is. Most terminal fonts are close to 2."""
    try:
        return min(2.6, max(1.5, float(os.environ.get("ACTUALIC_CELL_ASPECT", "2.0"))))
    except ValueError:
        return 2.0


class Picture(Widget):
    """Shows a Frame. Runs of the same colour are joined, which is most of the work over SSH."""

    DEFAULT_CSS = "Picture { width: 1fr; height: 1fr; }"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.strips, self.styles_made = [], {}
        self.blank_style = Style(bgcolor=VIEWPORT)

    def show(self, frame, drop=3):
        rgb = (frame.rgb >> drop << drop).astype(np.int64)
        keys = (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]
        height, width = keys.shape
        # A space shows only what's behind it, so it takes its neighbour's colour and the run carries on.
        last = np.where(frame.chars == " ", 0, np.arange(width))
        np.maximum.accumulate(last, axis=1, out=last)
        keys = np.take_along_axis(keys, last, axis=1)
        behind = np.broadcast_to(DARK, (*keys.shape, 3))
        if frame.bg is not None:
            behind = np.minimum(255, behind + (frame.bg.astype(np.int64) >> 3 << 3))
        keys = keys | (behind[..., 0] << 40) | (behind[..., 1] << 32) | (behind[..., 2] << 24)
        strips = []
        for y in range(height):
            row, text = keys[y], "".join(frame.chars[y])
            cuts = [0, *(np.flatnonzero(row[1:] != row[:-1]) + 1).tolist(), width]
            strips.append(Strip([Segment(text[a:b], self.style_for(int(row[a]))) for a, b in zip(cuts, cuts[1:])], width))
        self.strips = strips
        self.refresh()

    def style_for(self, key):
        style = self.styles_made.get(key)
        if style is None:
            if len(self.styles_made) > 16384:
                self.styles_made.clear()
            front, back = key & 0xFFFFFF, key >> 24
            style = self.styles_made[key] = Style(color=Color.from_rgb(front >> 16, front >> 8 & 255, front & 255),
                                                  bgcolor=Color.from_rgb(back >> 16, back >> 8 & 255, back & 255))
        return style

    def render_line(self, y):
        width = self.size.width
        if y < len(self.strips) and self.strips[y].cell_length == width:
            return self.strips[y]
        return Strip.blank(width, self.blank_style)


class EyeView(Picture):
    """The machine eye, whose colour and shutter follow the worst state being watched."""

    DEFAULT_CSS = "EyeView { width: 1fr; height: 1fr; }"

    def __init__(self, motion="full", **kwargs):
        super().__init__(**kwargs)
        self.motion, self.state = motion, "unknown"
        self.tone = np.array(MOODS["unknown"][0], np.float32)
        self.shutter, self.gaze, self.aim = 0.05, [0.0, 0.0], (0.0, 0.0)
        self.t, self.looked, self.blinked = 0.0, 0.0, -9.0
        self.last, self.costs, self.fps, self.timer = time.monotonic(), deque(maxlen=24), 15, None
        self.rng = np.random.default_rng()

    def on_mount(self):
        self.pace(15)

    def pace(self, fps):
        if self.timer:
            self.timer.stop()
        self.fps = fps
        self.timer = self.set_interval(1 / fps if self.motion == "full" else 2, self.tick)

    def set_motion(self, motion):
        self.motion = motion
        self.pace(self.fps)

    def look(self, x, y):
        self.aim, self.looked = (max(-1, min(1, x)), max(-1, min(1, y))), self.t

    def blink(self):
        self.blinked = self.t

    def tick(self):
        if not self.size.width or not self.size.height or not self.is_on_screen:
            self.last = time.monotonic()
            return
        now = time.monotonic()
        step, self.last = min(0.25, now - self.last), now
        colour, open_to, speed = MOODS.get(self.state, MOODS["unknown"])
        if self.motion != "full":
            self.tone, self.shutter, self.gaze = np.array(colour, np.float32), open_to, [0.0, 0.0]
        else:
            self.t += step * speed
            k = 1 - np.exp(-step * 5)
            self.tone = self.tone + (np.array(colour, np.float32) - self.tone) * (k * 0.5)
            since = self.t - self.blinked
            shut = float(np.exp(-((since - 0.12) / 0.07) ** 2)) if since < 0.5 else 0.0
            self.shutter += (open_to - self.shutter) * k * 0.6
            if self.t - self.looked > 3.5:
                self.look(*(self.rng.uniform(-0.8, 0.8), self.rng.uniform(-0.5, 0.5)) if self.rng.random() < 0.6 else (0.0, 0.0))
                if self.rng.random() < 0.35:
                    self.blink()
            self.gaze = [self.gaze[i] + (self.aim[i] - self.gaze[i]) * k for i in (0, 1)]
            open_to = self.shutter * (1 - shut)
        started = time.perf_counter()
        self.show(self.draw(open_to))
        self.costs.append(time.perf_counter() - started)
        if self.motion == "full" and len(self.costs) == self.costs.maxlen and sum(self.costs) / len(self.costs) > 0.6 / self.fps and self.fps > 5:
            self.costs.clear()
            self.pace(max(5, self.fps - 4))

    def draw(self, shutter):
        width, height = self.size.width, self.size.height
        aspect = cell_aspect()
        x = ((np.arange(width * 2, dtype=np.float32) + 0.5) / 2 - width / 2)[None]
        y = (((np.arange(height * 3, dtype=np.float32) + 0.5) / 3 - height / 2) * aspect)[:, None]
        radius = min(0.30 * width, 0.33 * height * aspect)
        picture, _ = machine_eye.draw(x, y, radius, shutter=shutter, gaze=self.gaze, t=self.t, tone=self.tone, tunnel=0.25)
        return to_frame(np.clip(bloom(picture, 0.5), 0, 1), 0.46)

    def on_mouse_move(self, event):
        if self.size.width and self.size.height:
            self.look(2 * event.x / self.size.width - 1, 2 * event.y / self.size.height - 1)

    def on_click(self):
        self.blink()
