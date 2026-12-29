"""Make DeepDive's cut-paper artwork. Every sheet is noise, a torn outline and a soft shadow: nothing is copied.

    python3 scripts/make_art.py [output folder] [piece ...]     (needs numpy and Pillow; neither ships with the app)

Seeded, so the same code gives the same pictures. Drawing is done at twice the shipped size.
"""

import sys
import zlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 2  # supersample
PAD = 640  # spare grain around each picture, in canvas pixels
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / 'backend/public/art'

SKY, SUN, OCHRE, OLIVE, KRAFT = '#EFE3CF', '#C9683F', '#C98F2E', '#606853', '#C09A72'
SEA1, SEA2, SEA3, SEA4 = '#7FA9CF', '#4C80B4', '#2F6199', '#1F4470'
SAND, CLAY, IVORY, INK, LIP, SHEET = '#D9BC92', '#B9855A', '#F6F0E2', '#2A2B2E', '#F8F4EA', '#FFFDF8'


def rgb(code):
    return np.array([int(code[i : i + 2], 16) for i in (1, 3, 5)], np.float32)


def seed(name):
    return np.random.default_rng(zlib.crc32(name.encode()))


def noise(rng, w, h, scale):
    """Smooth value noise, roughly -1..1, with features about `scale` canvas pixels wide."""
    gw, gh = int(w / scale) + 4, int(h / scale) + 4
    small = Image.fromarray(rng.standard_normal((gh, gw)).astype(np.float32))
    big = small.resize((int(gw * scale) + 1, int(gh * scale) + 1), Image.BICUBIC)
    return np.asarray(big.crop((0, 0, w, h)), np.float32) * 0.55


def wave(rng, length, scale):
    """One dimension of the same noise, sampled at positions `length` (an array of distances)."""
    grid = rng.standard_normal(int(length.max() / scale) + 3)
    x = length / scale
    i = x.astype(int)
    f = x - i
    f = f * f * (3 - 2 * f)
    return (grid[i] * (1 - f) + grid[i + 1] * f) * 0.6


def smooth(points, closed, step):
    """Catmull-Rom through the hand-drawn points, resampled every `step` pixels."""
    p = np.array(points, np.float64)
    if closed:
        p = np.vstack([p[-1], p, p[:2]])
    else:
        p = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    for a, b, c, d in zip(p, p[1:], p[2:], p[3:]):
        t = np.linspace(0, 1, max(2, int(np.hypot(*(c - b)) / step)), endpoint=False)[:, None]
        out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t**3))
    q = np.vstack(out + ([] if closed else [p[-2:-1]]))
    seg = np.hypot(*np.diff(q, axis=0).T)
    at = np.concatenate([[0], np.cumsum(seg)])
    want = np.arange(0, at[-1], step)
    return np.column_stack([np.interp(want, at, q[:, 0]), np.interp(want, at, q[:, 1])])


def inward(p, closed):
    """Unit normals pointing into the paper: below a left-to-right edge, inside a closed outline."""
    d = np.roll(p, -3, 0) - np.roll(p, 3, 0)
    if not closed:
        d[:3] = p[6] - p[0]
        d[-3:] = p[-1] - p[-7]
    n = np.column_stack([-d[:, 1], d[:, 0]])
    n /= np.maximum(np.linalg.norm(n, axis=1), 1e-6)[:, None]
    if closed:
        x, y = p[:, 0], p[:, 1]
        if np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y) < 0:
            n = -n
    return n


def torn(rng, points, closed, rough, lip):
    """The outer edge of a tear and the edge of the coloured face inside it. Output pixels in, canvas pixels out."""
    step = 1.3 if rough > 0.6 else 1.0
    p = smooth(points, closed, step)
    s = np.arange(len(p)) * step
    n = inward(p, closed)
    bumps = sum(wave(rng, s, w) * a for w, a in ((170, 6.0), (53, 3.0), (19, 1.7), (8, 1.2), (3.4, 1.0), (1.7, 0.8)))
    outer = p + n * (bumps * rough)[:, None]
    # The pale core: one continuous strip, wider in places and thin in others, with a softly ragged inner edge.
    width = lip * np.clip(0.8 + 0.6 * wave(rng, s, 120) + 0.35 * wave(rng, s, 37), 0.3, 1.6)
    width += wave(rng, s, 11) * min(lip, 6) * 0.22 + wave(rng, s, 4) * min(lip, 5) * 0.1
    width = np.maximum(width, min(lip, 2.5))
    face = outer + n * np.maximum(width, 0)[:, None]
    return outer * S, face * S, n


