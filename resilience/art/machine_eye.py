"""The eye of Resilience: a steel housing, an iris of nine blades and a lens that looks at things."""

from math import tau

import numpy as np

from .metal import GUNMETAL, PALE, VIOLET, ss

BLADES = 9


def ring(value, centre, width):
    return np.exp(-((value - centre) / width) ** 2)


def brushed(phi, bevel, light=-2.2):
    """Metal turned on a lathe shines in two fans, like the back of a saucepan."""
    fan = np.abs(np.cos(phi - light)) ** 10 + 0.45 * np.abs(np.cos(phi - light - 1.1)) ** 16
    return 0.30 + 0.75 * fan + bevel * np.cos(phi - light) * 0.55


REACH = 1.46  # nothing is drawn further out than this many radii


def draw(x, y, radius, **how):
    """The eye as (picture, coverage), working only on the part of the picture it covers."""
    across, down = np.abs(x[0]) <= REACH * radius, np.abs(y[:, 0]) <= REACH * radius
    if across.all() and down.all() or not across.any() or not down.any():
        return draw_all(x, y, radius, **how)
    box = np.ix_(down, across)
    part, cover = draw_all(x[:, across], y[down], radius, **how)
    picture, coverage = np.zeros((len(y), x.shape[1], 3), np.float32), np.zeros((len(y), x.shape[1]), np.float32)
    picture[box], coverage[box] = part, cover
    return picture, coverage


