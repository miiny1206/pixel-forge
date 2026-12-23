"""Finds the moving parts of a finished sprite and poses it, moving pixels, never redrawing.

Every pixel of a posed frame is a copy of a sprite pixel displaced by whole pixels, so frames
cannot shimmer, blur or drift off the palette. What makes that possible at 32-64 px:

  parts    the body is what survives a morphological opening; what sticks out of it (an ear, a
           tail, a curl, a foot) is a limb, bent by shifting its rows or columns, one step at a
           time, more towards the tip
  stretch  rows are repeated or dropped where that shows least (a plain stretch of belly), in
           one fixed order, never through an eye
  lean     each row shifts as one; the rows of the face shift together
  eyes     found as a pair of details that match, closed by painting them over with the skin
           around them and drawing a lid
"""
from dataclasses import dataclass, field

import numpy as np

N8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
N4 = [(-1, 0), (1, 0), (0, -1), (0, 1)]


def blobs(mask, conn=N8):
    """connected areas of a mask, each an array of (y, x)"""
    todo = {(int(y), int(x)) for y, x in zip(*np.nonzero(mask))}
    out = []
    while todo:
        stack = [todo.pop()]
        got = []
        while stack:
            y, x = stack.pop()
            got.append((y, x))
            for dy, dx in conn:
                q = (y + dy, x + dx)
                if q in todo:
                    todo.remove(q)
                    stack.append(q)
        out.append(np.array(sorted(got)))
    return sorted(out, key=len, reverse=True)


def disk(r):
    k = int(np.ceil(r))
    y, x = np.mgrid[-k:k + 1, -k:k + 1]
    return [(int(a), int(b)) for a, b in zip(y[y * y + x * x <= r * r + .5], x[y * y + x * x <= r * r + .5])]