class Canvas:
    def __init__(self, w, h, name):
        self.w, self.h, self.W, self.H = w, h, w * S, h * S
        self.rng = seed(name)
        self.rgb = np.zeros((self.H, self.W, 3), np.float32)  # premultiplied
        self.a = np.zeros((self.H, self.W), np.float32)
        r = self.rng
        # One sheet of grain, larger than the picture; each piece reads it from a different corner.
        W, H = self.W + PAD, self.H + PAD
        relief = noise(r, W, H, 2.2 * S) * 0.55 + noise(r, W, H, 5 * S) * 0.7 + noise(r, W, H, 13 * S) * 0.75
        self.relief = relief - np.roll(relief, (2 * S, 2 * S), (0, 1))
        self.mottle = noise(r, W, H, 4 * S) * 0.5 + noise(r, W, H, 24 * S) * 0.5
        self.broad = noise(r, W, H, 110 * S) * 0.6 + noise(r, W, H, 380 * S)
        dots = r.standard_normal((H, W)).astype(np.float32)
        self.speck = (dots + np.roll(dots, 1, 0) + np.roll(dots, 1, 1) + np.roll(dots, 1, (0, 1))) / 2
        self.fibre = self.fibres(W, H)

    def fibres(self, W, H):
        r = self.rng
        img = Image.new('L', (W, H), 128)
        d = ImageDraw.Draw(img)
        for _ in range(int(W * H / S / S / 260)):
            x, y = r.uniform(0, W), r.uniform(0, H)
            a = r.uniform(0, np.pi)
            length = r.gamma(2.0, 3.0) * S
            bend = r.normal(0, 0.5)
            mid = (x + np.cos(a) * length / 2, y + np.sin(a) * length / 2)
            end = (mid[0] + np.cos(a + bend) * length / 2, mid[1] + np.sin(a + bend) * length / 2)
            tone = 128 + int(r.choice([-1, 1], p=[0.45, 0.55]) * r.uniform(40, 120))
            d.line([(x, y), mid, end], fill=tone, width=1 + int(r.random() < 0.25))
        return (np.asarray(img, np.float32) - 128) / 128

    def paper(self, colour, strength=1.0):
        r = self.rng
        dy, dx = int(r.integers(0, PAD)), int(r.integers(0, PAD))
        roll = lambda m: m[dy : dy + self.H, dx : dx + self.W]
        base = rgb(colour)
        light = base.mean() / 255
        tone = (
            roll(self.relief) * 0.050 + roll(self.mottle) * 0.028 + roll(self.speck) * 0.030 + roll(self.broad) * 0.026
        ) * strength
        out = base * (1 + tone[..., None])
        f = roll(self.fibre) * strength
        # Pale fibres lift toward white, dark ones sink: stronger on the deep colours, as on real paper.
        out += np.clip(f, 0, 1)[..., None] * (255 - out) * (0.34 - 0.14 * light)
        out *= (1 + np.clip(f, -1, 0) * 0.20)[..., None]
        return out

    def mask(self, poly):
        img = Image.new('L', (self.W, self.H), 0)
        ImageDraw.Draw(img).polygon([tuple(q) for q in poly], fill=255)
        return np.asarray(img, np.float32) / 255

    def over(self, colour, alpha):
        keep = 1 - alpha
        self.rgb = colour * alpha[..., None] + self.rgb * keep[..., None]
        self.a = alpha + self.a * keep

    def shadow(self, alpha, dx, dy, blur, opacity):
        q = 2
        small = Image.fromarray((alpha * 255).astype(np.uint8)).reduce(q)
        small = small.filter(ImageFilter.GaussianBlur(blur * S / q)).resize((self.W, self.H), Image.BILINEAR)
        sh = np.asarray(small, np.float32) / 255
        # Offset by padding, so the picture's own border never shows as a seam or wraps round.
        ox, oy = int(dx * S), int(dy * S)
        sh = np.pad(sh, ((max(oy, 0), max(-oy, 0)), (max(ox, 0), max(-ox, 0))), mode='edge')
        sh = sh[max(-oy, 0) : max(-oy, 0) + self.H, max(-ox, 0) : max(-ox, 0) + self.W]
        self.over(np.broadcast_to(np.array([38, 30, 26], np.float32), self.rgb.shape), sh * opacity)

    def creases(self, face, count):
        r = self.rng
        ys, xs = np.nonzero(face[::8, ::8] > 0.5)
        if not len(xs):
            return np.zeros_like(face)
        light = Image.new('L', (self.W // 4, self.H // 4), 0)
        dark = light.copy()
        for _ in range(count):
            i = r.integers(len(xs))
            x, y = xs[i] * 2.0, ys[i] * 2.0
            a = r.uniform(-0.9, 0.9)
            pts = [(x, y)]
            for _ in range(4):
                a += r.normal(0, 0.22)
                x, y = x + np.cos(a) * 14 * S, y + np.sin(a) * 14 * S
                pts.append((x, y))
            ImageDraw.Draw(light).line(pts, fill=255, width=2)
            ImageDraw.Draw(dark).line([(px + 1, py + 2) for px, py in pts], fill=255, width=2)
        up = lambda m: (
            np.asarray(m.filter(ImageFilter.GaussianBlur(1.6)).resize((self.W, self.H), Image.BILINEAR), np.float32)
            / 255
        )
        return up(light) - up(dark)

    def sheet(self, points, colour, closed=False, rough=1.0, lip=9.0, shade=(6, 10, 12, 0.30), crease=4, grain=1.0):
        """Tear one sheet from `points` and lay it on what is there."""
        r = self.rng
        path = points
        if not closed:  # carry the sheet to below the picture
            path = points
        outer, face, n = torn(r, path, closed, rough, lip)
        if not closed:
            foot = self.H + 200.0
            close = np.array([[outer[-1, 0] + 200, outer[-1, 1]], [outer[-1, 0] + 200, foot],
                              [outer[0, 0] - 200, foot], [outer[0, 0] - 200, outer[0, 1]]])  # fmt: skip
            outer_poly, face_poly = np.vstack([outer, close]), np.vstack([face, close])
        else:
            outer_poly, face_poly = outer, face
        body = self.mask(outer_poly)
        inner = self.mask(face_poly) * body
        if shade:
            dx, dy, blur, op = shade
            self.shadow(body, dx, dy, blur, op)
            self.shadow(body, dx * 0.25, dy * 0.25, 2.0, op * 0.65)
        colour_face = self.paper(colour, grain)
        if crease:
            c = self.creases(inner, crease)
            colour_face += (c * 30)[..., None]
        if lip:
            pale = self.paper(LIP, grain * 0.5)
            # A little of the face colour shows through the core, changing slowly along the tear.
            through = np.clip(0.2 + noise(r, self.W, self.H, 22 * S) * 0.22, 0.05, 0.42)[..., None]
            pale = pale * (1 - through) + colour_face * through
            soft = (
                np.asarray(
                    Image.fromarray((inner * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.85 * S)),
                    np.float32,
                )[..., None]
                / 255
            )
            mixed = pale * (1 - soft) + colour_face * soft
        else:
            mixed = colour_face
        self.over(np.clip(mixed, 0, 255), body)
        if lip and rough > 0.3:
            self.hairs(outer, n)
        return outer

    def hairs(self, edge, n):
        r = self.rng
        img = Image.new('L', (self.W, self.H), 0)
        d = ImageDraw.Draw(img)
        inside = np.nonzero((edge[:, 0] > -20) & (edge[:, 0] < self.W + 20) & (edge[:, 1] < self.H + 20))[0]
        for i in inside[::3]:
            if r.random() < 0.75:
                continue
            x, y = edge[i]
            vx, vy = -n[i] + r.normal(0, 0.8, 2)
            length = r.gamma(1.6, 1.5) * S
            d.line([(x - vx * 2, y - vy * 2), (x + vx * length, y + vy * length)], fill=int(r.uniform(60, 150)))
        self.over(np.broadcast_to(rgb(LIP), self.rgb.shape), np.asarray(img, np.float32) / 255)

    def flat(self, points, colour, width=0, alpha=1.0):
        """An ink mark: a stroke of a marker, not a piece of paper."""
        img = Image.new('L', (self.W, self.H), 0)
        d = ImageDraw.Draw(img)
        p = smooth(points, False, 3) * S
        d.line([tuple(q) for q in p], fill=255, width=int(width * S), joint='curve')
        for x, y in (p[0], p[-1]):
            rad = width * S / 2
            d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=255)
        a = np.asarray(img, np.float32) / 255
        a = (
            a
            * np.clip(
                1 + self.speck[7 : 7 + self.H, 11 : 11 + self.W] * 0.25 + self.relief[: self.H, : self.W] * 0.12, 0, 1
            )
            * alpha
        )
        self.over(np.broadcast_to(rgb(colour), self.rgb.shape), a)

    def trim(self, top=None, bottom=None, lip=8.0):
        """Tear the picture's own top or bottom edge, leaving what is beyond it clear."""
        r = self.rng
        for points, is_top in ((top, True), (bottom, False)):
            if points is None:
                continue
            path = points if is_top else points[::-1]  # inward must point into the picture
            outer, face, n = torn(r, path, False, 0.7, lip)
            far = -200.0 if not is_top else self.H + 200.0
            close = np.array([[outer[-1, 0], far], [outer[0, 0], far]])
            body = self.mask(np.vstack([outer, close]))
            inner = self.mask(np.vstack([face, close]))
            pale = self.paper(LIP, 0.8)
            edge = np.clip(body - inner, 0, 1)[..., None]
            self.rgb = self.rgb * (1 - edge) + pale * edge * self.a[..., None]
            self.rgb *= body[..., None]
            self.a *= body
            if not is_top:  # the collage lifts off the page at its lower edge
                below = self.rgb.copy(), self.a.copy()
                self.rgb, self.a = np.zeros_like(self.rgb), np.zeros_like(self.a)
                self.shadow(below[1], 4, 7, 7, 0.28)
                self.rgb = below[0] + self.rgb * (1 - below[1][..., None])
                self.a = below[1] + self.a * (1 - below[1])

    def image(self, size=None):
        size = size or (self.w, self.h)
        chans = [self.rgb[..., i] for i in range(3)] + [self.a * 255]
        small = [np.asarray(Image.fromarray(c.astype(np.float32)).resize(size, Image.BOX), np.float32) for c in chans]
        a = small[3] / 255
        out = np.stack([np.clip(c / np.maximum(a, 1e-4), 0, 255) for c in small[:3]] + [small[3]], -1)
        return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), 'RGBA')