def draw_all(x, y, radius, *, shutter=1.0, gaze=(0.0, 0.0), t=0.0, tone=VIOLET, glow=1.0, alarm=0.0, tunnel=0.0):
    """Returns (picture, coverage). x is (1, columns), y is (rows, 1), in the same units as radius.

    shutter: 0 shut, 1 wide open. tunnel: how fast the passage behind the pupil is flying past.
    """
    x, y = x / radius, y / radius
    r, phi = np.hypot(x, y), np.arctan2(y, x)
    tone = np.asarray(tone, np.float32)
    picture = np.zeros((*r.shape, 3), np.float32)

    # The mount: eight lugs on a turning collar, with bolts and amber warning notches.
    slow = t * 0.10
    lug = ss(-0.42, -0.30, np.cos(8 * (phi + slow)))
    outer = ss(1.43, 1.41, r) * ss(1.09, 1.11, r) * np.maximum(lug, ss(1.215, 1.20, r))
    edge = ring(r, 1.41, 0.02) - ring(r, 1.11, 0.025)
    bolt = np.hypot((r - 1.30) * 1.0, r * np.sin(((phi + slow + tau / 16) % (tau / 8)) - tau / 16))
    mount = GUNMETAL * (1.75 * brushed(phi, edge))[..., None]
    mount += PALE * (0.50 * ss(0.050, 0.030, bolt) * (0.6 + 0.4 * np.cos(phi + 2.2)) - 0.35 * ring(bolt, 0.062, 0.014))[..., None]
    picture += mount * outer[..., None]

    # A dial of lights, one lit segment chasing round it.
    place = (phi / tau * 72 - t * 2.4) % 1
    chase = 0.25 + 0.75 * ((phi / tau - t * 0.22) % 1) ** 5
    dial = ss(1.02, 1.03, r) * ss(1.09, 1.08, r) * (np.abs(place - 0.5) < 0.24)
    picture += (tone * (0.15 + 1.15 * chase * glow)[..., None]) * dial[..., None]

    # The collar the blades run in.
    collar = ss(0.855, 0.865, r) * ss(1.02, 1.01, r)
    lip = ring(r, 1.0, 0.018) + 0.8 * ring(r, 0.875, 0.015)
    notch = ((phi / tau * 36) % 1 < 0.10) * (r > 0.95)
    picture += (GUNMETAL * (1.9 * brushed(phi, lip) * (1 - 0.7 * notch))[..., None] + PALE * (0.45 * lip * np.clip(np.cos(phi + 2.2), 0, 1))[..., None]) * collar[..., None]

    inside = r < 0.862
    hole = 0.015 + 0.70 * float(np.clip(shutter, 0, 1)) ** 0.8
    swing = 1.15 * (1 - shutter)
    sector = (phi + swing) % (tau / BLADES) - tau / (2 * BLADES)
    gap = r * np.cos(sector) / np.cos(tau / (2 * BLADES))  # distance to the polygon the blades leave open
    blade = (phi + swing + 0.9 * (r - hole)) * BLADES / tau
    part = blade % 1
    tilt = np.floor(blade)
    shine = 0.28 + 0.42 * part + 0.35 * np.abs(np.cos(tilt * tau / BLADES - 0.6 + 0.5 * part)) ** 6
    seam = ss(0.05, 0.0, part) + ss(0.94, 1.0, part) * 0.6
    metal = GUNMETAL * (1.75 * shine * (1 - 0.8 * seam) * (0.75 + 0.35 * r))[..., None]
    metal += PALE * (0.55 * ring(gap, hole + 0.012, 0.014))[..., None] + tone * (0.55 * glow * ring(gap, hole + 0.03, 0.075))[..., None]
    covered = ss(hole - 0.006, hole + 0.006, gap)

    # The lens sits behind the blades, so it slides against them as it turns.
    lx, ly = x - 0.25 * gaze[0], y - 0.21 * gaze[1]
    far, about = np.hypot(lx, ly), np.arctan2(ly, lx)
    narrow = 0.17 - 0.05 * alarm
    coil = 0.5 + 0.5 * np.sin(about * 48 + 7 * np.sin(far * 16 - t * 0.7))
    lens = 0.30 * ss(0.66, 0.30, far) * (0.35 + 0.65 * coil ** 2)
    lens = lens + 0.95 * ring(far, 0.335, 0.020) + 0.50 * ring(far, 0.52, 0.016)
    dash = ((about / tau * 14 + t * 0.35) % 1 < 0.55) * ring(far, 0.43, 0.028)
    count = ((about / tau * 40 - t * 0.5) % 1 < 0.5) * ring(far, 0.605, 0.020)
    lens = lens + 0.85 * dash + 0.60 * count + 1.1 * ring(far, narrow + 0.035, 0.022)
    light = tone * (lens * glow * (0.9 + 0.12 * np.sin(t * 2.1)))[..., None] + PALE * (0.40 * glow * ring(far, narrow + 0.03, 0.013))[..., None]
    pupil = ss(narrow + 0.008, narrow - 0.008, far)
    light = light * (1 - pupil)[..., None]
    if tunnel > 0:
        deep = np.log(np.maximum(far, 1e-4) / narrow)
        bars = (deep * 2.1 + t * tunnel) % 1
        ribs = np.abs(((about / tau * 16 + 0.5 * np.floor(deep * 2.1 + t * tunnel)) % 1) - 0.5)
        wall = 0.95 * ring(bars, 0.5, 0.10) + 0.45 * (ribs < 0.11) * (bars > 0.5)
        fade = ss(-3.6, -0.4, deep)
        light += (tone * (wall * fade)[..., None] + GUNMETAL * (0.35 * (ribs > 0.3) * fade)[..., None]
                  + PALE * (1.3 * np.exp(-(far / (narrow * 0.10)) ** 2))[..., None]) * pupil[..., None]
    light = light * (0.35 + 0.65 * ss(0.0, 0.14, hole - gap))[..., None]  # the blades' shadow
    glass = 0.60 * ring(np.hypot(x + 0.02, y + 0.10), 0.56, 0.030) * ss(0.35, 0.75, np.cos(phi + 1.95))
    glass = glass + 0.95 * np.exp(-((x + 0.24) ** 2 + ((y + 0.25) * 1.3) ** 2) / 0.0035)
    light = light + PALE * (glass * (1 - pupil) * min(1.0, 2 * shutter))[..., None]
    core = metal * covered[..., None] + light * (1 - covered)[..., None]
    picture = np.where(inside[..., None], core, picture)
    if alarm > 0:
        picture = picture * (1 - 0.25 * alarm)
    return picture, np.where(inside, 1.0, np.maximum(np.maximum(collar, outer), ss(1.11, 1.09, r)))