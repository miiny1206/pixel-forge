"""A clean picture -> pixel art at its native size, on this machine, with no model.

`pxf snap` recovers a grid a picture was already drawn on. This is for a picture with NO grid:
an SVG, a vector mascot, a smooth render, a photo of a toy. Averaging it down blurs it and
taking the nearest pixel drops its lines, so instead:

  1. the colours are chosen first, in OKLab, from flat areas only (anti-aliased edge pixels are
     a mix of two colours, never a colour of their own);
  2. each sprite pixel is a vote of the picture pixels it covers, and what is thinner than one
     sprite pixel (an outline, a glint in an eye) votes with more weight, so lines survive;
  3. every sub-pixel position of the grid is tried and the one with the purest cells kept: a
     line that would have straddled two pixels lands on one;
  4. the outline is thinned to a one-pixel line where it doubles at a corner, and single stray
     pixels are absorbed.
"""
import io, os

import numpy as np
from PIL import Image

SUB = 12                 # picture pixels per sprite pixel, each way
THIN = 1.45              # vote weight of an outline thinner than a sprite pixel
GLINT = 2.3              # and of a colour that thin: an eye white between two ink lines


def load(path, side=1024):
    """a picture as RGBA; an SVG is rendered so its longer side is `side`"""
    if str(path).lower().endswith('.svg'):
        try:
            import resvg_py
        except ImportError:
            raise SystemExit('SVG input needs resvg: pip install resvg-py')
        text = open(path, encoding='utf-8').read()
        im = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=text)))).convert('RGBA')
        k = side / max(im.size)
        data = resvg_py.svg_to_bytes(svg_string=text, width=round(im.width * k), height=round(im.height * k))
        return Image.open(io.BytesIO(bytes(data))).convert('RGBA')
    return Image.open(path).convert('RGBA')


def oklab(rgb):
    c = np.asarray(rgb, float) / 255
    c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    m1 = np.array([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566],
                   [.0883024619, .2817188376, .6299787005]])
    m2 = np.array([[.2104542553, .7936177850, -.0040720468], [1.9779984951, -2.4285922050, .4505937099],
                   [.0259040371, .7827717662, -.8086757660]])
    return np.cbrt(c @ m1.T) @ m2.T


def flood_background(a, tol=.06):
    """the flat background of an opaque picture, as a mask: what the border colour reaches from
    the border, so a white belly on a white page stays"""
    h, w = a.shape[:2]
    edge = np.concatenate([a[0, :, :3], a[-1, :, :3], a[:, 0, :3], a[:, -1, :3]])
    cols, n = np.unique(edge, axis=0, return_counts=True)
    near = np.linalg.norm(oklab(a[..., :3]) - oklab(cols[n.argmax()]), axis=-1) < tol
    reach = np.zeros((h, w), bool)
    reach[0], reach[-1], reach[:, 0], reach[:, -1] = near[0], near[-1], near[:, 0], near[:, -1]
    while True:
        # sweep whole runs at a time: a few passes instead of one per pixel
        before = reach.sum()
        for ax in (0, 1):
            for flip in (False, True):
                r, m = (np.flip(reach, ax), np.flip(near, ax)) if flip else (reach, near)
                r, m = (r, m) if ax == 0 else (r.T, m.T)
                for i in range(1, len(r)):
                    r[i] |= r[i - 1] & m[i]
        if reach.sum() == before:
            return reach


def flat_areas(lab, alpha):
    """pixels whose neighbourhood is one colour: the anti-aliased seams are left out"""
    ok = alpha.copy()
    for ax in (0, 1):
        d = np.linalg.norm(np.diff(lab, axis=ax), axis=-1) < .02
        for s in (slice(1, None), slice(None, -1)):
            ix = [slice(None)] * 2
            ix[ax] = s
            ok[tuple(ix)] &= d
    return ok


