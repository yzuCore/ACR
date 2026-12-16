"""Forge the Resilience logo from Actualic's: the same star and letters, cut from plate steel.

    python tools/build_logo.py ../Actualic-studio

Writes resilience/art/logo.npz (the shape, its bevel and its markings, lit while the app runs) and the
pictures in assets/. Only this tool needs Pillow.
"""

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

PROJECT = Path(__file__).resolve().parents[1]
BANNER = (1500, 500)
LETTERS_FROM = 155  # where the first a begins in the 1194-wide logo; it's joined to the star, so it can't be measured
UP = 3  # work at three times the size of the artwork, then halve it


def outlines(mask):
    """The closed outlines of a shape, walked along pixel edges. Holes run the other way round."""
    solid = np.pad(np.asarray(mask) > 127, 1)
    after = {}
    for rows, columns, start, end in (
        (solid[1:] & ~solid[:-1], (1, 0), (0, 0), (1, 0)), (~solid[1:] & solid[:-1], (1, 0), (1, 0), (0, 0)),
        (solid[:, 1:] & ~solid[:, :-1], (0, 1), (0, 1), (0, 0)), (~solid[:, 1:] & solid[:, :-1], (0, 1), (0, 0), (0, 1))):
        for y, x in zip(*np.nonzero(rows)):
            y, x = int(y) + columns[0] - 1, int(x) + columns[1] - 1
            after.setdefault((x + start[0], y + start[1]), []).append((x + end[0], y + end[1]))
    while after:
        first = here = next(iter(after))
        loop = []
        while here in after:
            loop.append(here)
            ahead = after[here].pop()
            if not after[here]:
                del after[here]
            here = ahead
            if here == first:
                break
        yield np.array(loop, float)


def straightened(points, slack):
    """Replace a curve with the fewest straight cuts that stay within `slack` pixels of it."""
    if len(points) < 3:
        return points
    a, b = points[0], points[-1]
    along = b - a
    size = np.hypot(*along)
    off = points - a
    far = np.hypot(*off.T) if size < 1 else np.abs(along[0] * off[:, 1] - along[1] * off[:, 0]) / size
    worst = int(far.argmax())
    if far[worst] <= slack:
        return np.array([a, b])
    return np.vstack([straightened(points[:worst + 1], slack)[:-1], straightened(points[worst:], slack)])


def faceted(mask, slack):
    """The shape as a plasma cutter would leave it: straight cuts only."""
    out = Image.new("L", mask.size, 0)
    draw = ImageDraw.Draw(out)
    loops = sorted(outlines(mask), key=len, reverse=True)
    for loop in loops:
        if len(loop) < 40:
            continue
        corner = int(np.argmin(loop.sum(1)))
        loop = np.vstack([np.roll(loop, -corner, 0), loop[corner]])
        x, y = loop[:-1].T
        area = float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
        cut = straightened(loop, slack)
        draw.polygon([tuple(p) for p in cut], fill=255 if area > 0 else 0)
    return out


def stencilled(mask, letter, number):
    """Bridges across a letter, as in a cut-metal stencil."""
    out = mask.copy()
    draw = ImageDraw.Draw(out)
    middle, lean = (letter["x0"] + letter["x1"]) * UP / 2, 34
    if number in (1, 3, 4, 7):  # c, u, a and c are wide enough to lose a slice
        draw.line((middle + lean + 8, 0, middle - lean + 8, mask.height), fill=0, width=8)
    return out


def height_of(mask, bevel):
    """0 at the edge, rising to 1 across the bevel."""
    total, now = np.zeros(mask.size[::-1], np.float32), mask
    for _ in range(bevel):
        total += np.asarray(now, np.float32) / 255
        now = now.filter(ImageFilter.MinFilter(3))
    return total / bevel