def save(img, name, quality=76, **kw):
    OUT.mkdir(parents=True, exist_ok=True)
    if img.getchannel('A').getextrema()[0] == 255:
        img = img.convert('RGB')
    img.save(OUT / (name + '.webp'), 'WEBP', quality=quality, method=6, alpha_quality=80, **kw)


def line(*pts):
    return list(pts)


def ellipse(cx, cy, rx, ry, rng=None, wobble=0.0, n=14):
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    k = 1 + (rng.normal(0, wobble, n) if wobble else 0)
    return list(zip(cx + np.cos(t) * rx * k, cy + np.sin(t) * ry * k))


def poly(*pts, soft=6):
    """Straight-sided cut pieces: each side keeps its corners when smoothed."""
    out = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        length = np.hypot(x1 - x0, y1 - y0)
        inset = min(soft / max(length, 1), 0.3)
        for t in (inset, 0.5, 1 - inset):
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    return out


def small(c, points, colour, lip=4.0, rough=0.34, shade=(4, 6, 5, 0.30), **kw):
    c.sheet(points, colour, closed=True, lip=lip, rough=rough, shade=shade, crease=kw.pop('crease', 0), **kw)


def cloud(c, x, y, k):
    pts = [(-115, 22), (-92, -4), (-60, -6), (-42, -32), (-2, -40), (30, -22), (58, -28), (86, -6), (118, 6),
           (108, 24), (40, 28), (-40, 27)]  # fmt: skip
    small(c, [(x + px * k, y + py * k) for px, py in pts], IVORY, lip=5, rough=0.55, shade=(5, 8, 9, 0.20))


