"""Animates a finished sprite on this machine: no model, no key, no hand clean-up.

    pixel-forge move <sprite.png> <outdir> [--motion NAME|FILE.json|all] [--eyes x,y,w,h;x,y,w,h | none]
                     [--strength S] [--smooth K] [--fps F] [--zoom K]

rig.py finds the parts (--eyes none leaves the face as drawn, for a sprite that already has its
expression); a motion is a few eased curves over them; loose parts (ears, a tail, a
curl) are not animated at all but simulated: each hangs on a damped spring from the body, so it
starts late, overshoots and settles, which is what an animator does by hand.

Every frame is made of the sprite's own pixels, moved. How finely is --smooth:

    --smooth 4   (default) each art pixel is drawn 4x4 and parts move by a quarter of it, 30
                 times a second: fluid on a phone or a web page, where a sprite is shown
                 enlarged anyway. Frames come out 4x the sprite's size; show them at a size that
                 is a multiple of that, or let the screen's own pixels do.
    --smooth 1   whole art pixels only, one image pixel per art pixel: for an engine or a jam
                 with a strict grid. Steps are visible: that is the look.

Frames that come out the same become one longer hold.

The sprite stays one flat picture, so it can breathe and hop but not turn its head. For a character
drawn in parts (an SVG), `pixel-forge puppet` moves the parts themselves and looks far more alive.

A motion file (what an agent writes to make a new one):

    {"ms": 900, "tracks": {
        "stretch": [[0, 0], [0.5, 0.05], [1, 0]],
        "lift":    [[0, 0], [0.3, 0], [0.55, 0.3, "out"], [0.8, 0, "in"], [1, 0]],
        "eyes":    [[0, "happy"]]}}

Times run 0..1; a key is [time, value, ease]. Without an ease the curve runs smoothly through
the keys, round the loop's seam too, and only rests at a peak; an ease (in, out, inout, linear,
step) shapes the way INTO that key instead, for a throw, a fall, a hit. Values are fractions of the sprite's height, so one motion
fits every size:
    stretch  taller (+) or squashed (-); the width gives way by itself
    lift     off the ground          slide  across        lean  the top goes sideways
    top      bend of what is on the head     side  of arms, ears, tail   (added to the springs)
    wave     one arm only: the longest limb at the side
    step     feet, alternately: +1 lifts the first, -1 the second
    eyes     open, half, shut, happy, sad; it holds until the next key. A blink passes through
             half by itself
"""
import json, math, os, shutil, sys

import numpy as np
from PIL import Image

from . import forge, rig as rigs

