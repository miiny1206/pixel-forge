"""A drawing in parts -> a pixel puppet: each part its own sprite, moving on its own.

    pixel-forge puppet dragon.svg out/dragon [--motion idle|happy|...|all|my.json]
                       [--wear hat=m6,...] [--colors N] [--smooth K] [--fps F]

`move` takes one flat sprite, so all it can do is bend the whole picture. When the character is
an SVG whose parts are separate, this does what an animator does instead: the head turns (the
muzzle slides further than the eyes, the ears the other way, which reads as depth), ears and
whiskers lag behind, arms go up, the tail wags, a hat hops. Nothing is sheared.

Every part becomes pixels ONCE, on one grid and one palette; a part that rotates is pixelled at
each of its angles, so its edges are always real pixel art. The motion only places those pieces.

The SVG, attributes on <svg>:
    data-cell="3.6"          drawing units per art pixel; the viewBox is a whole number of them
    data-ground, data-neck   the y it stands on; "x,y" the head turns about
parts, in painting order, <g data-part="ear_l" ...>:
    data-on="head"           rides on the head; else on the body
    data-depth               how far it slides when the head turns: 1 the nose, 0 the skull, < 0 behind
    data-pivot, data-angles  "x,y" and the angles it is drawn at, clockwise
    data-loose               how much it swings behind the motion, and to which side
    data-hop                 how much it lifts off when the character falls (a hat)
and inside a part, its looks: <g data-look="open">, the first one at rest; data-hides="horns"
names parts a look covers. A part with no looks has one.

Out come atlas.png + puppet.json (the pieces, and every motion baked to `fps` samples a second:
an app draws the pieces itself, so it moves at the screen's own rate from a file of a few KB)
and, for each motion, the usual frames, sheet and preview.

puppet.json: cell counts are art pixels. pieces: {part: {look: [[x, y, w, h, left, top], one per
angle]}}. motions: {name: {ms, loop, body, head: [dx, dy, sx, sy per sample], parts: {name:
[dx, dy, look, angle per sample]}}}; body scales about (middle, ground), head about the neck.
"""
import copy, io, json, math, os, sys
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

from . import forge, reduce as red
from .motion import at, trim_all

NS = 'http://www.w3.org/2000/svg'
ET.register_namespace('', NS)
SWAY = 2.6               # art pixels a part of depth 1 slides at a full turn

BLINK = lambda *ts: [[0, 'open']] + [k for t, look in ts for k in
                                     ([t, 'half'], [t + .012, 'shut'], [t + .034, 'half'], [t + .046, look])]