def boat(c, x, y, k):
    at = lambda *pts: [(x + px * k, y + py * k) for px, py in pts]
    c.flat(at((2, 4), (6, -148)), INK, width=5 * k)
    small(c, poly(*at((14, -140), (88, -30), (16, -20)), soft=9), IVORY, lip=3, rough=0.25)
    small(c, poly(*at((-8, -116), (-6, -24), (-70, -28)), soft=9), SUN, lip=3, rough=0.25)
    small(c, poly(*at((6, -150), (38, -140), (6, -130)), soft=4), OCHRE, lip=2, rough=0.15)
    small(c, at((-96, -12), (-40, -8), (30, -8), (106, -18), (82, 14), (48, 34), (-30, 35), (-70, 20)), CLAY,
          lip=4, rough=0.25)  # fmt: skip
    c.flat(at((-74, 2), (-10, 8), (80, 0)), IVORY, width=4 * k, alpha=0.9)


def fish(c, x, y, k, colour, way=1):
    at = lambda *pts: [(x + px * k * way, y + py * k) for px, py in pts]
    small(c, poly(*at((-34, 0), (-66, -23), (-58, 0), (-66, 23)), soft=5), colour, lip=2.5, rough=0.2)
    small(c, at((-40, 0), (-18, -20), (14, -23), (44, -6), (48, 2), (14, 22), (-18, 18)), colour, lip=3, rough=0.22)
    small(c, ellipse(x + 26 * k * way, y - 5 * k, 7 * k, 7 * k, n=8), IVORY, lip=0, rough=0.08, shade=None)
    small(c, ellipse(x + 28 * k * way, y - 5 * k, 3.4 * k, 3.4 * k, n=6), INK, lip=0, rough=0.05, shade=None)


def hero():
    W, H = 2400, 720
    c = Canvas(W, H, 'hero')
    c.sheet(line((-60, -40), (800, -44), (1700, -38), (2460, -42)), SKY, rough=0.2, lip=0, shade=None, crease=14)
    cloud(c, 1345, 132, 1.1)
    small(c, ellipse(1845, 268, 188, 184, c.rng, 0.012, 18), SUN, lip=8, rough=0.85, shade=(8, 13, 14, 0.26),
          crease=3)  # fmt: skip
    cloud(c, 2140, 104, 0.85)
    cloud(c, 1588, 206, 0.45)
    # The far shore, back to front: a kraft ridge, a sand hill, an ochre fold and the one olive headland.
    c.sheet(line((1130, 530), (1420, 430), (1640, 392), (1800, 420), (1960, 340), (2120, 262), (2230, 290),
                 (2330, 208), (2460, 232)), KRAFT, rough=0.9, lip=7)  # fmt: skip
    c.sheet(line((1180, 540), (1340, 428), (1450, 392), (1560, 340), (1650, 352), (1760, 420), (1900, 452),
                 (2100, 430), (2460, 420)), SAND, rough=0.85, lip=8, shade=(7, 11, 11, 0.3))  # fmt: skip
    c.sheet(line((1590, 540), (1770, 446), (1890, 436), (1990, 376), (2070, 340), (2170, 372), (2280, 330),
                 (2460, 352)), OCHRE, rough=0.9, lip=8, shade=(7, 11, 11, 0.3))  # fmt: skip
    c.sheet(line((1850, 540), (1990, 434), (2090, 410), (2160, 326), (2230, 252), (2290, 232), (2350, 140),
                 (2400, 166), (2470, 128)), OLIVE, rough=1.05, lip=7, shade=(9, 14, 14, 0.36))  # fmt: skip
    boat(c, 1478, 412, 1.12)
    # The sea, far to near. The sheets cross one another, and one large one sweeps up to the right.
    c.sheet(line((-60, 436), (200, 414), (500, 442), (800, 408), (1080, 424), (1290, 396), (1490, 430),
                 (1700, 482), (1920, 444), (2160, 420), (2460, 446)),
            SEA1, rough=1.0, lip=9, shade=(7, -3, 12, 0.24), crease=9)  # fmt: skip
    c.sheet(line((-60, 474), (240, 506), (520, 466), (810, 456), (1100, 510), (1360, 532), (1600, 470),
                 (1850, 428), (2040, 462), (2240, 512), (2460, 524)),
            SEA2, rough=1.05, lip=8, shade=(8, -6, 14, 0.32), crease=9)  # fmt: skip
    fish(c, 790, 532, 0.7, SUN)
    c.sheet(line((-60, 640), (300, 654), (700, 622), (1010, 592), (1310, 590), (1580, 562), (1820, 524),
                 (2040, 474), (2230, 452), (2350, 402), (2460, 368)),
            SEA3, rough=1.15, lip=14, shade=(9, -10, 18, 0.4), crease=11)  # fmt: skip
    fish(c, 1880, 570, 0.98, OCHRE, -1)
    fish(c, 2010, 546, 0.62, IVORY, -1)
    c.sheet(line((-60, 548), (210, 524), (470, 570), (780, 634), (1150, 672), (1500, 650), (1790, 606),
                 (2030, 628), (2260, 578), (2460, 596)),
            SEA4, rough=1.1, lip=10, shade=(9, -9, 16, 0.44), crease=8)  # fmt: skip
    c.trim(top=line((-60, 12), (300, 8), (700, 17), (1100, 9), (1500, 16), (1900, 7), (2460, 13)),
           bottom=line((-60, 696), (360, 702), (760, 688), (1180, 704), (1600, 692), (2020, 706), (2460, 690)),
           lip=11)  # fmt: skip
    save(c.image(), 'hero', 72)