BLINK = [[0, 'open'], [.88, 'shut'], [.925, 'open']]
MOTIONS = {
    'idle': {'ms': 2800, 'tracks': {
        'stretch': [[0, 0], [.45, .03], [1, 0]],
        'top': [[0, -.012], [.55, .016], [1, -.012]], 'side': [[0, .01], [.52, -.016], [1, .01]], 'eyes': BLINK}},
    'happy': {'ms': 960, 'tracks': {
        'stretch': [[0, 0], [.15, -.11], [.27, .10], [.47, -.01], [.67, .07], [.77, -.12], [.89, .025], [1, 0]],
        'lift': [[0, 0], [.21, 0], [.46, .26, 'out'], [.71, 0, 'in'], [1, 0, 'step']],
        'eyes': [[0, 'happy']]}},
    'hop': {'ms': 840, 'tracks': {
        'stretch': [[0, 0], [.17, -.09], [.30, .08], [.48, -.01], [.66, .06], [.77, -.09], [.90, .02], [1, 0]],
        'lift': [[0, 0], [.23, 0], [.47, .18, 'out'], [.71, 0, 'in'], [1, 0, 'step']]}},
    'sway': {'ms': 1800, 'tracks': {
        'lean': [[0, -.07], [.5, .07], [1, -.07]],
        'stretch': [[0, -.02], [.25, .02], [.5, -.02], [.75, .02], [1, -.02]], 'eyes': [[0, 'happy']]}},
    'walk': {'ms': 720, 'tracks': {
        'step': [[0, 1], [.25, 0], [.5, -1], [.75, 0], [1, 1]],
        'lift': [[0, .035], [.25, 0], [.5, .035], [.75, 0], [1, .035]],
        'lean': [[0, -.04], [.5, .04], [1, -.04]], 'stretch': [[0, .02], [.25, -.03], [.5, .02], [.75, -.03], [1, .02]]}},
    'wave': {'ms': 1400, 'tracks': {
        'wave': [[0, 0], [.18, .15], [.32, .02], [.46, .15], [.60, .02], [.74, .15], [1, 0]],
        'lean': [[0, 0], [.25, -.04], [.7, -.04], [1, 0]], 'eyes': [[0, 'happy']]}},
    'nod': {'ms': 1300, 'tracks': {
        'stretch': [[0, 0], [.18, -.075], [.38, .012], [.55, -.06], [.76, .006], [1, 0]],
        'eyes': [[0, 'open'], [.1, 'shut'], [.3, 'open'], [.47, 'shut'], [.68, 'open']]}},
    'no': {'ms': 1100, 'tracks': {
        'lean': [[0, 0], [.14, -.07], [.32, .07], [.5, -.055], [.68, .04], [.85, -.012], [1, 0]],
        'eyes': [[0, 'shut'], [.86, 'open']]}},
    'sad': {'ms': 3000, 'tracks': {
        'stretch': [[0, -.06], [.32, -.09], [.44, -.045], [.58, -.085], [1, -.06]],
        'top': [[0, .015], [.5, .035], [1, .015]],
        'side': [[0, .04], [.5, .06], [1, .04]], 'eyes': [[0, 'sad']]}},
    'sleep': {'ms': 4000, 'tracks': {
        'stretch': [[0, -.06], [.46, -.005], [1, -.06]],
        'top': [[0, .025], [.5, .05], [1, .025]], 'side': [[0, .035], [.5, .015], [1, .035]], 'eyes': [[0, 'shut']]}},
    'float': {'ms': 2800, 'tracks': {
        'lift': [[0, .04], [.5, .14], [1, .04]], 'eyes': BLINK}},
    'shock': {'ms': 900, 'tracks': {
        'stretch': [[0, 0], [.09, -.12], [.21, .13], [.36, .03], [.5, .06], [.72, .015], [1, 0]],
        'lift': [[0, 0], [.13, 0], [.25, .11, 'out'], [.38, 0, 'in'], [1, 0, 'step']]}},
}
EASE = {'linear': lambda t: t, 'in': lambda t: t * t, 'out': lambda t: 1 - (1 - t) ** 2,
        'inout': lambda t: t * t * (3 - 2 * t), 'step': lambda t: 0.0}
TRACKS = ('stretch', 'lift', 'slide', 'lean', 'top', 'side', 'wave', 'step', 'eyes')
TICK = 40                # ms between samples on the strict grid
HOLD = 60                # ms: no frame is shorter, a GIF viewer would not keep up; slow loops hold longer


def check(motion):
    if not isinstance(motion, dict) or not motion.get('tracks'):
        raise SystemExit('a motion needs "ms" and "tracks"')
    if not 100 <= float(motion.get('ms', 0)) <= 20000:
        raise SystemExit('"ms" is the length of the loop, 100 to 20000')
    for name, keys in motion['tracks'].items():
        if name not in TRACKS:
            raise SystemExit('unknown track "%s": use %s' % (name, ', '.join(TRACKS)))
        if not keys or [k[0] for k in keys] != sorted(k[0] for k in keys) or not 0 <= keys[0][0] <= keys[-1][0] <= 1:
            raise SystemExit('track "%s": key times go up from 0 to 1' % name)
        for k in keys:
            if name == 'eyes' and k[1] not in ('open', 'half', 'shut', 'happy', 'sad'):
                raise SystemExit('eyes are open, half, shut, happy or sad, not "%s"' % k[1])
            if name != 'eyes' and not isinstance(k[1], (int, float)):
                raise SystemExit('track "%s": %r is not a number' % (name, k[1]))
            if len(k) > 2 and k[2] not in EASE:
                raise SystemExit('unknown ease "%s": use %s' % (k[2], ', '.join(EASE)))
    return motion


