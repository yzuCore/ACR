"""The boot sequence: emergency power, the forge, the plates, the break-up, the eye, and the way in.

Every reading it prints is real. Boot.frame() is a plain function of time, so a slow terminal shows fewer
frames of the same film, and the scan waits for checks that are still running.
"""

from functools import lru_cache
from math import tau
from pathlib import Path

import numpy as np

from . import machine_eye
from .glyphs import Frame, to_frame
from .metal import AMBER, EMERGENCY, PALE, VIOLET, bloom, heat, ss, steel, turn

POWER, FORGE, PLATES, HOLD, BREAK, GATHER, OPEN, SCAN = 0.0, 1.5, 3.3, 4.75, 6.5, 7.2, 8.0, 8.9
LETTER_GAP = 0.15
DIVE_SECONDS = 1.7
SCAN_SECONDS = 2.6  # at least this long, so the eye has time to look at each check
WAIT_SECONDS = 25  # and never longer, whatever a check is stuck on
STAR = 0

TEXT, SOFT, QUIET = (212, 207, 224), (153, 144, 176), (110, 102, 134)
GOOD, WARN, BAD, LIT = (111, 208, 140), (232, 165, 71), (239, 90, 111), (176, 138, 255)
COLOURS = {"ok": GOOD, "warn": WARN, "bad": BAD, "off": QUIET}


@lru_cache(maxsize=1)
def logo():
    """The logo as points of steel: (x, y, z, normal, height, part), with x from -0.5 to 0.5."""
    with np.load(Path(__file__).with_name("logo.npz")) as data:
        solid, high, kind = data["solid"] > 127, data["high"] / 255 * 1.3, data["kind"]
        normal = data["normal"] / 127
    rows, columns = solid.shape
    y, x = np.nonzero(solid)
    place = np.stack([(x + 0.5) / columns - 0.5, (y + 0.5 - rows / 2) / columns], 1)
    front = np.column_stack([place, 0.006 * high[y, x]])
    # The cut edges, run back through the thickness of the plate.
    edge = solid & ~(np.roll(solid, 1, 0) & np.roll(solid, -1, 0) & np.roll(solid, 1, 1) & np.roll(solid, -1, 1))
    ey, ex = np.nonzero(edge)
    out = normal[ey, ex].copy()
    out[:, 2] = 0.05
    out /= np.linalg.norm(out, axis=1, keepdims=True)
    depth = np.linspace(-0.052, -0.002, 9)
    sides = np.column_stack([np.tile((ex + 0.5) / columns - 0.5, 9), np.tile((ey + 0.5 - rows / 2) / columns, 9),
                             np.repeat(depth, ex.size)])
    points = np.vstack([sides, front]).astype(np.float32)
    normals = np.vstack([np.tile(out, (9, 1)), normal[y, x]]).astype(np.float32)
    heights = np.concatenate([np.full(len(sides), 0.35), high[y, x]]).astype(np.float32)
    parts = np.concatenate([np.tile(kind[ey, ex], 9), kind[y, x]]).astype(np.int64)
    return points, normals, heights, parts, len(sides)


@lru_cache(maxsize=1)
def shards(count=84):
    """Which fragment each point belongs to when the plate breaks, and how close it is to a crack."""
    points = logo()[0]
    rng = np.random.default_rng(11)
    seeds = points[rng.choice(len(points), count, replace=False), :2]
    far = np.sqrt(((points[:, None, :2] - seeds[None]) ** 2).sum(-1))
    nearest = np.partition(far, 1, axis=1)
    return far.argmin(1), np.exp(-((nearest[:, 1] - nearest[:, 0]) / 0.006) ** 2).astype(np.float32), seeds