# lift, bob, nod and x./y. in art pixels; breath, squash as shares of the height; turn -1..1; swing in degrees
MOTIONS = {
    # breathes, looks about, thinks nothing of it
    'idle': {'ms': 6400, 'loop': True, 'tracks': {
        'breath': [[0, 0], [.125, .035], [.25, 0], [.375, .035], [.5, 0], [.625, .035], [.75, 0], [.875, .035], [1, 0]],
        'bob': [[0, 0], [.03, .15], [.155, -.35], [.28, .15], [.405, -.35], [.53, .15], [.655, -.35], [.78, .15], [.905, -.35], [1, 0]],
        'turn': [[0, 0], [.30, 0], [.35, -1, 'inout'], [.52, -1], [.58, .85, 'inout'], [.76, .85], [.82, 0, 'inout'], [1, 0]],
        'nod': [[0, 0], [.30, 0], [.33, .7], [.37, -.2], [.53, -.2], [.56, .8], [.60, 0], [1, 0]],
        'swing.tail': [[0, 0], [.08, -14], [.16, 6], [.24, -14], [.32, 4], [.40, 0], [.70, 0], [.76, -16], [.84, 6], [.92, -10], [1, 0]],
        'look.eyes': BLINK((.12, 'open'), (.30, 'left'), (.53, 'right'), (.77, 'open'))}},
    # crouch, throw the arms up, two hops. A reaction has its face on from the first sample, and
    # ends on the one idle starts with
    'happy': {'ms': 1500, 'loop': False, 'tracks': {
        'squash': [[0, 0], [.09, -.13], [.17, .10], [.27, 0], [.40, .05], [.45, -.14], [.53, .09], [.62, 0], [.72, .04], [.77, -.10], [.86, .03], [1, 0]],
        'lift': [[0, 0], [.13, 0], [.28, 13, 'out'], [.43, 0, 'in'], [.50, 0], [.61, 8, 'out'], [.74, 0, 'in'], [1, 0]],
        'nod': [[0, 0], [.09, 2.2], [.20, -1.6], [.38, -.6], [.45, 2.2], [.55, -1.2], [.77, 1.6], [.9, 0], [1, 0]],
        'turn': [[0, 0], [.2, -.5], [.55, .5], [.9, 0], [1, 0]],
        'swing.arm_l': [[0, 0], [.08, 10], [.20, 140, 'out'], [.32, 105], [.42, 140], [.50, 110], [.60, 140], [.78, 120], [.93, 0], [1, 0]],
        'swing.arm_r': [[0, 0], [.08, -10], [.20, -140, 'out'], [.32, -105], [.42, -140], [.50, -110], [.60, -140], [.78, -120], [.93, 0], [1, 0]],
        'swing.tail': [[0, 0], [.15, 14], [.3, -22], [.45, 12], [.6, -22], [.75, 10], [.9, -10], [1, 0]],
        'look.eyes': [[0, 'happy'], [.95, 'open']], 'look.mouth': [[0, 'happy'], [.95, 'flat']],
        'look.whisker_l': [[0, 'up']], 'look.whisker_r': [[0, 'up']]}},
    # sinks, two sobs, tears in turn
    'sad': {'ms': 3200, 'loop': False, 'tracks': {
        'breath': [[0, 0], [.10, -.05], [.30, -.05], [.33, -.01], [.38, -.06], [.41, -.02], [.46, -.06], [.66, -.05], [.69, -.01], [.74, -.06], [.90, -.05], [1, 0]],
        'nod': [[0, 0], [.10, 2.6], [.30, 2.8], [.33, 1.8], [.38, 3], [.41, 2], [.46, 3], [.66, 2.8], [.69, 1.8], [.74, 3], [.90, 2.6], [1, 0]],
        'turn': [[0, 0], [.12, -.35], [.5, -.35], [.62, .35], [.9, .35], [1, 0]],
        'swing.ear_l': [[0, 0], [.1, -18], [.9, -18], [1, 0]], 'swing.ear_r': [[0, 0], [.1, 18], [.9, 18], [1, 0]],
        'swing.tail': [[0, 0], [.12, 14], [.9, 14], [1, 0]],
        'look.eyes': [[0, 'sad'], [.33, 'shut'], [.37, 'sad'], [.41, 'shut'], [.45, 'sad'], [.69, 'shut'], [.73, 'sad'], [.96, 'open']],
        'look.mouth': [[0, 'sad']],
        'look.tears': [[0, 'none'], [.14, 'a'], [.20, 'b'], [.25, 'c'], [.30, 'none'], [.36, 'd'], [.42, 'e'], [.47, 'f'], [.52, 'none'],
                       [.56, 'a'], [.62, 'b'], [.67, 'c'], [.72, 'none'], [.76, 'd'], [.81, 'e'], [.86, 'f'], [.90, 'none']],
        'y.tears': [[0, 0], [.14, 0, 'step'], [.20, 3, 'linear'], [.2001, 0, 'step'], [.25, 4, 'linear'], [.2501, 0, 'step'], [.30, 4, 'linear'], [.36, 0, 'step'],
                    [.42, 3, 'linear'], [.4201, 0, 'step'], [.47, 4, 'linear'], [.4701, 0, 'step'], [.52, 4, 'linear'], [.56, 0, 'step'],
                    [.62, 3, 'linear'], [.6201, 0, 'step'], [.67, 4, 'linear'], [.6701, 0, 'step'], [.72, 4, 'linear'], [.76, 0, 'step'],
                    [.81, 3, 'linear'], [.8101, 0, 'step'], [.86, 4, 'linear'], [.8601, 0, 'step'], [.90, 4, 'linear'], [1, 0, 'step']]}},
    # the head hangs to one side, a bubble at the nose, a z on its way up
    'sleep': {'ms': 4800, 'loop': True, 'tracks': {
        'breath': [[0, -.05], [.42, .02], [.55, .02], [1, -.05]], 'nod': [[0, 3.2], [.45, 1.8], [.55, 1.8], [1, 3.2]],
        'turn': [[0, .55], [.5, .4], [1, .55]],
        'swing.ear_l': [[0, -16], [.5, -8], [1, -16]], 'swing.ear_r': [[0, 16], [.5, 8], [1, 16]], 'swing.tail': [[0, 14], [.5, 6], [1, 14]],
        'look.eyes': [[0, 'sleep']], 'look.mouth': [[0, 'sleep']],
        'look.bubble': [[0, 's'], [.10, 'none'], [.50, 's'], [.60, 'm'], [.70, 'l'], [.80, 'xl'], [.94, 'l'], [.97, 'm']],
        'look.zed': [[0, 'none'], [.08, 's'], [.24, 'l'], [.52, 'none']],
        'x.zed': [[0, 0], [.08, 0, 'step'], [.2, 2], [.32, 0], [.44, 2], [.52, 1], [1, 0, 'step']],
        'y.zed': [[0, 6], [.08, 6, 'step'], [.52, -9, 'linear'], [1, 6, 'step']]}},
    # one arm up, the head leaning in
    'wave': {'ms': 2000, 'loop': False, 'tracks': {
        'swing.arm_r': [[0, 0], [.18, -130, 'out'], [.30, -100], [.42, -140], [.54, -100], [.66, -140], [.76, -120], [.95, 0], [1, 0]],
        'turn': [[0, 0], [.2, .6], [.75, .6], [.95, 0], [1, 0]], 'nod': [[0, 0], [.08, 1.6], [.2, -.6], [.75, -.4], [.85, 1], [1, 0]],
        'breath': [[0, 0], [.08, -.05], [.2, .04], [.75, .03], [.86, -.03], [1, 0]],
        'look.eyes': [[0, 'open'], [.12, 'happy'], [.86, 'open']],
        'look.mouth': [[0, 'flat'], [.12, 'happy'], [.86, 'flat']]}},
}