def at(keys, t):
    """the value of a track at t"""
    if isinstance(keys[0][1], str):
        return [k for k in keys if k[0] <= t + 1e-9][-1][1] if keys[0][0] <= t else keys[-1][1]
    if t <= keys[0][0]:
        return keys[0][1]
    for i, (a, b) in enumerate(zip(keys, keys[1:])):
        if t <= b[0]:
            span = max(1e-9, b[0] - a[0])
            u = (t - a[0]) / span
            if len(b) > 2:
                return a[1] + (b[1] - a[1]) * EASE[b[2]](u)
            m0, m1 = slope(keys, i) * span, slope(keys, i + 1) * span
            return ((2 * u ** 3 - 3 * u ** 2 + 1) * a[1] + (u ** 3 - 2 * u ** 2 + u) * m0
                    + (3 * u ** 2 - 2 * u ** 3) * b[1] + (u ** 3 - u ** 2) * m1)
    return keys[-1][1]


def slope(keys, i):
    """the speed a curve passes key i with: none at a peak, else in between its neighbours' (a
    monotone cubic, so it never swings past a key). The first and last key are one key when
    the track loops."""
    loops = keys[0][0] == 0 and keys[-1][0] == 1 and keys[0][1] == keys[-1][1] and len(keys) > 2
    n = len(keys)
    if i in (0, n - 1):
        if not loops:
            return 0.0
        a, b, c = keys[-2], keys[0], keys[1]
        h0, h1 = 1 - a[0], c[0]
    else:
        a, b, c = keys[i - 1], keys[i], keys[i + 1]
        h0, h1 = b[0] - a[0], c[0] - b[0]
    d0, d1 = (b[1] - a[1]) / max(1e-9, h0), (c[1] - b[1]) / max(1e-9, h1)
    if d0 * d1 <= 0:
        return 0.0
    w0, w1 = 2 * h1 + h0, h1 + 2 * h0
    return (w0 + w1) / (w0 / d0 + w1 / d1)


def blinks(looks, step):
    """half-closed eyes for a moment on each way between open and shut, so a lid travels"""
    out = list(looks)
    n = len(looks)
    span = max(1, round(45 / step))
    for i in range(n):
        if {looks[i - 1], looks[i]} == {'open', 'shut'}:
            for j in range(span):
                out[(i - 1 - j if looks[i] == 'shut' else i + j) % n] = 'half'
    return out


def springs(rig, curves, n, dt, height):
    """bend at the tip of each limb, px, per sample: a damped spring pulled by the body's own
    acceleration, run until the loop meets itself"""
    out = {}
    lean, lift, slide, stretch = (np.array(curves[k]) * height for k in ('lean', 'lift', 'slide', 'stretch'))
    ys = np.nonzero(rig.mask.any(1))[0]
    foot, tall = ys.max(), max(1, ys.max() - ys.min())
    for i, l in enumerate(rig.limbs):
        if l.kind == 'foot':
            continue
        up = (foot - l.pivot[0]) / tall
        # the root's path, across for an upright limb, up and down for one that points sideways
        path = lean * up ** 1.3 + slide if l.upright else -(lift + stretch * up)
        acc = (np.roll(path, -1) - 2 * path + np.roll(path, 1)) / dt ** 2
        freq = 2 * math.pi * 2.6 * (12 / max(6.0, l.length)) ** .35      # long parts swing slower
        x = v = 0.0
        rec = np.zeros(n)
        for lap in range(6):
            for k in range(n):
                for _ in range(4):
                    v += (-acc[k] * .55 - freq * freq * x - 2 * .28 * freq * v) * dt / 4
                    x += v * dt / 4
                rec[k] = x
        cap = .45 * l.length
        out[i] = cap * np.tanh(rec / cap)
    return out