def strip():
    W, H = 2400, 264
    c = Canvas(W, H, 'strip')
    c.sheet(line((-60, -40), (900, -44), (1700, -38), (2460, -42)), SKY, rough=0.2, lip=0, shade=None, crease=5)
    cloud(c, 1240, 82, 0.62)
    small(c, ellipse(1900, 108, 82, 80, c.rng, 0.012, 16), SUN, lip=7, rough=0.6, crease=1)
    c.sheet(line((1560, 260), (1760, 172), (1900, 164), (2040, 122), (2130, 134), (2240, 70), (2320, 88),
                 (2460, 58)), OLIVE, rough=0.8, lip=7)  # fmt: skip
    boat(c, 1640, 160, 0.56)
    c.sheet(line((-60, 182), (250, 164), (560, 190), (880, 158), (1180, 176), (1460, 146), (1700, 178),
                 (1980, 148), (2220, 164), (2460, 136)), SEA1, rough=0.75, lip=7, shade=(6, -3, 9, 0.24))  # fmt: skip
    c.sheet(line((-60, 212), (300, 230), (640, 196), (1000, 208), (1360, 232), (1720, 216), (2000, 200),
                 (2220, 172), (2460, 150)), SEA2, rough=0.8, lip=8, shade=(7, -5, 11, 0.32))  # fmt: skip
    fish(c, 2140, 214, 0.5, OCHRE, -1)
    c.sheet(line((-60, 246), (500, 232), (940, 250), (1350, 254), (1700, 244), (2060, 250), (2460, 222)),
            SEA4, rough=0.75, lip=6, shade=(6, -5, 10, 0.34))  # fmt: skip
    c.trim(top=line((-60, 9), (400, 6), (900, 13), (1500, 7), (2000, 12), (2460, 8)),
           bottom=line((-60, 250), (500, 254), (1100, 246), (1700, 255), (2460, 247)), lip=8)  # fmt: skip
    save(c.image(), 'strip', 74)


def seabed():
    W, H = 2400, 240
    c = Canvas(W, H, 'seabed')
    c.sheet(line((-60, 62), (260, 42), (520, 66), (860, 50), (1150, 70), (1480, 46), (1800, 62), (2120, 40),
                 (2460, 58)), KRAFT, rough=1.0, lip=10, shade=(5, -5, 9, 0.2), crease=10, grain=1.25)  # fmt: skip
    for x, colour, k in ((118, OLIVE, 1.0), (178, SEA3, 0.7), (2262, OLIVE, 0.85), (2322, SUN, 0.62)):
        sway = c.rng.uniform(14, 24)
        left = [(x - 13 * k, 300), (x - 12 * k - sway, 240 - 70 * k), (x - 9 * k + sway * 0.6, 240 - 130 * k),
                (x - 2, 240 - 188 * k)]  # fmt: skip
        right = [(x + 8 * k + sway * 0.6, 240 - 128 * k), (x + 13 * k - sway, 240 - 68 * k), (x + 15 * k, 300)]
        small(c, left + right, colour, lip=3, rough=0.3)
    c.sheet(line((-60, 198), (320, 214), (700, 196), (1080, 220), (1500, 200), (1900, 218), (2460, 196)), CLAY,
            rough=0.9, lip=8, shade=(5, -4, 8, 0.2), grain=1.2)  # fmt: skip
    r = c.rng
    for x in (330, 372, 1960, 2070):
        small(c, ellipse(x, 176 + r.uniform(-12, 12), r.uniform(15, 30), r.uniform(10, 16), r, 0.05, 10),
              IVORY if x % 3 else SAND, lip=2.5, rough=0.2)  # fmt: skip
    save(c.image(), 'seabed', 72)