class Part:
    def __init__(self, g):
        d = {k[5:]: v for k, v in g.attrib.items() if k.startswith('data-')}
        self.name = d['part']
        self.head = d.get('on') == 'head'
        self.depth, self.loose, self.hop = (float(d.get(k, 0)) for k in ('depth', 'loose', 'hop'))
        self.pivot = [float(v) for v in d['pivot'].split(',')] if 'pivot' in d else None
        self.angles = [float(v) for v in d['angles'].split(',')] if 'angles' in d else [0.0]
        if len(self.angles) > 1 and not self.pivot:
            raise SystemExit('%s: data-angles needs a data-pivot' % self.name)
        looks = [k for k in g if k.get('data-look')]
        self.looks = [k.get('data-look') for k in looks] or ['']
        self.hides = {k.get('data-look'): k.get('data-hides', '').split() for k in looks}


class Puppet:
    """the parsed SVG, then its pieces: {(part, look, angle index): (RGBA array, left, top)}"""

    def __init__(self, path, colours=16):
        self.root = ET.parse(path).getroot()
        need = [k for k in ('data-cell', 'viewBox') if not self.root.get(k)]
        if need:
            raise SystemExit('%s: <svg> has no %s (see pixel-forge puppet)' % (path, ', '.join(need)))
        self.cell = float(self.root.get('data-cell'))
        x, y, w, h = (float(v) for v in self.root.get('viewBox').replace(',', ' ').split())
        self.x, self.y, self.w, self.h = x, y, round(w / self.cell), round(h / self.cell)
        if abs(self.w * self.cell - w) > .01 or abs(self.h * self.cell - h) > .01:
            raise SystemExit('%s: the viewBox %gx%g is not a whole number of %g cells' % (path, w, h, self.cell))
        neck = [float(v) for v in self.root.get('data-neck', '%g,%g' % (x + w / 2, y + h / 2)).split(',')]
        self.ground = (float(self.root.get('data-ground', y + h)) - y) / self.cell
        self.neck = [(neck[0] - x) / self.cell, (neck[1] - y) / self.cell]
        self.parts = [Part(g) for g in self.root.iter('{%s}g' % NS) if g.get('data-part')]
        if not self.parts:
            raise SystemExit('%s has no <g data-part="...">' % path)
        names = [p.name for p in self.parts]
        if len(set(names)) < len(names):
            raise SystemExit('%s: two parts share a name: %s' % (path, sorted({n for n in names if names.count(n) > 1})))
        self.bake(colours)

    def draw(self, show):
        """the picture with only these parts in it: {name: (look, angle)}, SUB pixels a cell, one cell of room around"""
        import resvg_py
        root = copy.deepcopy(self.root)
        above = {c: p for p in root.iter() for c in p}
        for g in [g for g in root.iter('{%s}g' % NS) if g.get('data-part')]:
            if g.get('data-part') not in show:
                above[g].remove(g)
                continue
            look, angle = show[g.get('data-part')]
            for k in [k for k in g if k.get('data-look')]:
                if k.get('data-look') == look:
                    k.attrib.pop('display', None)
                else:
                    g.remove(k)
            if angle:
                g.set('transform', 'rotate(%g %s)' % (angle, g.get('data-pivot').replace(',', ' ')))
        c = self.cell
        root.set('viewBox', '%g %g %g %g' % (self.x - c, self.y - c, (self.w + 2) * c, (self.h + 2) * c))
        W, H = (self.w + 2) * red.SUB, (self.h + 2) * red.SUB
        for k, v in (('width', W), ('height', H)):
            root.set(k, str(v))
        data = resvg_py.svg_to_bytes(svg_string=ET.tostring(root, encoding='unicode'), width=W, height=H)
        im = Image.open(io.BytesIO(bytes(data))).convert('RGBA')
        return np.array(im if im.size == (W, H) else im.resize((W, H), Image.LANCZOS))

    def bake(self, colours):
        rest = self.draw({p.name: (p.looks[0], 0) for p in self.parts})
        drawn, some = {}, []
        for p in self.parts:
            for look in p.looks:
                for i, a in enumerate(p.angles):
                    art = self.draw({p.name: (look, a)})
                    if art[..., 3].any():
                        drawn[p.name, look, i] = art
                        if a == min(p.angles, key=abs):
                            flat = red.flat_areas(red.oklab(art[..., :3]), art[..., 3] >= 250)
                            some.append(art[..., :3][flat][::7])
        self.pal = [tuple(int(v) for v in c) for c in red.choose_colours(np.concatenate(some), colours)]
        self.grid = red.Grid(self.pal)
        phase = self.grid.phase(rest)
        self.pieces = {}
        for key, art in drawn.items():
            a = self.grid.sprite(art, phase)
            ys, xs = np.nonzero(a[..., 3])
            if len(ys):                                # the first cell is the room around
                y0, x0 = ys.min(), xs.min()
                self.pieces[key] = (a[y0:ys.max() + 1, x0:xs.max() + 1], int(x0) - 1, int(y0) - 1)

    # --- motion -------------------------------------------------------------------------

    def act(self, motion, fps=30):
        """a motion as samples: {ms, loop, n, body, head, parts: {name: [dx, dy, look, angle index]}}"""
        tr = dict(motion['tracks'])
        known = {'lift', 'bob', 'nod', 'turn', 'breath', 'squash'}
        names = {p.name: p for p in self.parts}
        for t, keys in tr.items():
            kind, _, who = t.partition('.')
            if t not in known and kind not in ('swing', 'look', 'x', 'y'):
                raise SystemExit('no track "%s": use %s, swing.PART, look.PART, x.PART, y.PART' % (t, ', '.join(sorted(known))))
            if [k[0] for k in keys] != sorted(k[0] for k in keys):
                raise SystemExit('%s: the keys are not in order of time' % t)
        n = max(2, round(motion['ms'] * fps / 1000))
        loop = motion.get('loop', True)
        # a loop ends one sample before it starts again; a one-off ends on its last key
        ts = [i / n if loop else i / (n - 1) for i in range(n)]
        c = {t: np.array([at(tr[t], u) if t in tr else 0.0 for u in ts], float) for t in known}
        tall = (1 + c['breath']) * (1 + c['squash'])
        wide = 1 - .55 * c['squash'] - .25 * c['breath']
        rise = self.ground - self.neck[1]
        head_y = rise * (1 - tall) + c['bob'] + c['nod'] * .45 - c['lift']
        head_x = c['turn'] * .9
        body = np.stack([np.zeros(n), -c['lift'], wide, tall], 1)
        head = np.stack([head_x, head_y, 1 - .35 * c['squash'], 1 + .35 * c['squash']], 1)
        lag = lambda v: v - follow(v, motion['ms'] / 1000 / n, loop)
        drag, slip, fall = lag(head_y), lag(head_x + c['turn'] * SWAY), lag(-c['lift'] + rise * (1 - tall))
        parts = {}
        for p in self.parts:
            x, y = np.zeros(n), np.zeros(n)
            if p.head:
                x, y = c['turn'] * p.depth * SWAY, c['nod'] * p.depth * .75
            for k, v in (('x', x), ('y', y)):
                if k + '.' + p.name in tr:
                    v += [at(tr[k + '.' + p.name], u) for u in ts]
            swing = np.array([at(tr['swing.' + p.name], u) if 'swing.' + p.name in tr else 0.0 for u in ts], float)
            # going up, what hangs loose is left below; turning, it is left on the other side
            swing += p.loose * (-7 * drag) + abs(p.loose) * 3 * slip
            y -= np.maximum(0, p.hop * fall)
            angle = [int(np.argmin([abs(a - s) for a in p.angles])) for s in swing]
            want = [at(tr['look.' + p.name], u) for u in ts] if 'look.' + p.name in tr else [p.looks[0]] * n
            look = [v if v in p.looks else p.looks[0] for v in want]
            parts[p.name] = [x, y, look, angle]
        return {'ms': motion['ms'], 'loop': loop, 'n': n, 'body': body, 'head': head, 'parts': parts}

    def frame(self, act, i, wear=None, k=4, pad=(8, 18)):
        """sample i as an image, k image pixels an art pixel"""
        W, H = (self.w + 2 * pad[0]) * k, (self.h + pad[1]) * k
        out = np.zeros((H, W, 4), np.uint8)
        wear = wear or {}
        hidden = {h for p in self.parts for h in p.hides.get(wear.get(p.name, act['parts'][p.name][2][i]), ())}
        for p in self.parts:
            x, y, look, angle = (v[i] for v in act['parts'][p.name])
            piece = self.pieces.get((p.name, wear.get(p.name, look), angle))
            if piece is None or p.name in hidden:
                continue
            art, left, top = piece
            bx, by, sx, sy = act['head' if p.head else 'body'][i]
            ox, oy = self.neck if p.head else (self.neck[0], self.ground)
            edge = lambda v, o, s, d, m: int(math.floor(((v - o) * s + o + d + m) * k + .5))
            x0, x1 = edge(left + x, ox, sx, bx, pad[0]), edge(left + x + art.shape[1], ox, sx, bx, pad[0])
            y0, y1 = edge(top + y, oy, sy, by, pad[1]), edge(top + y + art.shape[0], oy, sy, by, pad[1])
            yy = np.arange(max(0, y0), min(H, y1))
            xx = np.arange(max(0, x0), min(W, x1))
            if not len(yy) or not len(xx):
                continue
            src = art[((yy - y0) * art.shape[0] // (y1 - y0))[:, None], (xx - x0) * art.shape[1] // (x1 - x0)]
            spot = out[yy[0]:yy[-1] + 1, xx[0]:xx[-1] + 1]
            on = src[..., 3] > 0
            spot[on] = src[on]
        return out

    # --- files --------------------------------------------------------------------------

    def atlas(self, width=256):
        """all pieces on one sheet, tallest first, and where each one is"""
        order = sorted(self.pieces, key=lambda k: -self.pieces[k][0].shape[0])
        x = y = row = 0
        spots, same = {}, {}
        for key in order:
            a, left, top = self.pieces[key]
            h, w = a.shape[:2]
            twin = same.get((h, w, a.tobytes()))
            if twin is None:
                if x + w > width:
                    x, y, row = 0, y + row + 1, 0
                twin = same[h, w, a.tobytes()] = (x, y)
                x, row = x + w + 1, max(row, h)
            spots[key] = [twin[0], twin[1], w, h, left, top]
        sheet = np.zeros((y + row, width, 4), np.uint8)
        for key, (sx, sy, w, h, _, _) in spots.items():
            sheet[sy:sy + h, sx:sx + w] = self.pieces[key][0]
        return Image.fromarray(sheet), spots

    def save(self, outdir, acts):
        os.makedirs(outdir, exist_ok=True)
        sheet, spots = self.atlas()
        sheet.save(os.path.join(outdir, 'atlas.png'), optimize=True)
        rest = [self.pieces[p.name, p.looks[0], int(np.argmin(np.abs(p.angles)))] for p in self.parts
                if (p.name, p.looks[0], int(np.argmin(np.abs(p.angles)))) in self.pieces]
        box = [min(q[1] for q in rest), min(q[2] for q in rest),
               max(q[1] + q[0].shape[1] for q in rest), max(q[2] + q[0].shape[0] for q in rest)]
        r = lambda v: [round(float(x), 2) + 0.0 for x in v]
        meta = {'width': self.w, 'height': self.h, 'box': box, 'ground': round(self.ground, 2), 'neck': r(self.neck),
                'parts': [{'name': p.name, 'on': 'head' if p.head else 'body', 'looks': p.looks,
                           'hides': {k: v for k, v in p.hides.items() if v},
                           'pieces': [[spots.get((p.name, look, i)) for i in range(len(p.angles))] for look in p.looks]} for p in self.parts],
                'motions': {}}
        for name, a in acts.items():
            still = {}
            for p in self.parts:
                x, y, look, angle = a['parts'][p.name]
                # a value that never changes is written once
                one = lambda v: v[:1] if len(set(v)) == 1 else v
                still[p.name] = [one(r(x)), one(r(y)), one([p.looks.index(v) for v in look]), one(angle)]
            meta['motions'][name] = {'ms': a['ms'], 'loop': a['loop'], 'samples': a['n'],
                                     'body': [r(v) if j < 2 else [round(float(q), 3) for q in v] for j, v in enumerate(a['body'].T)],
                                     'head': [r(v) if j < 2 else [round(float(q), 3) for q in v] for j, v in enumerate(a['head'].T)],
                                     'parts': still}
        json.dump(meta, open(os.path.join(outdir, 'puppet.json'), 'w'), separators=(',', ':'))
        return meta


def follow(v, dt, loop, hz=2.6, damp=.38):
    """where something on a spring is while its hook goes along v"""
    w = 2 * math.pi * hz
    seq = np.concatenate([v] * 3) if loop else v
    x, s, out = seq[0], 0.0, []
    for q in seq:
        for _ in range(8):
            s += (w * w * (q - x) - 2 * damp * w * s) * dt / 8
            x += s * dt / 8
        out.append(x)
    return np.array(out[-len(v):])


def puppet(src, outdir, motion='all', wear=None, colours=16, smooth=4, fps=30):
    pup = Puppet(src, colours)
    if isinstance(motion, dict):
        jobs = {motion.get('name', 'custom'): motion}
    elif motion == 'all':
        jobs = dict(MOTIONS)
    elif os.path.isfile(motion):
        jobs = {os.path.splitext(os.path.basename(motion))[0]: json.load(open(motion, encoding='utf-8'))}
    else:
        bad = [m for m in motion.split(',') if m not in MOTIONS]
        if bad:
            raise SystemExit('no motion "%s": use %s, all, or a JSON file' % (bad[0], ', '.join(MOTIONS)))
        jobs = {m: MOTIONS[m] for m in motion.split(',')}
    for name, look in (wear or {}).items():
        part = next((p for p in pup.parts if p.name == name), None)
        if not part or look not in part.looks:
            raise SystemExit('nothing to wear: %s=%s' % (name, look))
    acts = {k: pup.act(m, fps) for k, m in jobs.items()}
    pup.save(outdir, acts)
    print('%s: %d parts, %d pieces, %d colours, %dx%d' % (os.path.basename(src), len(pup.parts), len(pup.pieces), len(pup.pal), pup.w, pup.h))
    for name, a in acts.items():
        step = a['ms'] / a['n']
        ends = [round((i + 1) * step) for i in range(a['n'])]
        seq = []
        for i in range(a['n']):
            f = pup.frame(a, i, wear, smooth)
            ms = ends[i] - (ends[i - 1] if i else 0)
            if seq and np.array_equal(seq[-1][0], f):
                seq[-1][1] += ms
            else:
                seq.append([f, ms])
        seq = trim_all(seq, smooth)
        d = os.path.join(outdir, name)
        fdir = os.path.join(d, 'frames')
        os.makedirs(fdir, exist_ok=True)
        for old in os.listdir(fdir):
            if old.endswith('.png'):
                os.remove(os.path.join(fdir, old))
        for i, (f, _) in enumerate(seq):
            f.save(os.path.join(fdir, '%03d.png' % i))
        forge.bundle(fdir, zoom=max(1, round(6 / smooth)), out=d, durations=[ms for _, ms in seq], pixel=smooth)
        print('%s: %d frames, %d ms, %dx%d' % (name, len(seq), a['ms'], *seq[0][0].size))
    return pup, acts


def main():
    argv = sys.argv[1:]
    if not argv or '--help' in argv or '-h' in argv:
        raise SystemExit(__doc__)
    opt = lambda n, d, t=str: forge._opt(argv, n, d, t)
    motion, wear = opt('--motion', 'all'), opt('--wear', '')
    colours, smooth, fps = opt('--colors', 16, int), opt('--smooth', 4, int), opt('--fps', 30, float)
    pos = [a for i, a in enumerate(argv) if not a.startswith('--') and not (i and argv[i - 1].startswith('--'))]
    if len(pos) != 2:
        raise SystemExit(__doc__)
    puppet(pos[0], pos[1], motion, dict(p.split('=', 1) for p in wear.split(',') if p), colours, smooth, fps)