class Canvas:
    """Pixels two across and three down in each character, measured in character widths."""

    def __init__(self, width, height, aspect):
        self.width, self.height, self.aspect = width, height, aspect
        self.columns, self.rows = width * 2, height * 3
        self.image = np.zeros((self.rows, self.columns, 3), np.float32)
        self.x = ((np.arange(self.columns, dtype=np.float32) + 0.5) / 2 - width / 2)[None]
        self.y = (((np.arange(self.rows, dtype=np.float32) + 0.5) / 3 - height / 2) * aspect)[:, None]

    def where(self, x, y):
        column = np.floor((x + self.width / 2) * 2)
        row = np.floor((y / self.aspect + self.height / 2) * 3)
        seen = (column >= 0) & (column < self.columns) & (row >= 0) & (row < self.rows)
        return (row[seen] * self.columns + column[seen]).astype(np.int64), seen

    def add(self, x, y, colour):
        """Points of light, which brighten what's behind them."""
        at, seen = self.where(x, y)
        colour = np.broadcast_to(colour, (len(seen), 3))[seen]
        flat = self.image.reshape(-1, 3)
        for c in range(3):
            flat[:, c] += np.bincount(at, colour[:, c], self.rows * self.columns).astype(np.float32)

    def solid(self, x, y, z, colour):
        """Points of steel: each pixel takes the average of the points nearest the viewer."""
        at, seen = self.where(x, y)
        if not at.size:
            return
        z, colour = z[seen], colour[seen]
        size = self.rows * self.columns
        closest = np.full(size, -np.inf, np.float32)
        np.maximum.at(closest, at, z)
        front = z >= closest[at] - 1.2
        at, colour = at[front], colour[front]
        count = np.bincount(at, minlength=size)
        hit = count > 0
        flat = self.image.reshape(-1, 3)
        for c in range(3):
            flat[hit, c] = (np.bincount(at, colour[:, c], size)[hit] / count[hit])


def stamp(frame, row, column, text, colour, behind=(8, 7, 12)):
    """Write words over the picture."""
    height, width = frame.chars.shape
    if not 0 <= row < height:
        return
    for i, letter in enumerate(text):
        if 0 <= column + i < width:
            frame.chars[row, column + i] = letter
            frame.rgb[row, column + i] = colour
            if frame.bg is not None:
                frame.bg[row, column + i] = behind


def ease(k):
    k = np.clip(k, 0, 1)
    return k * k * (3 - 2 * k)