def dashes(c, *marks):
    for a, b in marks:
        c.flat([a, b], INK, width=7)


def company():
    c = Canvas(320, 320, 'company')
    small(c, poly((34, 122), (150, 112), (158, 276), (40, 282)), SEA1)
    small(c, poly((92, 92), (250, 84), (256, 278), (96, 282)), IVORY, lip=4)
    small(c, poly((78, 100), (168, 34), (268, 92), (258, 106), (170, 58), (90, 112)), SUN, lip=3)
    for x in (116, 196):
        for y in (122, 172):
            small(c, poly((x, y), (x + 36, y - 2), (x + 37, y + 32), (x + 1, y + 34), soft=4), SEA3, lip=2.5,
                  rough=0.18, shade=(2, 3, 2, 0.25))  # fmt: skip
    small(c, poly((152, 224), (196, 222), (198, 282), (154, 283), soft=5), CLAY, lip=2.5, rough=0.2)
    small(c, poly((24, 278), (292, 268), (298, 292), (30, 298), soft=6), OLIVE, lip=3, rough=0.4)
    dashes(c, ((270, 60), (290, 38)), ((280, 84), (306, 72)), ((250, 46), (256, 22)))
    save(c.image(), 'company', 82)


def magnet():
    c = Canvas(320, 320, 'magnet')
    small(c, ellipse(160, 164, 132, 128, c.rng, 0.03), SAND, lip=5, rough=0.5)
    t = np.linspace(np.pi, 2 * np.pi, 12)
    outer = [(160 + np.cos(a) * 88, 100 + np.sin(a) * 88) for a in t]
    inner = [(160 + np.cos(a) * 36, 100 + np.sin(a) * 36) for a in t[::-1]]
    small(c, outer + [(248, 140), (196, 140)] + inner + [(124, 140), (72, 140)], SUN, lip=4, rough=0.25)
    small(c, poly((70, 142), (125, 142), (125, 172), (70, 172), soft=5), IVORY, lip=3, rough=0.2)
    small(c, poly((195, 142), (250, 142), (250, 172), (195, 172), soft=5), IVORY, lip=3, rough=0.2)
    small(c, poly((66, 196), (252, 188), (258, 290), (72, 296), soft=7), IVORY, lip=4, rough=0.25,
          shade=(5, 8, 8, 0.34))  # fmt: skip
    c.flat([(74, 201), (163, 256)], INK, width=6)
    c.flat([(163, 256), (246, 194)], INK, width=6)
    small(c, poly((214, 262), (240, 260), (242, 280), (216, 282), soft=4), SEA2, lip=2, rough=0.12, shade=None)
    dashes(c, ((52, 180), (30, 170)), ((268, 172), (292, 162)), ((56, 150), (34, 148)), ((264, 142), (288, 134)))
    save(c.image(), 'magnet', 82)


def market():
    c = Canvas(320, 320, 'market')
    small(c, poly((28, 58), (268, 40), (284, 270), (44, 290)), SEA1, lip=5, rough=0.5)

    def wedge(cx, cy, a0, a1, radius, inner, colour, lip):
        t = np.linspace(a0, a1, 6)
        pts = [(cx + np.cos(a) * radius, cy + np.sin(a) * radius) for a in t]
        mid = (a0 + a1) / 2
        tip = [(cx + np.cos(mid) * inner, cy + np.sin(mid) * inner)]
        small(c, pts + tip, colour, lip=lip, rough=0.18, shade=(3, 4, 3, 0.25))

    # A citrus round in equal slices, one lifted out: equal on purpose, so it reads as fruit and not a chart.
    cx, cy, step = 150, 172, np.pi / 4
    open_at = 6
    t = [(open_at + 1) * step + i * step * 7 / 14 for i in range(15)]
    for radius, colour in ((108, OCHRE), (91, IVORY)):
        small(c, [(cx + np.cos(a) * radius, cy + np.sin(a) * radius) for a in t] + [(cx, cy)], colour, lip=3,
              rough=0.22)  # fmt: skip
    for i in range(8):
        if i != open_at:
            wedge(cx, cy, i * step + 0.07, (i + 1) * step - 0.07, 80, 12, '#E4A53A', 2)
    a0, a1 = open_at * step, (open_at + 1) * step
    ox, oy = cx + np.cos((a0 + a1) / 2) * 34, cy + np.sin((a0 + a1) / 2) * 34
    wedge(ox, oy, a0 - 0.02, a1 + 0.02, 112, 0, OCHRE, 3)
    wedge(ox, oy, a0 + 0.03, a1 - 0.03, 92, 6, IVORY, 2)
    wedge(ox, oy, a0 + 0.09, a1 - 0.09, 81, 18, '#E4A53A', 2)
    dashes(c, ((272, 90), (296, 74)), ((282, 120), (308, 118)))
    save(c.image(), 'market', 82)