def choose_colours(rgb, n, merge=.045):
    """at most n colours of the picture, by k-means in OKLab; near-identical ones are one"""
    if len(rgb) > 40000:
        rgb = rgb[np.linspace(0, len(rgb) - 1, 40000).astype(int)]
    lab = oklab(rgb)
    centre = [int(np.linalg.norm(lab - lab.mean(0), axis=1).argmin())]
    far = np.linalg.norm(lab - lab[centre[0]], axis=1)
    weight = np.ones(len(lab))
    while len(centre) < n and far.max() > merge:
        centre.append(int((far * weight).argmax()))
        far = np.minimum(far, np.linalg.norm(lab - lab[centre[-1]], axis=1))
    c = lab[centre]
    for _ in range(12):
        near = np.linalg.norm(lab[:, None] - c[None], axis=2).argmin(1)
        c = np.array([np.median(lab[near == i], 0) if (near == i).any() else c[i] for i in range(len(c))])
    near = np.linalg.norm(lab[:, None] - c[None], axis=2).argmin(1)
    # a real pixel of the picture stands for each group, so black stays exactly the ink's black
    out = []
    for i in range(len(c)):
        if (near == i).sum() >= max(3, len(lab) * .0004):
            group = np.flatnonzero(near == i)
            out.append(tuple(int(v) for v in rgb[group[np.linalg.norm(lab[group] - c[i], axis=1).argmin()]]))
    return sorted(set(out))


def box_all(mask, k):
    """True where the k x k window starting here is all True"""
    s = np.pad(np.cumsum(np.cumsum(mask.astype(int), 0), 1), ((1, 0), (1, 0)))
    full = s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k] == k * k
    out = np.zeros(mask.shape, bool)
    out[:full.shape[0], :full.shape[1]] = full
    return out


def thin_parts(label, n, k):
    """pixels of a shape too thin to hold a k x k square"""
    thin = np.zeros(label.shape, bool)
    for c in range(n):
        m = label == c
        seed = box_all(m, k)
        s = np.pad(np.cumsum(np.cumsum(np.pad(seed, ((k - 1, 0), (k - 1, 0))).astype(int), 0), 1), ((1, 0), (1, 0)))
        cover = s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k] > 0
        thin |= m & ~cover
    return thin


def neighbours(g, y, x):
    h, w = g.shape
    return {(dy, dx): g[y + dy, x + dx] if 0 <= y + dy < h and 0 <= x + dx < w else -1
            for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx}


def clean(g, votes, dark):
    """thin doubled outline corners to a clean step and absorb stray pixels"""
    h, w = g.shape
    order = np.argsort(-votes, axis=2)
    for y in range(h):
        for x in range(w):
            c = g[y, x]
            if c not in dark:
                continue
            n = neighbours(g, y, x)
            v = [d for d in ((-1, 0), (1, 0)) if n[d] == c]
            s = [d for d in ((0, -1), (0, 1)) if n[d] == c]
            if len(v) != 1 or len(s) != 1:
                continue
            corner = (v[0][0], s[0][1])                       # inside of the bend
            outside = (-v[0][0], -s[0][1])
            if n[corner] == c or n[outside] == c or n[(v[0][0], -s[0][1])] == c or n[(-v[0][0], s[0][1])] == c:
                continue
            second = [int(k) for k in order[y, x] if k != c and votes[y, x, k] > .3 * votes[y, x].sum()]
            if second and second[0] in (n[corner], n[outside]):
                g[y, x] = second[0]
    for y in range(h):
        for x in range(w):
            n = list(neighbours(g, y, x).values())
            share = votes[y, x, g[y, x]] / votes[y, x].sum()
            if g[y, x] not in n and share < .72:
                near = [c for c in n if c >= 0]
                g[y, x] = max(set(near), key=near.count)
    return g