def shifted(m, dy, dx):
    out = np.zeros_like(m)
    h, w = m.shape
    out[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)] = m[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
    return out


def erode(m, r):
    out = m.copy()
    for dy, dx in disk(r):
        out &= shifted(m, dy, dx)
    return out


def dilate(m, r):
    out = m.copy()
    for dy, dx in disk(r):
        out |= shifted(m, dy, dx)
    return out


@dataclass
class Limb:
    kind: str                    # top, left, right, foot
    px: np.ndarray               # (n, 2) y, x
    pivot: tuple                 # where it joins the body
    tip: tuple
    length: float
    upright: bool                # bent by shifting rows sideways, else columns up and down


@dataclass
class Rig:
    img: np.ndarray              # h, w, 4
    limbs: list = field(default_factory=list)
    eyes: list = field(default_factory=list)       # dicts: box, px, skin, ink
    rows: list = field(default_factory=list)       # rows to repeat or drop, best first
    cols: list = field(default_factory=list)
    faces: dict = field(default_factory=dict)      # look -> the sprite with those eyes, fine() only

    @property
    def mask(self):
        return self.img[..., 3] >= 128

    def describe(self):
        return {'size': [self.img.shape[1], self.img.shape[0]],
                'limbs': [{'kind': l.kind, 'pixels': len(l.px), 'pivot': [l.pivot[1], l.pivot[0]],
                           'tip': [l.tip[1], l.tip[0]]} for l in self.limbs],
                'eyes': [list(e['box']) for e in self.eyes]}


def lightness(c):
    return (.299 * int(c[0]) + .587 * int(c[1]) + .114 * int(c[2])) / 255


# --- finding the parts ----------------------------------------------------------------------

def find_limbs(mask):
    ys, xs = np.nonzero(mask)
    h, w = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
    pad = 8
    m = np.pad(mask, pad)
    body = blobs(m)[0]
    solid = np.zeros_like(m)
    solid[body[:, 0], body[:, 1]] = True
    solid = ~reach_outside(solid)                       # holes (a gap between arm and body) are body
    r = max(2.0, .17 * min(h, w))
    core = erode(solid, r)
    core = dilate(blobs(core)[0].size and only(blobs(core)[0], m.shape), r) & solid if core.any() else solid
    rest = m & solid & ~core
    cy, cx = np.argwhere(core).mean(0)
    top, bottom = np.argwhere(core)[:, 0].min(), np.argwhere(core)[:, 0].max()
    out = []
    for b in blobs(rest, N4):
        near = [p for p in b if any(core[p[0] + a, p[1] + c] for a, c in N4)]
        if not near or len(b) < max(4, .006 * mask.sum()):
            continue
        pivot = np.mean(near, 0)
        d = np.linalg.norm(b - pivot, axis=1)
        length = d.max()
        # a slice the opening shaved off a corner is wide and shallow: not a limb
        if length < max(2.2, .055 * max(h, w)) or length < .62 * len(near) + .8:
            continue
        tip = b[d >= length - 1].mean(0)
        v = tip - pivot
        if v[0] > 0 and pivot[0] > top + .72 * (bottom - top) and abs(v[0]) > .6 * abs(v[1]):
            kind = 'foot'
        elif v[0] < 0 and pivot[0] < top + .45 * (bottom - top) and abs(v[0]) > .45 * abs(v[1]):
            kind = 'top'
        else:
            kind = 'left' if v[1] < 0 else 'right'
        out.append(Limb(kind, b - pad, tuple(np.round(pivot - pad).astype(int).tolist()),
                        tuple(np.round(tip - pad).astype(int).tolist()), float(length), abs(v[0]) >= abs(v[1])))
    return sorted(out, key=lambda l: (l.kind, l.pivot[1]))


def only(px, shape):
    m = np.zeros(shape, bool)
    m[px[:, 0], px[:, 1]] = True
    return m


def reach_outside(m):
    """the empty pixels connected to the border"""
    for b in blobs(~m, N4):
        if (b == 0).any():
            return only(b, m.shape)
    return ~m


def find_eyes(img, forced=None):
    """A pair of small details that match, stand level either side of the middle, and are where
    light meets dark; or, side on, the one that does. Then the whole eye around each."""
    mask = img[..., 3] >= 128
    code = np.where(mask, img[..., 0].astype(int) << 16 | img[..., 1].astype(int) << 8 | img[..., 2], -1)
    if forced:
        out = []
        for x, y, w, h in forced:
            box = np.zeros_like(mask)
            box[y:y + h, x:x + w] = True
            if (box & mask).any():
                out.append(eye(img, code, np.argwhere(box & mask)))
        return out
    area = mask.sum()
    ys, xs = np.nonzero(mask)
    top, tall, wide = ys.min(), ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
    edge = mask & ~erode_edge(mask)
    light = np.vectorize(lambda c: -1 if c < 0 else lightness((c >> 16, c >> 8 & 255, c & 255)), otypes=[float])(code)
    seeds = []
    for c in np.unique(code[mask]):
        for b in blobs(code == c, N4):
            if not (max(1, .0005 * area) <= len(b) <= .05 * area) or edge[b[:, 0], b[:, 1]].any():
                continue
            y0, x0 = b.min(0)
            y1, x1 = b.max(0) + 1
            if x1 - x0 > .3 * wide or y1 - y0 > .3 * tall:
                continue
            m = only(b, mask.shape)
            ring = dilate(m, 1) & ~m & mask
            own = light[b[0][0], b[0][1]]
            step = abs(light[ring] - own).max()
            # the white of an eye is mostly framed by ink; a pupil has some white against it
            glint = own > .75 and (light[ring] < .3).mean() > .4 or own < .3 and (light[ring] > .75).mean() > .1
            seeds.append((b, (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, c, step, glint))
    best = None
    for i, a in enumerate(seeds):
        for b in seeds[i + 1:]:
            if a[5] != b[5]:
                continue
            l, r = (a, b) if a[1] < b[1] else (b, a)
            if not (a[7] and b[7]) and light[a[0][0][0], a[0][0][1]] > .3:
                continue                              # pale spots, cheeks: only a dark dot is an eye by itself
            na, nb = len(a[0]), len(b[0])
            full = min(na / (a[3] * a[4]), nb / (b[3] * b[4]))      # a line is not an eye
            gap = r[1] - l[1]
            if gap < .16 * wide or gap > .7 * wide or gap < (l[3] + r[3]) / 2 + 1 or abs(l[2] - r[2]) > max(1.01, .05 * tall):
                continue
            if min(na, nb) < .5 * max(na, nb) - 1 or abs(l[3] - r[3]) > 2 or abs(l[4] - r[4]) > 2:
                continue
            at = ((l[2] + r[2]) / 2 - top) / tall
            row = np.nonzero(mask[int((l[2] + r[2]) / 2)])[0]
            off = abs((l[1] + r[1]) / 2 - (row.min() + row.max() + 1) / 2) / wide
            score = (min(na, nb) / max(na, nb) + l[6] + r[6] + 1.2 * (l[7] and r[7])
                     + .9 * (light[l[0][0][0], l[0][0][1]] > .75)       # eye whites beat nostrils
                     + min(1, (na + nb) / (.012 * area)) + 1.5 * (full - .7)
                     - 4 * max(0, abs(at - .45) - .22) - 3 * max(0, off - .04) - 2 * abs(gap / wide - .36))
            if best is None or score > best[0]:
                best = (score, l, r)
    if best and best[0] > 1.9:
        found = [best[1], best[2]]
    else:
        one = [s for s in seeds if s[7] and (s[2] - top) / tall < .65]
        one.sort(key=lambda s: -len(s[0]))
        found = one[:1]
    return [eye(img, code, grow_eye(code, light, mask, edge, s[0], area)) for s in found]


def erode_edge(mask):
    m = np.pad(mask, 1)
    out = m.copy()
    for dy, dx in N4:
        out &= shifted(m, dy, dx)
    return out[1:-1, 1:-1]


def grow_eye(code, light, mask, edge, seed, area):
    """the seed (a white, a pupil) -> the eye: all of what the skin encloses around it, or,
    where the eye's outline runs into another line, the white and pupil alone"""
    m = only(seed, mask.shape)
    skins = [c for c in np.unique(code[mask]) if (code == c).sum() > .08 * area]
    areas = [b for c in skins for b in blobs(code == c, N4)[:2] if len(b) > .08 * area]
    for skin in sorted(areas, key=len, reverse=True):
        for b in blobs(~only(skin, mask.shape)):
            on = only(b, mask.shape)
            if (on & m).any() and len(b) <= .1 * area and not (on & edge).any() and (code[on] >= 0).all():
                y, x = np.ptp(b, 0) + 1
                if x <= 3 * y + 2 and y <= 2 * x + 2:
                    return b
    y0, x0 = seed.min(0)
    y1, x1 = seed.max(0) + 1
    out = m.copy()
    own = light[seed[0][0], seed[0][1]]
    for v in (.75, .3):
        want = (light > .75) if v == .75 else ((light < .3) & (light >= 0))
        for b in blobs(want & ~m, N4):
            on = only(b, mask.shape)
            if len(b) <= .02 * area and (dilate(on, 1) & m).any() and not (on & edge).any():
                out |= on
    if own > .75:                                     # a pupil that is part of a longer ink line
        box = np.zeros_like(m)
        box[y0:y1, x0:x1] = True
        out |= box & (light < .3) & mask & ~edge
    return np.argwhere(out)


def eye(img, code, b):
    y0, x0 = b.min(0)
    y1, x1 = b.max(0) + 1
    m = only(b, code.shape)
    mask = code >= 0
    ring = (dilate(m, 2) & ~m & mask) if (dilate(m, 2) & ~m & mask).any() else mask
    L = lambda c: lightness((c >> 16, c >> 8 & 255, c & 255))
    cols, n = np.unique(code[ring], return_counts=True)
    rank = sorted(zip(n.tolist(), cols.tolist()), reverse=True)
    # an eye drawn with an ink ring sits in skin, not in ink
    # (a heavy outline or a hat's brim can be most of what is near it: a tenth of skin is enough)
    skin = next((c for k, c in rank if .3 <= L(c) and k >= .1 * n.sum()), rank[0][1])
    rgb = lambda c: np.array([c >> 16, c >> 8 & 255, c & 255, 255], np.uint8)
    pool = np.unique(code[mask]).tolist()
    ink = min(pool, key=L) if L(skin) > .3 else max(np.unique(code[m]).tolist(), key=L)
    below = [code[y1, x] for x in range(x0, x1) if y1 < code.shape[0]]
    lined = np.mean([c == ink for c in below]) > .6 if below else False
    return {'box': (int(x0), int(y0), int(x1 - x0), int(y1 - y0)), 'px': b, 'fill': rgb(skin), 'ink': rgb(ink),
            'lined': bool(lined)}


def soft_lines(img, eyes, axis):
    """rows (axis 0) or columns (axis 1) in the order they may be repeated or dropped"""
    a = img if axis == 0 else img.transpose(1, 0, 2)
    code = np.where(a[..., 3] >= 128, a[..., 0].astype(int) << 16 | a[..., 1].astype(int) << 8 | a[..., 2], -1)
    used = np.nonzero((code >= 0).any(1))[0]
    lo, hi = used.min(), used.max()
    size = hi - lo + 1
    taboo = set()
    for e in eyes:
        x, y, w, h = e['box']
        a0, n = (y, h) if axis == 0 else (x, w)
        taboo |= set(range(a0 - 1, a0 + n + 1))
    cost = {}
    for i in range(lo + max(1, size // 8), hi - max(1, size // 10)):
        if i in taboo:
            continue
        # a line identical to both neighbours can go or double without a trace; so can one
        # where the outline just walks a pixel, a little less
        cost[i] = min((code[i] != code[i + 1]).sum(), (code[i] != code[i - 1]).sum()) \
            + .35 * abs(i - (lo + (.62 if axis == 0 else .5) * size)) / size * 10
    out = []
    while cost:
        i = min(cost, key=cost.get)
        out.append(int(i))
        for j in range(i - 2, i + 3):
            cost.pop(j, None)
    if axis == 1 and out:
        # columns go in mirrored pairs, so a stretch does not lean
        c = (lo + hi) / 2
        paired = []
        for i in out:
            j = min(out, key=lambda k: abs(k - (2 * c - i)))
            for k in (i, j):
                if k not in paired:
                    paired.append(k)
        out = paired
    return out


def build(im, eyes=None):
    """eyes: boxes to use instead of looking for them; [] leaves the face as it is drawn"""
    img = np.array(im.convert('RGBA'))
    img[img[..., 3] < 128] = 0
    img[..., 3][img[..., 3] >= 128] = 255
    rig = Rig(img)
    rig.eyes = find_eyes(img, eyes) if eyes != [] else []
    rig.limbs = find_limbs(rig.mask)
    rig.rows = soft_lines(img, rig.eyes, 0)
    rig.cols = soft_lines(img, rig.eyes, 1)
    return rig


# --- posing ---------------------------------------------------------------------------------

def draw_eyes(img, rig, look):
    if look in (None, 'open'):
        return
    for e in rig.eyes:
        x, y, w, h = e['box']
        if look == 'half':                            # on the way: the lid over the upper half
            if h < 3:
                continue
            lid = y + h // 2
            up = e['px'][e['px'][:, 0] <= lid]
            img[up[:, 0], up[:, 1]] = e['fill']
            on = up[up[:, 0] == lid]
            img[on[:, 0], on[:, 1]] = e['ink']
            continue
        img[e['px'][:, 0], e['px'][:, 1]] = e['fill']
        if e['lined']:                                # its own lower line is the closed lid
            continue
        mid = y + h // 2
        for i in range(w):
            edge = i == 0 or i == w - 1
            if look == 'happy':                       # ^
                rise = min(i, w - 1 - i, max(1, h // 2))
                yy = mid + 1 - rise
            elif look == 'sad':                       # lids falling outwards
                yy = mid + (1 if edge else 0)
            else:                                     # shut: a lid resting low
                yy = mid + (0 if edge and w > 2 else 1)
            if 0 <= yy < img.shape[0] and img[yy, x + i, 3]:
                img[yy, x + i] = e['ink']


def bend_limb(src, out, limb, bend, lift, k=1, at=0):
    """the limb, taken off `src`, put on `out` bent by `bend` px at the tip (and lifted). On a
    grid k times finer the k lines of one art pixel move as one, or its edges would fray; `at`
    is where the art's grid starts along the limb"""
    p = limb.px
    axis = 0 if limb.upright else 1
    line = (p[:, axis] - at) // k * k + k // 2 + at
    d = np.abs(line - limb.pivot[axis]) / max(1.0, abs(limb.tip[axis] - limb.pivot[axis]))
    reach = max(1, abs(limb.tip[axis] - limb.pivot[axis]))
    bend = max(-reach / 1.5, min(reach / 1.5, bend))      # steeper and the lines would tear
    s = np.round(bend * np.clip(d, 0, 1.15) ** 1.5).astype(int)
    q = p.copy()
    q[:, 1 - axis] += s
    q[:, 0] -= lift
    ok = (q[:, 0] >= 0) & (q[:, 1] >= 0) & (q[:, 0] < out.shape[0]) & (q[:, 1] < out.shape[1])
    out[q[ok, 0], q[ok, 1]] = src[p[ok, 0], p[ok, 1]]


def restack(img, order, n):
    """n rows more (or fewer): the best n lines of `order` doubled (or dropped); the feet stay"""
    n = max(-len(order), min(len(order), n))
    pick = set(order[:abs(n)])
    keep = []
    for y in range(img.shape[0]):
        if y in pick and n < 0:
            continue
        keep.append(y)
        if y in pick and n > 0:
            keep.append(y)
    out = img[keep]
    if n > 0:
        return out[n:]                                # grows upwards into the headroom
    return np.concatenate([np.zeros((-n,) + img.shape[1:], img.dtype), out]) if n else out


def widen(img, order, n):
    n = max(-len(order), min(len(order), n))
    n -= n % 2 if n > 0 else -(-n % 2)
    if not n:
        return img
    pick = set(order[:abs(n)])
    keep = []
    for x in range(img.shape[1]):
        if x in pick and n < 0:
            continue
        keep += [x, x] if x in pick else [x]
    out = img[:, keep]
    k = abs(n) // 2
    return out[:, k:-k] if n > 0 else np.pad(out, ((0, 0), (k, k), (0, 0)))


def pose(rig, stretch=0, wide=0, lean=0.0, lift=0, slide=0, bends=None, feet=None, eyes=None, pad=(0, 0)):
    """One frame. stretch / wide: pixels taller / wider; lean: pixels the top shifts sideways;
    lift, slide: pixels up and across; bends {limb index: px at the tip}; feet {index: px up};
    eyes open | half | shut | happy | sad; pad (x, y): room added left and right, and above."""
    px, py = pad
    base = rig.img.copy()
    draw_eyes(base, rig, eyes)
    h, w = base.shape[:2]
    room = np.zeros((h + py, w + 2 * px, 4), np.uint8)
    room[py:, px:px + w] = base
    out = room.copy()
    moved = [(i, l) for i, l in enumerate(rig.limbs) if (bends or {}).get(i) or (feet or {}).get(i)]
    far = []
    for i, l in moved:
        q = l.px + (py, px)
        out[q[:, 0], q[:, 1]] = 0
        far.append((i, Limb(l.kind, q, (l.pivot[0] + py, l.pivot[1] + px), (l.tip[0] + py, l.tip[1] + px),
                            l.length, l.upright)))
    body = out.copy()
    for i, l in far:
        bend_limb(room, out, l, (bends or {}).get(i, 0), (feet or {}).get(i, 0))
    keep = body[..., 3] > 0
    out[keep] = body[keep]                            # a lifted foot goes behind the body
    out = restack(out, [y + py for y in rig.rows], stretch)
    out = widen(out, [x + px for x in rig.cols], wide)
    if lean:
        ys = np.nonzero(out[..., 3].any(1))[0]
        top, foot = ys.min(), ys.max()
        tall = max(1, foot - top)
        dx = np.round(lean * ((foot - np.arange(out.shape[0])) / tall).clip(0, 1) ** 1.3).astype(int)
        if rig.eyes:                                  # the face goes over as one piece
            y0 = min(e['box'][1] for e in rig.eyes) + py - stretch
            y1 = max(e['box'][1] + e['box'][3] for e in rig.eyes) + py - stretch
            dx[max(0, y0):y1] = dx[min(len(dx) - 1, max(0, (y0 + y1) // 2))]
        for y in range(out.shape[0]):
            if dx[y]:
                out[y] = shift_row(out[y], dx[y])
    if lift:
        out = np.concatenate([out[lift:], np.zeros((lift,) + out.shape[1:], out.dtype)]) if lift > 0 else out
    if slide:
        out = np.stack([shift_row(r, slide) for r in out])
    return out


def shift_row(r, n):
    out = np.zeros_like(r)
    if n > 0:
        out[n:] = r[:-n]
    elif n < 0:
        out[:n] = r[-n:]
    else:
        out[:] = r
    return out


# --- posing on a finer grid -----------------------------------------------------------------

def fine(rig, k):
    """the same rig with every art pixel k x k, so parts can move by 1/k of a pixel"""
    limbs = []
    for l in rig.limbs:
        yy, xx = np.mgrid[:k, :k]
        px = (l.px[:, None, :] * k + np.stack([yy.ravel(), xx.ravel()], 1)[None]).reshape(-1, 2)
        mid = lambda p: (p[0] * k + k // 2, p[1] * k + k // 2)
        limbs.append(Limb(l.kind, px, mid(l.pivot), mid(l.tip), l.length * k, l.upright))
    out = Rig(rig.img.repeat(k, 0).repeat(k, 1), limbs)
    out.faces = {}
    for look in ('open', 'half', 'shut', 'happy', 'sad'):
        a = rig.img.copy()
        draw_eyes(a, rig, look)                       # eyes are drawn on the art's own grid
        out.faces[look] = a.repeat(k, 0).repeat(k, 1)
    return out


def pose_fine(rig, stretch=1.0, wide=1.0, lean=0.0, lift=0.0, slide=0.0, bends=None, feet=None, eyes='open', pad=(0, 0), k=1):
    """pose() for a rig from fine(k): stretch and wide are factors shared by every row and column
    instead of a few repeated ones, and everything lands on the fine grid. Still only copies of
    the sprite's pixels: nearest neighbour, one lookup per pixel of the frame."""
    px, py = pad
    base = rig.faces[eyes or 'open']
    h, w = base.shape[:2]
    room = np.zeros((h + py, w + 2 * px, 4), np.uint8)
    room[py:, px:px + w] = base
    out = room.copy()
    moved = [(i, l) for i, l in enumerate(rig.limbs)
             if round((bends or {}).get(i, 0)) or round((feet or {}).get(i, 0))]
    far = []
    for i, l in moved:
        q = l.px + (py, px)
        out[q[:, 0], q[:, 1]] = 0
        far.append((i, Limb(l.kind, q, (l.pivot[0] + py, l.pivot[1] + px), (l.tip[0] + py, l.tip[1] + px),
                            l.length, l.upright)))
    body = out.copy()
    for i, l in far:
        bend_limb(room, out, l, (bends or {}).get(i, 0), round((feet or {}).get(i, 0)), k, (py if l.upright else px) % k)
    keep = body[..., 3] > 0
    out[keep] = body[keep]
    # for every pixel of the frame, the pixel of the sprite that stands there
    H, W = out.shape[:2]
    ground = H
    up = (ground - np.arange(H) - .5 - lift) / stretch            # height over the ground, in the sprite
    row = np.floor(ground - up).astype(int)
    tall = max(1, h)
    art = (np.floor(up / k) + .5) * k                             # an art pixel leans as one
    shift = lean * (art / tall).clip(0, 1.2) ** 1.3 + slide
    col = np.floor((np.arange(W)[None] + .5 - W / 2 - np.round(shift)[:, None]) / wide + W / 2).astype(int)
    ok = (row >= 0) & (row < H) & (up > 0)
    inside = ok[:, None] & (col >= 0) & (col < W)
    out = np.where(inside[..., None], out[row.clip(0, H - 1)[:, None], col.clip(0, W - 1)], 0)
    return out.astype(np.uint8)