def layers(brand):
    shape = json.loads((brand / "logo-layout.json").read_text(encoding="utf-8"))["dark"]
    art = Image.open(brand / "actualic-logo-layers-dark.png").convert("RGBA").getchannel("A")
    size = (shape["width"], shape["height"])
    return [art.crop((0, size[1] * i, size[0], size[1] * (i + 1))).resize((size[0] * UP, size[1] * UP), Image.LANCZOS)
            .point(lambda value: 255 if value > 110 else 0) for i in range(art.height // size[1])], shape


def marks(size, letters):
    """Seams, bolts and etched lines, as a map of how deep each one is cut."""
    cut = Image.new("L", size, 0)
    draw = ImageDraw.Draw(cut)
    width, height = size
    # One long seam across every plate, and shallow scribe lines in the narrow letters.
    draw.line((0, int(height * .605), width, int(height * .605)), fill=170, width=4)
    for y in (.36, .80):
        draw.line((0, int(height * y), width, int(height * y)), fill=90, width=3)
    return cut


def build(brand):
    parts, shape = layers(brand)
    size = parts[0].size
    letters = shape["letters"]
    etched = np.asarray(marks(size, letters), np.float32) / 255
    mask, rise, group = (np.zeros(size[::-1], np.float32) for _ in range(3))
    group -= 1
    for i, part in enumerate(parts):
        # The star keeps its long points. The letters are cut harder.
        steel = faceted(part, 3.2 if i == 0 else 6.5)
        if i:
            steel = stencilled(steel, letters[i - 1], i)
        lit = np.asarray(steel, np.float32) / 255
        high = height_of(steel, 8)
        take = lit > .5
        mask[take], rise[take], group[take] = 1, high[take], i
    rise = np.asarray(Image.fromarray((rise * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(1.3)), np.float32) / 255
    rise = rise - .34 * etched * (rise > .5)
    # Bolts: a raised head with a dark ring, in the widest part of each letter.
    yy, xx = np.mgrid[0:size[1], 0:size[0]]
    for i in range(1, len(parts)):
        # Each bolt sits in the thickest steel of its half of the letter.
        half = size[1] // 2
        for top, bottom in ((0, int(half * 1.05)), (int(half * 1.25), size[1])):
            thick = np.asarray(Image.fromarray(((group == i) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(13)), np.float32)
            thick[:top], thick[bottom:] = 0, 0
            if thick.max() < 190:
                continue
            by, bx = np.unravel_index(thick.argmax(), thick.shape)
            far = np.hypot(yy - by, xx - bx)
            rise = np.where(far < 7, 1.25 - .02 * far ** 1.5, np.where(far < 10, .45, rise))
    half = (size[0] // 2, size[1] // 2)
    def shrink(a):
        return np.asarray(Image.fromarray(a.astype(np.float32)).resize(half, Image.BOX))
    solid, high = shrink(mask), shrink(rise)
    kind = np.asarray(Image.fromarray(group).resize(half, Image.NEAREST))
    gy, gx = np.gradient(high)
    depth = 3.4
    normal = np.dstack([-gx * depth, -gy * depth, np.ones_like(high)])
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    return solid, high, normal.astype(np.float32), kind.astype(np.int8)


def picture(solid, high, normal, kind, width, power=1.0):
    """A still of the logo for files, lit the way the app lights it."""
    sys.path.insert(0, str(PROJECT))
    from resilience.art.metal import steel

    ys, xs = np.mgrid[0:solid.shape[0], 0:solid.shape[1]]
    place = np.stack([xs / solid.shape[1] - .5, ys / solid.shape[1] - .5 * solid.shape[0] / solid.shape[1]], -1)
    colour = steel(normal.reshape(-1, 3), place.reshape(-1, 2), high.ravel(), np.zeros(solid.size), .2, power=power).reshape(*solid.shape, 3)
    rgba = np.dstack([np.clip(colour, 0, 1) * 255, np.clip(solid, 0, 1) * 255]).astype(np.uint8)
    art = Image.fromarray(rgba, "RGBA")
    return art.resize((width, round(width * art.height / art.width)), Image.LANCZOS)


def spaced(draw, words, left, right, top, font, fill):
    """Letters from edge to edge with the same gap between each pair, whatever their widths."""
    inks = [font.getbbox(letter) for letter in words]
    gap = (right - left - sum(x1 - x0 for x0, _, x1, _ in inks)) / (len(words) - 1)
    for letter, (x0, _, x1, _) in zip(words, inks):
        draw.text((round(left) - x0, top), letter, font=font, fill=fill)
        left += x1 - x0 + gap


def lockup(data):
    """The logo with RESILIENCE centred under its letters, cropped to what's drawn."""
    kind = data[3]
    word = picture(*data, 1194)
    scale = 1194 / kind.shape[1]
    rows, columns = np.nonzero((data[0] > .5) & (kind > 0))
    # "actualic" starts at the star's a, which is joined to the star.
    start, end, foot = LETTERS_FROM, (columns.max() + 1) * scale, (rows.max() + 1) * scale
    full = Image.new("RGBA", (1194, word.height + 60), (0, 0, 0, 0))
    full.alpha_composite(word)
    draw = ImageDraw.Draw(full)
    inset, top = 58, round(foot) + 30
    font = ImageFont.truetype("bahnschrift.ttf", 62)
    spaced(draw, "RESILIENCE", start + inset, end - inset, top, font, (176, 170, 196, 255))
    draw.rectangle((round(start + inset), top + 80, round(end - inset), top + 84), fill=(139, 92, 246, 255))
    return full.crop(full.getbbox())


def middle_of(art):
    """Halfway between the middle of the outline and the middle of the weight, where a lopsided shape looks centred."""
    weight = np.asarray(art.getchannel("A"), np.float32)
    ys, xs = np.mgrid[0:art.height, 0:art.width]
    heavy = (xs * weight).sum() / weight.sum(), (ys * weight).sum() / weight.sum()
    return (heavy[0] + art.width / 2) / 2, (heavy[1] + art.height / 2) / 2


def files(data, folder):
    solid, high, normal, kind = data
    logo = lockup(data)
    logo.save(folder / "resilience-logo.png")
    banner = Image.new("RGBA", BANNER, (11, 10, 15, 255))
    small = logo.copy()
    small.thumbnail((round(BANNER[0] * .66), round(BANNER[1] * .70)), Image.LANCZOS)
    banner.alpha_composite(small, ((BANNER[0] - small.width) // 2, (BANNER[1] - small.height) // 2))
    banner.convert("RGB").save(folder / "resilience-banner.png")
    star = kind == 0
    mark = picture(solid * star, high, normal, kind, 1194, 1.7).crop((0, 0, 455, logo.height))
    icon = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    plate = ImageDraw.Draw(icon)
    plate.polygon([(70, 8), (442, 8), (504, 70), (504, 442), (442, 504), (70, 504), (8, 442), (8, 70)], fill=(15, 14, 20, 255), outline=(94, 84, 128, 255), width=8)
    for at in ((62, 62), (450, 62), (62, 450), (450, 450)):
        plate.ellipse((at[0] - 11, at[1] - 11, at[0] + 11, at[1] + 11), fill=(78, 74, 94, 255), outline=(35, 32, 45, 255), width=3)
    mark = mark.crop(mark.getbbox())
    mark.thumbnail((392, 392), Image.LANCZOS)
    x, y = middle_of(mark)
    icon.alpha_composite(mark, (round(256 - x), round(256 - y)))
    icon.save(folder / "resilience-icon.png")
    icon.save(folder / "resilience.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    icon.resize((160, 160), Image.LANCZOS).save(PROJECT / "resilience" / "web" / "static" / "icon.png", optimize=True)


def main():
    brand = Path(sys.argv[1]).resolve() / "web" / "brand" / "assets"
    solid, high, normal, kind = data = build(brand)
    np.savez_compressed(PROJECT / "resilience" / "art" / "logo.npz", solid=(solid * 255).astype(np.uint8),
                        high=(np.clip(high / 1.3, 0, 1) * 255).astype(np.uint8),
                        normal=np.round(normal * 127).astype(np.int8), kind=kind)
    files(data, PROJECT / "assets")
    print("logo", solid.shape, "steel", round(float((solid > .5).mean()), 3))


if __name__ == "__main__":
    main()