class Grid:
    """one palette and one position of the pixel grid, for pictures reduced apart that must fit
    together (the parts of a puppet). Pictures are SUB pixels a cell with one cell of room around."""

    def __init__(self, pal):
        self.pal = pal
        self.lab = oklab(np.array(pal))
        self.dark = {i + 1 for i in range(len(pal)) if self.lab[i][0] < .42}

    def sums(self, art):
        n = len(self.pal) + 1
        lab = oklab(art[..., :3])
        dist = np.stack([np.linalg.norm(lab - c, axis=2) for c in self.lab], 2)
        label = np.where(art[..., 3] >= 128, dist.argmin(2) + 1, 0)
        thin = thin_parts(label, n, SUB) & (label > 0)
        weight = np.where(thin, np.where(np.isin(label, list(self.dark)), THIN, GLINT), 1.0)
        return np.pad(np.stack([(label == c) * weight for c in range(n)], 2).cumsum(0).cumsum(1), ((1, 0), (1, 0), (0, 0)))

    @staticmethod
    def votes(s, py, px):
        q = s[py::SUB, px::SUB]
        return q[1:, 1:] - q[:-1, 1:] - q[1:, :-1] + q[:-1, :-1]

    def phase(self, art):
        """the position, up to one cell on, with the purest cells"""
        s = self.sums(art)
        best = {}
        for py in range(SUB):
            for px in range(SUB):
                v = self.votes(s, py, px)
                on = v.argmax(2) > 0
                best[py, px] = (v.max(2) / v.sum(2))[on].mean() if on.any() else 0
        return max(best, key=best.get)

    def sprite(self, art, phase):
        """RGBA, one pixel a cell, the room included; only the drawn corner is worked on"""
        ys, xs = np.nonzero(art[..., 3])
        H, W = art.shape[0] // SUB, art.shape[1] // SUB
        out = np.zeros((H, W, 4), np.uint8)
        if not len(ys):
            return out
        y0, x0 = max(0, ys.min() // SUB - 2), max(0, xs.min() // SUB - 2)
        y1, x1 = min(H, ys.max() // SUB + 3), min(W, xs.max() // SUB + 3)
        v = self.votes(self.sums(art[y0 * SUB:y1 * SUB, x0 * SUB:x1 * SUB]), *phase)
        g = clean(v.argmax(2), v, self.dark)
        lut = np.array([(0, 0, 0, 0)] + [tuple(c) + (255,) for c in self.pal], np.uint8)
        out[y0:y0 + g.shape[0], x0:x0 + g.shape[1]] = lut[g]
        return out


def cut_out(im, bg=None):
    a = np.array(im.convert('RGBA'))
    if a[..., 3].min() == 255:
        if bg:
            a[np.linalg.norm(oklab(a[..., :3]) - oklab(np.array(bg)), axis=-1) < .06] = 0
        else:
            a[flood_background(a)] = 0
    return a


def reduce(im, w, h, colours=16, pal=None, margin=1, bg=None):
    """`im` as a w x h sprite (RGBA). The art is trimmed, scaled to fill the canvas inside
    `margin` and stands bottom-centre, the usual anchor of a sprite."""
    return reduce_set([im], w, h, colours, pal, margin, bg)[0]


def reduce_set(ims, w, h, colours=16, pal=None, margin=1, bg=None):
    """Pictures of one character on one canvas (its moods, its outfits) -> sprites on ONE grid,
    one palette, one position, so where the pictures agree the sprites are the same pixels."""
    arts = [cut_out(im, bg) for im in ims]
    if len({a.shape for a in arts}) > 1:
        raise SystemExit('pictures of a set must be the same size: %s' % sorted({a.shape[1::-1] for a in arts}))
    ys, xs = np.nonzero(np.any([a[..., 3] >= 128 for a in arts], 0))
    if not len(ys):
        raise SystemExit('nothing but background in the picture')
    arts = [a[ys.min():ys.max() + 1, xs.min():xs.max() + 1] for a in arts]
    room_w, room_h = w - 2 * margin, h - 2 * margin
    ah, aw = arts[0].shape[:2]
    f = min(room_w / aw, room_h / ah)
    tw, th = max(1, round(aw * f)), max(1, round(ah * f))
    bigs = []
    for a in arts:
        art = Image.fromarray(a).resize((round(aw * f * SUB), round(ah * f * SUB)),
                                        Image.LANCZOS if f * SUB < 1 else Image.BICUBIC)
        # room for every sub-pixel position of the grid
        big = np.zeros(((th + 2) * SUB, (tw + 2) * SUB, 4), np.uint8)
        oy, ox = (big.shape[0] - art.height) // 2, (big.shape[1] - art.width) // 2
        big[oy:oy + art.height, ox:ox + art.width] = np.array(art)
        bigs.append(big)
    if pal is None:
        some = []
        for big in bigs:
            solid = big[..., 3] >= 250
            flat = flat_areas(oklab(big[..., :3]), solid)
            px = big[..., :3][flat if flat.sum() > 50 else big[..., 3] >= 128]
            some.append(px[np.linspace(0, len(px) - 1, min(len(px), 60000 // len(bigs) + 1)).astype(int)])
        pal = choose_colours(np.concatenate(some), colours)
    pal = [tuple(c) for c in pal]
    plab = oklab(np.array(pal))
    n = len(pal) + 1
    dark = {i for i in range(1, n) if plab[i - 1][0] < .42}
    rows, cols = th + 1, tw + 1

    def votes(s, py, px):
        q = s[np.ix_(py + SUB * np.arange(rows + 1), px + SUB * np.arange(cols + 1))]
        return q[1:, 1:] - q[:-1, 1:] - q[1:, :-1] + q[:-1, :-1]

    score = np.zeros((SUB, SUB))
    sums = []
    for big in bigs:
        lab = oklab(big[..., :3])
        dist = np.stack([np.linalg.norm(lab - c, axis=2) for c in plab], 2)
        label = np.where(big[..., 3] >= 128, dist.argmin(2) + 1, 0)          # 0 is transparent
        thin = thin_parts(label, n, SUB) & (label > 0)
        weight = np.where(thin, np.where(np.isin(label, list(dark)), THIN, GLINT), 1.0)
        s = np.pad(np.stack([(label == c) * weight for c in range(n)], 2).cumsum(0).cumsum(1),
                   ((1, 0), (1, 0), (0, 0)))
        sums.append(s)
        for py in range(SUB):
            for px in range(SUB):
                v = votes(s, py, px)
                g = v.argmax(2)
                on = np.nonzero(g)
                if not len(on[0]):
                    score[py, px] -= 9
                    continue
                x0, x1 = on[1].min(), on[1].max()
                cut = g[:, x0:x1 + 1]
                # a symmetric drawing should give a symmetric sprite
                mirror = (cut == cut[:, ::-1])[cut > 0].mean()
                span = max(0, x1 - x0 + 1 - room_w) + max(0, on[0].max() - on[0].min() + 1 - room_h)
                score[py, px] += (v.max(2) / v.sum(2))[on].mean() + .25 * mirror - span
    py, px = np.unravel_index(score.argmax(), score.shape)
    grids = []
    for s in sums:
        v = votes(s, py, px)
        grids.append(clean(v.argmax(2), v, dark))
    ys, xs = np.nonzero(np.any([g > 0 for g in grids], 0))
    lut = np.array([(0, 0, 0, 0)] + [c + (255,) for c in pal], np.uint8)
    out = []
    for g in grids:
        g = g[ys.min():ys.max() + 1, xs.min():xs.max() + 1][:h, :w]
        a = np.zeros((h, w, 4), np.uint8)
        y0, x0 = max(0, h - margin - g.shape[0]), (w - g.shape[1]) // 2
        a[y0:y0 + g.shape[0], x0:x0 + g.shape[1]] = lut[g]
        out.append(Image.fromarray(a))
    return out


def grid_fit(im, lo=4, hi=80):
    """(cell size, score 0..1): how strongly the picture's edges repeat at one spacing, both ways.
    Read as a harmonic, not by counting edges on grid lines, so a blurred upscale and a cell
    of 21.3 pixels still show. Pixel art scores high, a smooth drawing low."""
    a = np.array(im.convert('RGBA')).astype(float)
    rgb = a[..., :3] * (a[..., 3:] / 255)
    side = []
    for ax in (1, 0):
        d = np.abs(np.diff(rgb, axis=ax)).sum(2)
        e = np.where(d > 24, d, 0).sum(1 - ax)
        if not e.any():
            return 0, 0.0
        side.append(np.minimum(e, np.percentile(e[e > 0], 95)))       # one long line is not a grid
    hi = min(hi, min(im.size) / 8)
    if hi <= lo:
        return 0, 0.0
    longest = max(len(e) for e in side)
    ks = [float(lo)]
    while ks[-1] < hi:
        ks.append(ks[-1] + ks[-1] ** 2 / (6 * longest))               # fine enough not to drift past one
    ks = np.array(ks)
    fit = np.ones(len(ks))
    for e in side:
        x = np.arange(len(e))
        fit = np.minimum(fit, np.abs(np.exp(-2j * np.pi * x[None] / ks[:, None]) @ e) / e.sum())
    # a grid of 10 also fits one of 5: the largest that explains the edges as well is the real one
    k = max(np.flatnonzero(fit >= .9 * fit.max()), key=lambda i: ks[i])
    near = np.flatnonzero(np.abs(ks - ks[k]) < .06 * ks[k])
    k = near[fit[near].argmax()]
    return float(ks[k]), float(fit[k])
