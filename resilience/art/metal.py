"""Steel, heat and light: the materials the logo and the machine eye are made of."""

import math

import numpy as np

VIOLET = np.array([0.55, 0.34, 1.0], np.float32)
PALE = np.array([0.86, 0.80, 1.0], np.float32)
GUNMETAL = np.array([0.30, 0.30, 0.36], np.float32)
AMBER = np.array([1.0, 0.56, 0.12], np.float32)
EMERGENCY = np.array([1.0, 0.10, 0.07], np.float32)


def ss(low, high, x):
    k = np.clip((x - low) / (high - low), 0, 1)
    return k * k * (3 - 2 * k)


def heat(k):
    """The colour of glowing metal: 0 is cold, 1 is white-hot."""
    k = np.clip(np.asarray(k, np.float32), 0, 1)
    return np.stack([ss(0.02, 0.45, k) * 1.25, ss(0.25, 0.95, k) ** 1.3 * 1.05, ss(0.62, 1.0, k) ** 1.6], -1)


def steel(normal, place, high, hot, sweep, light=(-0.45, -0.62, 0.64), power=1.0):
    """Light brushed steel. `place` is (x, y) across the logo in widths, `sweep` a band of light's position."""
    grain = 0.5 + 0.5 * np.sin(place[:, 1] * 900 + 5 * np.sin(place[:, 0] * 40))
    facing = normal @ np.array(light, np.float32)
    # What the steel mirrors: a bright ceiling strip over a dark hall, which is what makes it read as metal.
    up = 2 * normal[:, 2] * normal[:, 1]
    across = 2 * normal[:, 2] * normal[:, 0]
    ceiling = np.exp(-((up + 0.55) / 0.22) ** 2) + 0.45 * np.exp(-((up + 0.05 + 0.5 * place[:, 1]) / 0.10) ** 2)
    violet = np.exp(-((across - 0.62) / 0.28) ** 2) + 0.55 * np.exp(-((up - 0.6) / 0.25) ** 2)
    band = np.exp(-((place[:, 0] + 0.55 * place[:, 1] - sweep) / 0.045) ** 2)
    base = GUNMETAL * (0.30 + 0.85 * np.clip(facing, 0, 1) + 0.10 * grain)[:, None]
    colour = base + PALE * (0.40 * ceiling * (0.7 + 0.3 * grain) + 0.50 * band)[:, None] + VIOLET * (0.55 * violet)[:, None]
    colour = colour * (np.clip(0.35 + 0.75 * high, 0.2, 1.15) * power)[:, None]
    hot = np.clip(hot, 0, 1)
    return colour * (1 - 0.85 * hot)[:, None] + heat(hot) * (0.35 + 0.75 * hot + 0.15 * grain * hot)[:, None]


def bloom(image, strength=0.55, reach=3):
    """Bright parts glow into what's around them."""
    if strength <= 0:
        return image
    rows, columns = image.shape[0] // 3 * 3, image.shape[1] // 2 * 2
    small = np.clip(image[:rows, :columns] - 0.35, 0, None).reshape(rows // 3, 3, columns // 2, 2, 3).mean((1, 3))
    for axis, wide in ((0, reach), (1, reach * 2)):
        for _ in range(2):
            pad = [(0, 0)] * 3
            pad[axis] = (wide + 1, wide)
            run = np.cumsum(np.pad(small, pad, mode="edge"), axis)
            ahead = [slice(None)] * 3
            behind = [slice(None)] * 3
            ahead[axis], behind[axis] = slice(2 * wide + 1, None), slice(None, -2 * wide - 1)
            small = (run[tuple(ahead)] - run[tuple(behind)]) / (2 * wide + 1)
    out = image.copy()
    out[:rows, :columns] += strength * small.repeat(3, 0).repeat(2, 1)
    return out


def turn(yaw, pitch=0.0, roll=0.0):
    cy, sy, cp, sp, cr, sr = (f(a) for a in (yaw, pitch, roll) for f in (math.cos, math.sin))
    return (np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], np.float32)
            @ np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]], np.float32)
            @ np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]], np.float32))