class Boot:
    def __init__(self, checks, facts=(), tone=VIOLET):
        """`checks` are names in the order the eye looks at them. `facts` are lines printed as the power comes on."""
        self.checks, self.facts, self.tone = list(checks), list(facts), tone
        self.results = {}  # name: (state, words)
        self.dive_at = None
        rng = np.random.default_rng(5)
        points, _, _, parts, sides = logo()
        self.star = parts == STAR
        count = int(self.star.sum())
        angle, far = rng.random(count) * tau, 0.75 + 0.9 * rng.random(count)
        self.origin = np.column_stack([far * np.cos(angle), far * np.sin(angle) * 0.6, rng.normal(0, 0.35, count)]).astype(np.float32)
        here = points[self.star]
        # The outline sets first, from the top of the star down.
        self.lands = (0.35 + 0.75 * (here[:, 1] - here[:, 1].min()) / np.ptp(here[:, 1]) + 0.40 * rng.random(count)).astype(np.float32)
        self.swirl = rng.uniform(1.2, 2.6, count).astype(np.float32)
        self.sample = rng.random(count) < 0.30
        owner, _, seeds = shards()
        n = len(seeds)
        self.push = np.column_stack([seeds[:, 0] * 2.1 + rng.normal(0, 0.16, n), seeds[:, 1] * 3.6 + rng.normal(0, 0.16, n),
                                     rng.uniform(0.15, 0.95, n)]).astype(np.float32)
        self.spin = rng.normal(0, 4.2, (n, 3)).astype(np.float32)
        # Each fragment's own slot in the ring that becomes the eye: an outer, a middle and an inner row.
        rank = np.empty(n, np.int64)
        rank[np.argsort(np.arctan2(self.push[:, 1], self.push[:, 0]))] = np.arange(n)
        self.slot = np.column_stack([rank / n * tau, np.array([1.16, 0.86, 0.58])[rank % 3]]).astype(np.float32)
        self.spark = rng.random((900, 4)).astype(np.float32)

    # State ---------------------------------------------------------------------------------------

    def report(self, name, state, words=""):
        self.results[name] = (state, words)

    def ready(self):
        return all(name in self.results for name in self.checks)

    def finished(self, t):
        return self.dive_at is not None and t >= self.dive_at + DIVE_SECONDS

    def advance(self, t):
        looked = SCAN + max(SCAN_SECONDS, 0.42 * len(self.checks) + 0.6)
        if self.dive_at is None and (t >= looked and self.ready() or t >= SCAN + WAIT_SECONDS):
            self.dive_at = t

    def looking_at(self, t):
        """(index, how long) of the check the eye is on. It stays with one that hasn't answered."""
        if t < SCAN or not self.checks:
            return None, 0.0
        step = (t - SCAN) / 0.42
        index = min(int(step), len(self.checks) - 1)
        for i in range(index):
            if self.checks[i] not in self.results:
                return i, step - i
        return index, step - index

    # Drawing -------------------------------------------------------------------------------------

    def frame(self, width, height, t, aspect=2.0):
        self.advance(t)
        c = Canvas(width, height, aspect)
        size = min(0.80 * width, 0.80 * height * aspect / 0.392)
        shake = self.shake(t)
        c.x, c.y = c.x - shake[0], c.y - shake[1]
        if t < BREAK + 0.1:
            self.hall(c, t)
        if t < PLATES + 1.2:
            self.beacon(c, t, size)
        if FORGE - 0.2 < t < GATHER + 0.95:
            self.steelwork(c, t, size)
        if PLATES < t < HOLD + 0.8:
            self.impacts(c, t, size)
        if BREAK < t < BREAK + 0.55:
            self.burst(c, t - BREAK)
        glow = 0.55
        if t > GATHER + 0.35:
            glow = self.eye(c, t)
        image = bloom(c.image, glow)
        scan = 0.93 + 0.07 * (np.arange(c.rows) % 3 != 2)
        picture = to_frame(np.clip(image, 0, 1) * scan[:, None, None].astype(np.float32), 0.46)
        if picture.bg is None:
            picture = Frame(picture.chars, picture.rgb, np.zeros_like(picture.rgb))
        self.words(picture, t)
        return picture

    def shake(self, t):
        power = 0.0
        for i in range(7):
            since = t - (PLATES + 0.26 + i * LETTER_GAP)
            if 0 <= since < 0.4:
                power = max(power, (1.5 if i < 6 else 2.6) * np.exp(-since * 9))
        if 0 <= t - BREAK < 0.6:
            power = max(power, 3.0 * np.exp(-(t - BREAK) * 6))
        return power * np.sin(t * 91), power * 0.6 * np.sin(t * 73 + 1)

    def hall(self, c, t):
        """A dark machine hall: a steel wall of panels, only there where light touches it."""
        seam = np.maximum(ring_at(c.x % 26, 13, 0.35), ring_at((c.y + 7) % 17, 8.5, 0.4))
        lamp = 0.30 * ss(HOLD - 0.6, HOLD + 0.4, t) * ss(BREAK + 0.1, BREAK - 0.2, t)
        lit = np.exp(-(c.x / (0.42 * c.width)) ** 2 - ((c.y - 0.30 * c.height * c.aspect) / (0.5 * c.height)) ** 2)
        self.wall = 0.16 + 0.84 * seam
        c.image += VIOLET * (lamp * lit * (0.16 + 0.5 * seam))[..., None]

    def beacon(self, c, t, size):
        """Emergency power: a red lamp turns, and its beam finds the empty mould on the wall."""
        power = ss(0.15, 0.5, t) * ss(PLATES + 1.2, PLATES - 0.2, t)
        if t < 0.75 and int(t * 23) % 5 == 0:
            power *= 0.25  # the lamp struggles to strike
        angle = t * 3.3 - 1.2
        bearing = np.arctan2(c.y + 0.1 * c.height, c.x) - angle
        beam = np.exp(-(np.angle(np.exp(1j * bearing)) / 0.34) ** 2) + 0.35 * np.exp(-(np.angle(np.exp(1j * (bearing + np.pi))) / 0.5) ** 2)
        near = np.exp(-np.hypot(c.x / (0.55 * c.width), c.y / (0.75 * c.height * c.aspect / 2)) ** 2)
        c.image += EMERGENCY * (2.1 * power * beam * near * self.wall)[..., None]
        if t < FORGE + 1.6:
            points, normals, _, parts, sides = logo()
            edge = slice(sides * 8 // 9, sides)
            p = points[edge] * size
            facing = np.angle(np.exp(1j * (np.arctan2(p[:, 1], p[:, 0]) - angle)))
            light = power * (0.10 + 1.1 * np.exp(-(facing / 0.5) ** 2)) * ss(FORGE + 1.6, FORGE + 0.6, t)
            c.add(p[:, 0], p[:, 1], (EMERGENCY * 0.8 + 0.12) * (0.85 * light)[:, None])

    def steelwork(self, c, t, size):
        points, normals, heights, parts, sides = logo()
        sway = 0.20 * np.sin((t - HOLD) * 1.5) * ss(HOLD - 0.2, HOLD + 0.5, t) * ss(BREAK, BREAK - 0.3, t)
        spin = turn(float(sway + 0.32 * (1 - ease((t - FORGE) / 2.2))), float(0.10 * (1 - ease((t - FORGE) / 2.4))))
        focal = 1.7 * c.width

        def project(p, n):
            p, n = p @ spin.T, n @ spin.T
            scale = focal / np.maximum(focal - p[:, 2], 0.18 * focal)
            return p[:, 0] * scale, p[:, 1] * scale, p[:, 2], n

        if t < BREAK:
            position, hot, shown = points * size, np.zeros(len(points), np.float32), np.zeros(len(points), bool)
            since = t - FORGE - self.lands
            landed = since >= 0
            shown[self.star] = landed
            hot[self.star] = np.where(landed, np.exp(-np.clip(since, 0, None) / 0.85), 0)
            flying = ~landed & self.sample & (since > -0.95)
            if flying.any():
                k = 1 + since[flying] / 0.95
                for lag, power in ((0.0, 1.0), (0.035, 0.55), (0.07, 0.28)):
                    back = np.clip(k - lag, 0, 1) ** 2.2
                    curl = self.swirl[flying] * (1 - back)
                    away = self.origin[flying] * (1 - back)[:, None]
                    px = away[:, 0] * np.cos(curl) - away[:, 1] * np.sin(curl)
                    py = away[:, 0] * np.sin(curl) + away[:, 1] * np.cos(curl)
                    place = np.column_stack([px, py, away[:, 2]]) + points[self.star][flying] * back[:, None]
                    x, y, _, _ = project(place * size, normals[:len(place)])
                    c.add(x, y, heat(0.35 + 0.6 * back) * (0.75 * power))
            for i in range(1, parts.max() + 1):
                since = t - (PLATES + (i - 1) * LETTER_GAP)
                if since < 0:
                    continue
                mine = parts == i
                shown[mine] = True
                # Each plate is thrown in from behind the camera and stops dead.
                position[mine, 2] += size * 0.95 * (1 - min(1.0, since / 0.26) ** 2.6)
                hot[mine] = 0.75 * np.exp(-max(0.0, since - 0.26) / 0.22) * (since > 0.26)
            crack = ss(BREAK - 0.55, BREAK, t)
            if crack > 0:
                hot = np.maximum(hot, shards()[1] * crack)
            if not shown.any():
                return
            x, y, z, n = project(position[shown], normals[shown])
            sweep = -0.75 + 1.7 * ((t - HOLD) / 1.25)
            c.solid(x, y, z, steel(n, points[shown, :2], heights[shown], hot[shown], sweep, power=1.45))
            return
        # Broken: each shard flies and tumbles, then its points are drawn into the eye.
        owner, crack, seeds = shards()
        since = t - BREAK
        out = 1 - np.exp(-since * 3.4)
        angles = self.spin * out
        k = np.linalg.norm(angles, axis=1, keepdims=True) + 1e-6
        axis = angles / k
        s, co = np.sin(k), np.cos(k)
        local = points - np.column_stack([seeds[owner], np.zeros(len(points))])
        a, sin, cos = axis[owner], s[owner], co[owner]
        def rotate(v):
            return v * cos + np.cross(a, v) * sin + a * ((a * v).sum(1, keepdims=True) * (1 - cos))
        n = rotate(normals)
        centre = (np.column_stack([seeds, np.zeros(len(seeds))]) + self.push * (0.55 * out)) * size
        draw = float(ease((t - GATHER) / 0.80))
        if draw > 0:
            # The fragments stay whole and spiral in, each to its own slot in the ring.
            far, bearing = np.hypot(centre[:, 0], centre[:, 1]), np.arctan2(centre[:, 1], centre[:, 0])
            far = far * (1 - draw) ** 1.4 + self.slot[:, 1] * eye_radius(c) * draw
            bearing = bearing + (np.mod(self.slot[:, 0] - bearing, tau) + tau * 0.5) * draw ** 1.3
            centre = np.column_stack([far * np.cos(bearing), far * np.sin(bearing), centre[:, 2] * (1 - draw)])
        place = rotate(local) * (size * (1 - 0.35 * draw)) + centre[owner]
        n = n * np.where(n[:, 2:] < 0, -1, 1)
        x, y, z, n = project(place.astype(np.float32), n.astype(np.float32))
        hot = np.clip(crack * np.exp(-since * 1.6) + 0.55 * draw * (1 - draw) * 4 * (owner % 3 == 0), 0, 1)
        fade = 1.5 * float(ss(GATHER + 0.95, GATHER + 0.55, t))
        c.solid(x, y, z, steel(n, points[:, :2], heights, hot, 9.0, power=fade))

    def impacts(self, c, t, size):
        """Sparks and dust where each plate lands."""
        points, _, _, parts, _ = logo()
        for i in range(1, parts.max() + 1):
            since = t - (PLATES + (i - 1) * LETTER_GAP + 0.26)
            if not 0 <= since < 0.85:
                continue
            box = points[parts == i]
            some = self.spark[(i - 1) * 110:i * 110]
            x0 = (box[:, 0].min() + np.ptp(box[:, 0]) * some[:, 0]) * size
            y0 = box[:, 1].max() * size
            vx, vy = (some[:, 1] - 0.5) * 1.1 * size, -some[:, 2] * 0.62 * size
            for lag, power in ((0, 1.0), (0.025, 0.5)):
                s = max(0.0, since - lag)
                c.add(x0 + vx * s, y0 + vy * s + 0.75 * size * s * s,
                      heat(0.95 - 0.9 * since * (0.6 + some[:, 3])) * (1.2 * power * float(ss(0.85, 0.2, since))))
            wave = ring_at(c.x - (box[:, 0].mean() * size), 0, size * (0.05 + 0.55 * since)) * ring_at(c.y, y0 + 1.5, 1.6)
            c.image += AMBER * (0.50 * np.exp(-since * 7) * wave)[..., None]

    def burst(self, c, since):
        """One flash and one ring, so there is nothing here that strobes."""
        far = np.hypot(c.x, c.y) / (0.55 * c.width)
        wave = ring_at(far, since * 2.9, 0.05 + 0.10 * since)
        c.image += (PALE * (0.75 * np.exp(-since * 11)) + VIOLET * (0.9 * np.exp(-since * 4) * wave)[..., None]).astype(np.float32)

    def eye(self, c, t):
        arrive = float(ss(GATHER + 0.35, GATHER + 0.85, t))
        shutter = float(ease((t - OPEN) / 0.55)) * 0.86
        radius, gaze, alarm, tone, speed = eye_radius(c), [0.0, 0.0], 0.0, np.array(self.tone, np.float32), 0.0
        index, since = self.looking_at(t)
        if index is not None and self.dive_at is None:
            aim = self.spot(index)
            before = self.spot(index - 1) if index else (0.0, 0.0)
            k = float(ease(since / 0.45))
            gaze = [before[0] + (aim[0] - before[0]) * k, before[1] + (aim[1] - before[1]) * k]
            state = self.results.get(self.checks[index], ("", ""))[0]
            if state == "bad":
                alarm = float(np.clip(1.4 - since * 0.5, 0, 1))
                tone = tone * (1 - alarm) + np.array([1.0, 0.16, 0.22], np.float32) * alarm
                shutter -= 0.32 * alarm
                gaze[0] += 0.12 * np.sin(t * 47) * alarm
        glow = 0.55
        if self.dive_at is not None:
            k = np.clip((t - self.dive_at) / DIVE_SECONDS, 0, 1)
            shutter = shutter + (1.0 - shutter) * float(ease(k * 4))
            radius = radius * (1 + 26 * float(k) ** 3.1)
            speed = 1.6 + 2.4 * float(k)
            glow = 0.55 + 0.35 * float(k)
        elif t > OPEN:
            speed = 0.35
        picture, cover = machine_eye.draw(c.x, c.y, radius, shutter=shutter, gaze=gaze, t=t, tone=tone, alarm=alarm, tunnel=speed)
        cover = (cover * arrive)[..., None]
        c.image = c.image * (1 - cover) + picture * cover
        if index is not None and self.dive_at is None:
            self.beam(c, index, since, tone, radius)
        if self.dive_at is not None:
            k = float(np.clip((t - self.dive_at) / DIVE_SECONDS, 0, 1))
            c.image = c.image * (1 - float(ss(0.86, 1.0, k))) + VIOLET * (0.22 * float(ss(0.62, 0.86, k) * ss(1.0, 0.86, k)))
        return glow

    def beam(self, c, index, since, tone, radius):
        """A fan of light from the lens to the check being read."""
        side, down = self.spot(index)
        x = c.x * np.sign(side)
        reach = np.clip((x - 0.35 * radius) / max(1.0, 0.5 * c.width - 0.35 * radius), 0, 1)
        centre = self.line(index, c.height)
        level = (centre + 0.5 - c.height / 2) * c.aspect
        spread = 0.6 + 2.2 * reach * (0.5 + 0.5 * np.cos(since * 7))
        light = np.exp(-((c.y - level * reach) / spread) ** 2) * (x > 0.35 * radius) * (1 - 0.75 * reach)
        c.image += tone * (0.42 * light * float(ss(0.0, 0.2, since)))[..., None]

    # Words ---------------------------------------------------------------------------------------

    def spot(self, index):
        rows = (len(self.checks) + 1) // 2
        row = index // 2
        return (-1.0 if index % 2 == 0 else 1.0), (0.0 if rows < 2 else 1.6 * row / (rows - 1) - 0.8)

    def line(self, index, height):
        rows = (len(self.checks) + 1) // 2
        step = max(2, min(5, (height - 8) // max(1, rows)))
        return height // 2 - (rows - 1) * step // 2 + (index // 2) * step

    def words(self, frame, t):
        height, width = frame.chars.shape
        if t < PLATES + 0.4:
            for i, fact in enumerate(self.facts[:max(1, height // 4)]):
                since = t - 0.35 - i * 0.22
                if since > 0:
                    stamp(frame, 1 + i, 2, fact[:int(since * 90)][:width - 4], SOFT if since > 0.3 else TEXT)
        if HOLD - 0.35 < t < BREAK:
            since = t - HOLD + 0.35
            name = "R E S I L I E N C E"
            shown = name[:int(since * 34)]
            row = min(height - 4, height // 2 + int(0.80 * width * 0.196 / 2) + 2)
            column = (width - len(name)) // 2
            stamp(frame, row, column, shown, TEXT)
            rule = int(min(1, since / 0.5) * (len(name) + 12))
            stamp(frame, row + 1, (width - rule) // 2, "=" * rule, LIT)
        if t > SCAN - 0.1 and self.dive_at is None:
            index, _ = self.looking_at(t)
            for i, name in enumerate(self.checks):
                if index is None or i > index:
                    continue
                state, words = self.results.get(name, ("", "checking" + "." * (int(t * 4) % 4)))
                left = i % 2 == 0
                row = self.line(i, height)
                title = name.upper()
                stamp(frame, row, 3 if left else width - 3 - len(title), title, TEXT)
                stamp(frame, row + 1, 3 if left else width - 3 - len(words), words, COLOURS.get(state, LIT))
        if t < SCAN + 0.6:
            hint = "any key to skip"
            stamp(frame, height - 1, width - len(hint) - 2, hint, QUIET)


def ring_at(value, centre, width):
    return np.exp(-((value - centre) / width) ** 2)


def eye_radius(c):
    return min(0.20 * c.width, 0.32 * c.height * c.aspect)