def gear(c, cx, cy, radius, teeth, colour, turn):
    pts = []
    for i in range(teeth):
        a = turn + i * 2 * np.pi / teeth
        d = 2 * np.pi / teeth
        for off, k in ((0.0, 0.76), (0.14, 0.78), (0.24, 1.0), (0.56, 1.0), (0.66, 0.78), (0.86, 0.76)):
            pts.append((cx + np.cos(a + off * d) * radius * k, cy + np.sin(a + off * d) * radius * k))
    small(c, pts, colour, lip=3.5, rough=0.2)
    small(c, ellipse(cx, cy, radius * 0.34, radius * 0.34, c.rng, 0.02, 10), IVORY, lip=2.5, rough=0.2)
    small(c, ellipse(cx, cy, radius * 0.11, radius * 0.11, n=8), INK, lip=0, rough=0.1, shade=None)


def technical():
    c = Canvas(320, 320, 'technical')
    small(c, poly((46, 40), (262, 54), (250, 288), (32, 272)), IVORY, lip=5, rough=0.5)
    c.flat([(66, 244), (108, 244), (108, 266), (178, 266)], SEA3, width=6)
    c.flat([(196, 76), (228, 76), (228, 118)], SEA3, width=6)
    for x, y in ((66, 244), (178, 266), (196, 76), (228, 118)):
        small(c, ellipse(x, y, 11, 11, n=8), SUN, lip=2, rough=0.1, shade=(2, 3, 2, 0.25))
    gear(c, 132, 148, 88, 9, SEA2, 0.1)
    gear(c, 220, 208, 56, 7, OCHRE, 0.45)
    dashes(c, ((36, 92), (14, 78)), ((50, 60), (40, 34)))
    save(c.image(), 'technical', 82)


def empty():
    c = Canvas(560, 360, 'empty')
    small(c, ellipse(372, 126, 84, 82, c.rng, 0.012, 16), SUN, lip=5, rough=0.45)
    # A bottle lying in the water with a rolled note inside.
    small(c, [(92, 214), (112, 170), (170, 156), (300, 160), (348, 178), (372, 196), (440, 200), (446, 232),
              (374, 236), (346, 254), (296, 272), (170, 274), (110, 260)], '#A9C7C0', lip=5, rough=0.22)  # fmt: skip
    small(c, poly((440, 196), (478, 198), (478, 236), (440, 236), soft=5), CLAY, lip=3, rough=0.2)
    small(c, poly((150, 188), (300, 184), (304, 238), (152, 244), soft=7), IVORY, lip=3, rough=0.2)
    small(c, ellipse(153, 216, 13, 28, n=10), SAND, lip=2, rough=0.1)
    small(c, poly((224, 180), (246, 180), (250, 246), (228, 247), soft=5), SUN, lip=2.5, rough=0.2)
    c.flat([(124, 188), (170, 172), (262, 172)], IVORY, width=7, alpha=0.8)
    c.sheet(line((26, 262), (130, 240), (230, 264), (340, 236), (450, 262), (536, 244)), SEA1, rough=0.55, lip=7)
    c.sheet(line((12, 298), (140, 310), (270, 286), (400, 308), (548, 290)), SEA3, rough=0.55, lip=7)
    dashes(c, ((452, 92), (482, 70)), ((466, 128), (502, 122)), ((424, 66), (434, 36)))
    # Cut the sea into a rough oval so it sits on the page as one scrap.
    scrap = [
        (14, 30),
        (170, 16),
        (400, 24),
        (546, 14),
        (540, 190),
        (552, 300),
        (470, 340),
        (300, 352),
        (110, 338),
        (12, 304),
        (24, 170),
    ]
    keep = c.mask(torn(c.rng, scrap, True, 0.9, 0)[0])
    c.rgb *= keep[..., None]
    c.a *= keep
    save(c.image(), 'empty', 78)


def tape():
    c = Canvas(220, 80, 'tape')
    body = [(16, 20), (60, 17), (110, 18), (160, 15), (206, 18), (197, 25), (207, 31), (196, 39), (210, 46),
            (199, 52), (205, 61), (156, 62), (110, 60), (60, 63), (16, 61), (25, 54), (13, 47), (24, 40), (14, 32),
            (23, 27)]  # fmt: skip
    c.sheet(body, '#D6BC8C', closed=True, rough=0.22, lip=0, shade=(1, 2, 2, 0.22), crease=2, grain=1.5)
    for x in range(30, 196, 13):
        c.flat([(x + c.rng.uniform(-3, 3), 22), (x + c.rng.uniform(-3, 3), 57)], '#F1E2BD', width=2, alpha=0.18)
    c.rgb *= 0.86
    c.a *= 0.86
    save(c.image(), 'tape', 84)


def card(name, colour):
    """A torn scrap of tinted paper for one research type."""
    c = Canvas(360, 260, name)
    body = [(9, 14), (90, 8), (180, 12), (272, 7), (350, 13), (346, 90), (352, 170), (347, 246), (268, 251), (178, 246),
            (90, 252), (11, 245), (14, 168), (8, 88)]  # fmt: skip
    c.sheet(body, colour, closed=True, rough=0.62, lip=6, shade=(3, 4, 4, 0.22), crease=2, grain=0.8)
    save(c.image(), name, 78)