def frames(rig, motion, strength=1.0, smooth=1, fps=30):
    """[(image, ms)] for one loop; smooth: parts of an art pixel a part can move by"""
    motion = check(motion)
    if smooth > 1:
        return fluid(rig, motion, strength, smooth, fps)
    total = float(motion['ms'])
    n = max(4, round(total / TICK))
    ys = np.nonzero(rig.mask.any(1))[0]
    height = ys.max() - ys.min() + 1
    tr = motion['tracks']
    curves = {k: [at(tr[k], i / n) * strength if k in tr else 0.0 for i in range(n)]
              for k in TRACKS if k != 'eyes'}
    eyes = [at(tr['eyes'], i / n) if 'eyes' in tr else 'open' for i in range(n)]
    # on a small sprite a slight movement would round to nothing: its peak is at least a pixel
    for k in ('stretch', 'lift', 'slide', 'lean'):
        peak = max(abs(v) for v in curves[k]) * height
        if 0 < peak < 1:
            curves[k] = [v / peak for v in curves[k]]
    hang = springs(rig, curves, n, total / n / 1000, height)
    feet = [i for i, l in enumerate(rig.limbs) if l.kind == 'foot']
    arms = [i for i, l in enumerate(rig.limbs) if l.kind in ('left', 'right')]
    arm = max(arms, key=lambda i: rig.limbs[i].length) if arms else None
    top = max(0, max(l + max(0, s) for l, s in zip(curves['lift'], curves['stretch']))) * height
    side = (max(abs(v) for v in curves['lean']) + max(abs(v) for v in curves['slide'])) * height
    bend = max([abs(v).max() for v in hang.values()] or [0]) + max(abs(v) for k in ('top', 'side', 'wave') for v in curves[k]) * height
    pad = (int(math.ceil(side + bend)) + 2, int(math.ceil(top + bend)) + 1)
    out = []
    for k in range(n):
        s = round(curves['stretch'][k] * height)
        bends = {}
        for i, v in hang.items():
            l = rig.limbs[i]
            b = v[k]
            if l.kind == 'top':
                b += curves['top'][k] * height
            else:
                # a side limb: positive hangs down, mirrored left and right when it stands up
                b += curves['side'][k] * height * (-1 if l.upright and l.kind == 'left' else 1)
                if i == arm:
                    b -= curves['wave'][k] * height * (1 if not l.upright or l.kind == 'left' else -1)
            bends[i] = float(b)
        up = {}
        if feet:
            st = curves['step'][k]
            for j, i in enumerate(feet):
                up[i] = max(0, round((st if j % 2 == 0 else -st) * max(1, .05 * height)))
        img = rigs.pose(rig, stretch=s, wide=2 * round(-s * .3), lean=curves['lean'][k] * height,
                        lift=round(curves['lift'][k] * height), slide=round(curves['slide'][k] * height),
                        bends=bends, feet=up, eyes=eyes[k], pad=pad)
        out.append([img, total / n])
    return trim_all(hold(out, max(HOLD, total / 24)))