def cardsand():
    card('cardsand', '#F0E6D3')


def cardclay():
    card('cardclay', '#F2DACB')


def cardsky():
    card('cardsky', '#D5E2EF')


def cardsage():
    card('cardsage', '#DAE2D0')


def tile(n, rng, scale):
    """Noise that wraps both ways, made in frequency space."""
    f = np.fft.rfft2(rng.standard_normal((n, n)))
    fy, fx = np.fft.fftfreq(n)[:, None], np.fft.rfftfreq(n)[None, :]
    out = np.fft.irfft2(f * np.exp(-((np.hypot(fx, fy) * scale) ** 2)), (n, n))
    return (out / out.std()).astype(np.float32)


def grain():
    n = 320
    r = seed('grain')
    relief = tile(n, r, 3.0) * 0.6 + tile(n, r, 8.0)
    tone = (relief - np.roll(relief, (2, 2), (0, 1))) * 1.5 + tile(n, r, 1.2) * 1.0 + tile(n, r, 26) * 0.7
    fibres = Image.new('L', (n * 3, n * 3), 128)
    d = ImageDraw.Draw(fibres)
    for _ in range(420):
        x, y, a = r.uniform(0, n), r.uniform(0, n), r.uniform(0, np.pi)
        length = r.gamma(2.0, 2.6)
        shade = int(128 + r.choice([-1, 1]) * r.uniform(40, 110))
        for ox in (0, n, 2 * n):
            for oy in (0, n, 2 * n):
                d.line([(x + ox, y + oy), (x + ox + np.cos(a) * length, y + oy + np.sin(a) * length)], fill=shade)
    f = (np.asarray(fibres.crop((n, n, 2 * n, 2 * n)), np.float32) - 128) / 128
    out = rgb('#F5F1E8') + (tone * 1.15 + f * 9)[..., None]
    img = Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), 'RGB')
    OUT.mkdir(parents=True, exist_ok=True)
    img.save(OUT / 'grain.webp', 'WEBP', quality=88, method=6)


def edge():
    """A torn top edge for an HTML sheet, repeating sideways at any width."""
    n, h = 960, 30
    c = Canvas(n * 3, h, 'edge')
    r = seed('edge-path')
    ys = 13 + r.normal(0, 2.6, 16)
    pts = [(x, ys[(x // 60) % 16]) for x in range(-120, n * 3 + 180, 60)]
    # The same seeded noise must repeat every tile, so tear one period and lay it three times.
    step = 1.0
    x = np.arange(0, n, step)
    base = smooth(pts, False, 0.5)
    y = np.interp(x + n, base[:, 0], base[:, 1])

    def periodic(scale, amp):
        cells = int(round(n / scale))
        grid = r.standard_normal(cells)
        u = x / n * cells
        i = u.astype(int)
        f = u - i
        f = f * f * (3 - 2 * f)
        return (grid[i % cells] * (1 - f) + grid[(i + 1) % cells] * f) * 0.6 * amp

    outer = y + sum(periodic(w, a) for w, a in ((47, 2.0), (17, 1.3), (7, 0.9), (3, 0.6)))
    width = np.clip(4.6 + periodic(90, 2.6) + periodic(19, 1.8) + periodic(5, 1.0) + periodic(2, 0.7), 0.8, 9)
    xs = np.concatenate([x + k * n for k in range(3)])
    top = np.column_stack([xs, np.tile(outer, 3)]) * S
    face = np.column_stack([xs, np.tile(outer + width, 3)]) * S
    foot = np.array([[n * 3 * S, h * S + 40], [0, h * S + 40]])
    body = c.mask(np.vstack([top, foot]))
    inner = c.mask(np.vstack([face, foot]))
    pale = np.broadcast_to(rgb('#F4EEE0'), c.rgb.shape) * (
        1 + (c.relief[: c.H, : c.W] * 0.04 + c.speck[: c.H, : c.W] * 0.03)[..., None]
    )
    pale = np.clip(pale, 0, 255)
    colour = pale * (1 - inner[..., None]) + rgb(SHEET) * inner[..., None]
    c.shadow(body, 0, -1, 3, 0.16)
    c.over(colour, body)
    img = c.image().crop((n, 0, n * 2, h))
    img.save(OUT / 'edge.webp', 'WEBP', lossless=True, quality=100, method=6)


PIECES = (hero, strip, seabed, company, magnet, market, technical, empty, tape, grain, edge,
          cardsand, cardclay, cardsky, cardsage)  # fmt: skip

if __name__ == '__main__':
    for make in PIECES:
        if len(sys.argv) < 3 or make.__name__ in sys.argv[2:]:
            make()
            print(f'{make.__name__:10} {(OUT / (make.__name__ + ".webp")).stat().st_size / 1024:7.1f} KB')
    print(f'total {sum(p.stat().st_size for p in OUT.glob("*.webp")) / 1024:.1f} KB')