def fluid(rig, motion, strength, k, fps):
    """frames() on a grid k times finer: nothing is rounded until the very end"""
    total = float(motion['ms'])
    n = max(4, round(total * fps / 1000))
    ys = np.nonzero(rig.mask.any(1))[0]
    height = (ys.max() - ys.min() + 1) * k
    tr = motion['tracks']
    c = {t: np.array([at(tr[t], i / n) * strength if t in tr else 0.0 for i in range(n)]) for t in TRACKS if t != 'eyes'}
    eyes = blinks([at(tr['eyes'], i / n) if 'eyes' in tr else 'open' for i in range(n)], total / n)
    big = rigs.fine(rig, k)
    # the springs are the sprite's, whatever grid it is drawn on
    hang = {i: v * k for i, v in springs(rig, c, n, total / n / 1000, height / k).items()}
    feet = [i for i, l in enumerate(rig.limbs) if l.kind == 'foot']
    arms = [i for i, l in enumerate(rig.limbs) if l.kind in ('left', 'right')]
    arm = max(arms, key=lambda i: rig.limbs[i].length) if arms else None
    bent = {}
    for i, v in hang.items():
        l = rig.limbs[i]
        if l.kind == 'top':
            bent[i] = v + c['top'] * height
        else:
            bent[i] = v + c['side'] * height * (-1 if l.upright and l.kind == 'left' else 1)
            if i == arm:
                bent[i] = bent[i] - c['wave'] * height * (1 if not l.upright or l.kind == 'left' else -1)
    reach = max([np.abs(v).max() for v in bent.values()] or [0])
    # what a body gains in height it gives in width
    tall = 1 + c['stretch']
    wide = 1 + (1 / np.sqrt(tall) - 1) * .9
    side = (np.abs(c['lean']).max() + np.abs(c['slide']).max()) * height + (wide.max() - 1) * big.img.shape[1]
    pad = (int(math.ceil((side + reach) / k)) * k + k, int(math.ceil(((c['lift'] + c['stretch'].clip(0)).max() * height + reach) / k)) * k + k)
    out = []
    for f in range(n):
        up = {}
        for j, i in enumerate(feet):
            s = c['step'][f] if j % 2 == 0 else -c['step'][f]
            up[i] = max(0.0, s) * max(k, .05 * height)
        img = rigs.pose_fine(big, tall[f], wide[f], c['lean'][f] * height, c['lift'][f] * height,
                             c['slide'][f] * height, {i: float(v[f]) for i, v in bent.items()}, up, eyes[f], pad, k)
        out.append([img, total / n])
    return trim_all(hold(out, 0), k)


def hold(seq, least=HOLD):
    """equal neighbours become one hold; what is left too short joins the neighbour it differs
    from least"""
    out = []
    for img, ms in seq:
        if out and np.array_equal(out[-1][0], img):
            out[-1][1] += ms
        else:
            out.append([img, ms])
    if len(out) > 1 and np.array_equal(out[0][0], out[-1][0]):
        out[0][1] += out.pop()[1]
    while len(out) > 2:
        i = min(range(len(out)), key=lambda k: out[k][1])
        if out[i][1] >= least - 1:
            break
        a, b = (i - 1) % len(out), (i + 1) % len(out)
        diff = [np.any(out[j][0] != out[i][0], axis=-1).sum() for j in (a, b)]
        j = a if diff[0] <= diff[1] else b
        out[j][1] += out[i][1]
        out.pop(i)
    return out


def trim_all(seq, k=1):
    """one canvas for all frames, no larger than what they use, in whole art pixels"""
    on = np.any([f[..., 3] > 0 for f, _ in seq], axis=0)
    ys, xs = np.nonzero(on)
    y0, y1 = max(0, ys.min() // k * k - k), on.shape[0]
    # the middle stays the middle, so a game or an app can swap one animation for another
    cx = on.shape[1] / 2
    half = (int(math.ceil(max(cx - xs.min(), xs.max() + 1 - cx) / k)) + 1) * k
    x0, x1 = max(0, int(cx - half)), min(on.shape[1], int(cx + half))
    # whole milliseconds that still add up to the loop
    ends = np.round(np.cumsum([ms for _, ms in seq])).astype(int)
    return [(Image.fromarray(f[y0:y1, x0:x1].copy()), int(ms)) for (f, _), ms in zip(seq, np.diff(ends, prepend=0))]


def report(sprite, seq):
    """what a redraw cannot promise, measured: colours that are not the sprite's, and the most
    single stray pixels any frame has over the sprite itself (a torn line leaves them)"""
    own = set(forge.colours_of(sprite))
    foreign = {c for f, _ in seq for c in forge.colours_of(f)} - own
    return {'foreign_colours': len(foreign),
            'stray_pixels': max(0, max(strays(f) for f, _ in seq) - strays(sprite))}


def strays(im):
    a = np.pad(np.array(im.convert('RGBA')).astype(int), ((1, 1), (1, 1), (0, 0)))
    a[a[..., 3] < 128] = 0
    code = a[..., 0] << 16 | a[..., 1] << 8 | a[..., 2] | (a[..., 3] > 0) << 24
    lone = code > 0
    for dy, dx in rigs.N8:
        lone &= np.roll(code, (dy, dx), (0, 1)) != code
    return int(lone.sum())


def move(src, outdir, motion='idle', eyes=None, strength=1.0, zoom=None, smooth=4, fps=30):
    sprite = Image.open(src).convert('RGBA')
    if max(sprite.size) > 256:
        raise SystemExit('%s is %dx%d: make it a sprite first (pixel-forge pixelize)' % ((src,) + sprite.size))
    if not 1 <= smooth <= 8 or not 5 <= fps <= 60:
        raise SystemExit('--smooth is 1 to 8, --fps 5 to 60')
    zoom = zoom or max(1, round(6 / smooth))
    rig = rigs.build(sprite, [] if eyes == 'none' else forge.boxes(eyes) or None)
    if motion == 'all':
        jobs = dict(MOTIONS)
    elif isinstance(motion, dict):
        jobs = {motion.get('name', 'custom'): motion}
    elif motion in MOTIONS:
        jobs = {motion: MOTIONS[motion]}
    elif os.path.isfile(motion):
        jobs = {os.path.splitext(os.path.basename(motion))[0]: json.load(open(motion, encoding='utf-8'))}
    else:
        raise SystemExit('no motion "%s": use %s, all, or a JSON file' % (motion, ', '.join(MOTIONS)))
    info = rig.describe()
    print('%s: %d limbs (%s), %d eyes' % (os.path.basename(str(src)), len(rig.limbs),
                                          ', '.join(l.kind for l in rig.limbs) or 'none', len(rig.eyes)))
    if not rig.eyes and eyes != 'none':
        print('no eyes found, so none will close: pass --eyes "x,y,w,h;x,y,w,h" to say where they are')
    done = {}
    for name, m in jobs.items():
        if any(k in m.get('tracks', {}) for k in ('step',)) and not any(l.kind == 'foot' for l in rig.limbs):
            print('%s: no feet found, so it bobs without stepping' % name)
        seq = frames(rig, m, strength, smooth, fps)
        d = os.path.join(outdir, name)
        fdir = os.path.join(d, 'frames')
        shutil.rmtree(fdir, ignore_errors=True)
        os.makedirs(fdir)
        for i, (f, _) in enumerate(seq):
            f.save(os.path.join(fdir, '%03d.png' % i))
        forge.bundle(fdir, zoom=zoom, out=d, durations=[ms for _, ms in seq],
                     pixel=smooth)
        r = report(sprite, seq)
        info.setdefault('motions', {})[name] = dict(frames=len(seq), ms=sum(ms for _, ms in seq), **r)
        print('%s: %d frames, %d ms, %dx%d, %d foreign colours, %d stray pixels' % (
            name, len(seq), sum(ms for _, ms in seq), seq[0][0].width, seq[0][0].height,
            r['foreign_colours'], r['stray_pixels']))
        done[name] = seq
    json.dump(info, open(os.path.join(outdir, 'rig.json'), 'w'), indent=1)
    return done


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    pos = [a for i, a in enumerate(argv) if not a.startswith('--') and (i == 0 or not argv[i - 1].startswith('--'))]
    if len(pos) < 2:
        raise SystemExit(__doc__ + '\nmotions: ' + ', '.join(MOTIONS))
    move(pos[0], pos[1], forge._opt(argv, '--motion', 'idle'), forge._opt(argv, '--eyes'),
         forge._opt(argv, '--strength', 1.0, float), forge._opt(argv, '--zoom', None, int), forge._opt(argv, '--smooth', 4, int),
         forge._opt(argv, '--fps', 30, float))
