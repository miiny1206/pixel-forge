"""Smoke test on synthetic data only (no game files needed).

    python3 tests/smoke_test.py            (from the repository root)

Builds a tiny .spr and .ani in code, then checks:
  - sheetio reads and writes them back byte for byte, and the TEA-sealed name survives a rename
  - grow.py pads a frame and moves its .ani steps so it lands on the same screen pixels
  - if a pxf binary is found: `pxf info`, and import -> export reproduces the .spr exactly
  - the create / animate / edit helpers: palettes, keying, fitting, stabilize, lock, bundle
"""
import json, os, shutil, struct, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'python'))

from pxf_pipeline import sheetio as M, grow as G  # noqa: E402

PER = 4


def sealed(name):
    return M.tea_encrypt((name.encode() + b'\0').ljust(64, b'\0'))


def make_spr(name):
    frs = []
    for i, (w, h) in enumerate([(6, 5), (4, 7), (-1, -1), (5, 5)]):
        if w < 0:
            frs.append((w, h, (M.KEY,)))     # what the shipped placeholders hold
            continue
        px = [M.KEY] * (w * h)
        for y in range(1, h - 1):
            for x in range(1, w - 1):
                px[y * w + x] = M.to565(40 * i + 20, 200 - 30 * y, 10 * x)
        frs.append((w, h, tuple(px)))
    return M.build(sealed(name), frs)


def make_ani(name):
    A = 2
    frame = [0, 1, -1, -1, 3, 1, 3, -1]
    last = [1, 2]
    xyz = []
    for k in range(A * PER):
        xyz += [3 + k % 2, 0, 4 + k % 3]
    xs, zs = xyz[0::3], xyz[2::3]
    sizes = {0: 6, 1: 4, 3: 5}
    for k, f in enumerate(frame):             # y = w - x
        if f >= 0:
            xyz[3 * k + 1] = sizes[f] - xs[k]
    flag = [3] * (A * PER)
    iv = [M.ANI_MAGIC, A] + frame + last + xyz + flag
    return sealed(name) + struct.pack('<%di' % len(iv), *iv)


def screen(spr, ani, a, s):
    """the pixels a step draws, as {(sx, sy): colour} around an anchor at (100, 100)"""
    fr = M.frames(spr)
    an = M.Ani(ani, PER)
    k = a * PER + s
    w, h, px = fr[an.frame[k]]
    x0, y0 = 100 - an.x[k], 100 - an.z[k]
    return {(x0 + i % w, y0 + i // w): v for i, v in enumerate(px) if v != M.KEY}


def main():
    spr, ani = make_spr('Test.spr'), make_ani('Test.ani')
    assert M.build(spr, M.frames(spr)) == spr, 'spr round trip'
    assert M.Ani(ani, PER).blob() == ani, 'ani round trip'
    assert M.header_name(M.renamed(spr, 'Other.spr')) == 'Other.spr', 'rename'
    im = M.to_image(M.frames(spr)[0])
    assert M.from_image(im) == M.frames(spr)[0], 'png round trip'

    grow = {1: (2, 3, 1, 0)}
    spr2, ani2 = G.spr(spr, grow), G.ani(ani, grow, PER)
    w, h, _ = M.frames(spr2)[1]
    assert (w, h) == (4 + 3, 7 + 3), (w, h)
    for a, s in ((0, 1), (1, 1)):
        assert screen(spr, ani, a, s) == screen(spr2, ani2, a, s), 'grown frame moved on screen'
    an2 = M.Ani(ani2, PER)
    for k, f in enumerate(an2.frame):
        if f >= 0:
            assert an2.y[k] == M.frames(spr2)[f][0] - an2.x[k], 'y = w - x broken'
    print('sheetio + grow: ok')

    from pxf_pipeline import pxfbin
    try:
        pxfbin.binary()
    except SystemExit:
        print('pxf binary not found: CLI checks skipped (cargo build --release)')
        return
    d = tempfile.mkdtemp(prefix='pxf_smoke_', dir=os.environ.get('PXF_TMP') or None)
    try:
        p = os.path.join(d, 'Test.spr')
        open(p, 'wb').write(spr)
        pxfbin.run('info', pxfbin.path(p))
        print('pxf info: ok')
        pxfbin.run('import', pxfbin.path(p), pxfbin.path(os.path.join(d, 'out')), '--colorkey', 'cyan')
        q = os.path.join(d, 'Test2.spr')
        pxfbin.run('export', pxfbin.path(os.path.join(d, 'out')), pxfbin.path(q), '--keep-header')
        assert open(q, 'rb').read() == spr, 'pxf import -> export is not byte-identical'
        print('pxf import -> export: byte-identical')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def png_frames():
    """PNG-folder project: prepare -> (a fake finished frame) -> export, no model, no pxf"""
    import json, subprocess
    from PIL import Image
    d = tempfile.mkdtemp(prefix='pxf_frames_', dir=os.environ.get('PXF_TMP') or None)
    try:
        for anim, sizes in (('idle', [(8, 10), (8, 11)]), ('run', [(12, 9), (10, 9), (11, 9)])):
            os.makedirs(os.path.join(d, 'frames', anim))
            for i, (w, h) in enumerate(sizes):
                im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
                im.paste((200, 40, 40, 255), (1, 1, w - 1, h))
                im.save(os.path.join(d, 'frames', anim, '%02d.png' % i))
        json.dump({'frames': 'frames'}, open(os.path.join(d, 'project.json'), 'w'))
        env = dict(os.environ, PXF_PROJECT=os.path.join(d, 'project.json'),
                   PYTHONPATH=os.path.join(ROOT, 'python'))
        run = lambda *a: subprocess.run([sys.executable, '-m', 'pxf_pipeline'] + list(a),
                                        check=True, env=env, stdout=subprocess.DEVNULL)
        run('prepare')
        anim = json.load(open(os.path.join(d, 'work', 'anim.json')))
        assert [len(a['steps']) for a in anim['anims']] == [2, 3], anim
        s0 = anim['anims'][1]['steps'][0]
        assert (s0['x'], s0['y'], s0['z']) == (6, 6, 9), s0       # bottom-centre anchor
        assert len(json.load(open(os.path.join(d, 'work', 'crops.json')))) == 5
        os.makedirs(os.path.join(d, 'work', 'bake_all'))
        Image.new('RGBA', (12, 9), (10, 200, 10, 255)).save(os.path.join(d, 'work', 'bake_all', 'frame_002.png'))
        run('export')
        out = os.path.join(d, 'work', 'out')
        assert Image.open(os.path.join(out, 'run', '00.png')).getpixel((0, 0)) == (10, 200, 10, 255)
        assert Image.open(os.path.join(out, 'idle', '01.png')).size == (8, 11)
        print('png frames: prepare -> export ok')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def forge():
    """the single-sprite helpers behind create / animate / edit, without a model"""
    from PIL import Image
    from pxf_pipeline import forge as F
    assert len(F.palette('pico8')) == 16 and F.palette('#ff0000, 00ff00') == [(255, 0, 0), (0, 255, 0)]
    d = tempfile.mkdtemp(prefix='pxf_forge_', dir=os.environ.get('PXF_TMP') or None)
    try:
        gpl = os.path.join(d, 'p.gpl')
        open(gpl, 'w').write('GIMP Palette\nName: t\n#\n 10  20  30\tdark\n255 255 255\twhite\n')
        assert F.palette(gpl) == [(10, 20, 30), (255, 255, 255)], F.palette(gpl)

        # a red sprite on the background the model was asked for, with a hole in the middle
        assert F.pick_background([(255, 0, 255)])[0] != 'ff00ff', 'background must avoid the palette'
        im = Image.new('RGB', (20, 20), (250, 6, 248))
        im.paste((200, 30, 30), (4, 4, 16, 16))
        im.paste((255, 0, 255), (9, 9, 11, 11))
        art = F.key_out(im, 'ff00ff')
        assert art.getpixel((0, 0))[3] == 0 and art.getpixel((10, 10))[3] == 0, 'background left'
        assert art.getpixel((5, 5)) == (200, 30, 30, 255)

        fitted = F.fit(art, 8, 8)
        assert fitted.size == (8, 8) and F.colours_of(fitted) == [(200, 30, 30)], 'shrink added colours'
        small = F.fit(art, 32, 32)
        assert F.trim(small).size == (12, 12), 'fit must not enlarge'

        many = Image.new('RGBA', (8, 1))
        many.putdata([(i * 30, 255 - i * 30, 7, 255) for i in range(8)])
        assert len(F.colours_of(F.reduce_colours(many, 3))) <= 3

        base = Image.new('RGBA', (16, 16), (0, 0, 0, 0))
        base.paste((40, 40, 40, 255), (2, 2, 14, 14))
        frame = base.copy()
        frame.putpixel((3, 3), (240, 240, 240, 255))           # a speck of redraw noise
        frame.paste((240, 200, 0, 255), (6, 6, 10, 10))         # real motion: a 4x4 patch
        st = F.stabilize(frame, base, min_region=8)
        assert st.getpixel((3, 3)) == base.getpixel((3, 3)), 'speck not reverted'
        assert st.getpixel((7, 7)) == (240, 200, 0, 255), 'real motion reverted'
        assert F.lock(st, base, F.boxes('6,6,2,2')).getpixel((7, 7)) == base.getpixel((7, 7))
        assert F.lock(st, base, F.boxes('6,6,2,2')).getpixel((9, 9)) == (240, 200, 0, 255)
        assert F.pad(base, '1,2,3,4').size == (20, 22)

        fd = os.path.join(d, 'frames')
        os.makedirs(fd)
        base.save(os.path.join(fd, '00.png'))
        st.crop((0, 2, 16, 16)).save(os.path.join(fd, '01.png'))   # a shorter frame
        F.bundle(fd, fps=4, zoom=2)
        meta = json.load(open(os.path.join(fd, 'sheet.json')))
        assert (meta['frame_width'], meta['frame_height'], meta['frames']) == (16, 16, 2), meta
        assert Image.open(os.path.join(fd, 'sheet.png')).size == (32, 16)
        g = Image.open(os.path.join(fd, 'anim@2x.gif'))
        assert g.n_frames == 2 and g.size == (32, 32)
        assert Image.open(os.path.join(fd, 'anim.webp')).n_frames == 2
        # a 2x2 set: one sprite pokes over its cell line and must stay whole in its own cell
        set_ = Image.new('RGBA', (40, 40), (0, 0, 0, 0))
        set_.paste((200, 30, 30, 255), (4, 4, 12, 12))
        set_.paste((30, 200, 30, 255), (18, 4, 30, 14))       # crosses x = 20, centre at 24
        set_.paste((30, 30, 200, 255), (6, 26, 14, 34))
        cells = F.split_cells(set_, 2, 2)
        assert [F.colours_of(c) for c in cells] == [[(200, 30, 30)], [(30, 200, 30)], [(30, 30, 200)], []]
        assert F.trim(cells[1]).size == (12, 10), 'sprite over the cell line was cut'

        flat = os.path.join(d, 'flat.png')
        clear = Image.new('RGBA', (4, 4), (0, 0, 0, 0))
        clear.putpixel((1, 1), (10, 20, 30, 255))
        clear.save(flat)
        F.flatten(flat, 'ff00ff')
        im = Image.open(flat)
        assert im.mode == 'RGB' and im.getpixel((0, 0)) == (255, 0, 255) and im.getpixel((1, 1)) == (10, 20, 30)
        print('forge helpers: ok')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def graft():
    """graft / --stamp on a synthetic held pose: the donor's finished figure lands on the
    target at the stock shift, and where the redraw removed cloth over an effect, the effect
    grows back in"""
    import json, subprocess
    from PIL import Image
    d = tempfile.mkdtemp(prefix='pxf_graft_', dir=os.environ.get('PXF_TMP') or None)
    try:
        os.makedirs(os.path.join(d, 'frames', 'hold'))
        AURA, RED = (90, 40, 200, 255), (200, 40, 40, 255)
        for i, x0 in enumerate((5, 7)):                   # same figure, 2 px further right
            im = Image.new('RGBA', (20, 20), AURA)
            im.paste(RED, (x0, 5, x0 + 6, 15))
            im.save(os.path.join(d, 'frames', 'hold', '%02d.png' % i))
        json.dump({'frames': 'frames'}, open(os.path.join(d, 'project.json'), 'w'))
        env = dict(os.environ, PXF_PROJECT=os.path.join(d, 'project.json'),
                   PYTHONPATH=os.path.join(ROOT, 'python'))
        run = lambda *a: subprocess.run([sys.executable, '-m', 'pxf_pipeline'] + list(a),
                                        check=True, env=env, stdout=subprocess.DEVNULL)
        run('prepare')
        w = os.path.join(d, 'work')
        json.dump({'0': [5, 5, 6, 10], '1': [7, 5, 6, 10]}, open(os.path.join(w, 'crops.json'), 'w'))
        os.makedirs(os.path.join(w, 'bake_all'))
        fin = Image.new('RGBA', (20, 20), AURA)           # donor redrawn: green top, bottom gone
        fin.paste((20, 200, 20, 255), (7, 5, 13, 10))
        fin.paste((0, 0, 0, 0), (7, 10, 13, 15))
        fin.save(os.path.join(w, 'bake_all', 'frame_001.png'))
        for mode in ([], ['--stamp']):
            run('graft', '0:1', *mode)
            out = Image.open(os.path.join(w, 'runs', 'graft', 'bake', 'frame_000.png')).convert('RGBA')
            assert out.getpixel((5, 5)) == (20, 200, 20, 255), (mode, out.getpixel((5, 5)))
            assert out.getpixel((10, 9)) == (20, 200, 20, 255), mode
            assert out.getpixel((7, 12)) == AURA, (mode, out.getpixel((7, 12)))   # hole refilled
            assert out.getpixel((15, 8)) == AURA, mode
        print('graft + stamp: ok')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def local():
    """pixelize, moods and move with no model: a drawn face, reduced, rigged and animated"""
    import contextlib, io
    import numpy as np
    from PIL import Image, ImageDraw
    from pxf_pipeline import forge as F, motion, reduce as red, rig as rigs

    def face(look):
        im = Image.new('RGBA', (480, 480), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        ink, skin = (21, 23, 26, 255), (246, 208, 77, 255)
        d.polygon([(200, 130), (190, 20), (290, 20), (280, 130)], fill=skin, outline=ink, width=16)   # a tuft
        d.ellipse((60, 100, 420, 440), fill=skin, outline=ink, width=18)
        for x in (150, 250):
            if look == 'open':
                d.ellipse((x, 210, x + 80, 290), fill=(255, 255, 255, 255), outline=ink, width=14)
                d.ellipse((x + 30, 240, x + 52, 262), fill=ink)
            else:
                d.line((x, 250, x + 80, 250), fill=ink, width=16)
        for x in (150, 270):
            d.rectangle((x, 420, x + 50, 470), fill=ink)
        return im
    d = tempfile.mkdtemp(prefix='pxf_local_', dir=os.environ.get('PXF_TMP') or None)
    try:
        for look in ('open', 'shut'):
            face(look).save(os.path.join(d, look + '.png'))
        with contextlib.redirect_stdout(io.StringIO()):
            a, b = F.moods([os.path.join(d, 'open.png'), os.path.join(d, 'shut.png')], os.path.join(d, 'out'), (48, 48))
            one = F.pixelize(os.path.join(d, 'open.png'), os.path.join(d, 'one.png'), (48, 48))
        assert a.size == (48, 48) and set(F.colours_of(a)) == {(21, 23, 26), (246, 208, 77), (255, 255, 255)}, F.colours_of(a)
        differ = np.argwhere(np.any(np.array(a) != np.array(b), -1))
        assert len(differ) and differ[:, 0].min() > 15 and differ[:, 0].max() < 34, 'moods differ outside the face'
        assert F.colours_of(one) == F.colours_of(a)
        k, f = red.grid_fit(one.resize((1024, 1024), Image.BICUBIC))
        assert abs(k - 1024 / 48) < .3 and f > .45, ('the grid of a soft upscale', k, f)
        assert red.grid_fit(face('open'))[1] < .35, 'a smooth drawing has no grid'

        rig = rigs.build(a)
        assert len(rig.eyes) == 2, rig.describe()
        assert [l.kind for l in rig.limbs].count('top') == 1, rig.describe()
        assert np.array_equal(rigs.pose(rig), rig.img), 'the rest pose is the sprite'
        for name, m in motion.MOTIONS.items():
            seq = motion.frames(rig, m)
            assert len({f.size for f, _ in seq}) == 1 and len(seq) > 1, name
            assert abs(sum(ms for _, ms in seq) - m['ms']) <= len(seq), name
            r = motion.report(a, seq)
            assert r == {'foreign_colours': 0, 'stray_pixels': 0}, (name, r)
        for name in ('idle', 'happy', 'sad'):                      # the same on a finer grid
            m = motion.MOTIONS[name]
            seq = motion.frames(rig, m, smooth=4)
            assert sum(ms for _, ms in seq) == m['ms'], name
            assert all(f.width % 4 == 0 and f.height % 4 == 0 for f, _ in seq), name
            assert motion.report(a.resize((192, 192), 0), seq) == {'foreign_colours': 0, 'stray_pixels': 0}, name
        # the head travels: no step between two frames of a breath is as large as an art pixel
        tops = [np.nonzero(np.array(f)[..., 3].any(1))[0].min() for f, _ in motion.frames(rig, motion.MOTIONS['idle'], smooth=4)]
        assert max(abs(int(x) - int(y)) for x, y in zip(tops, tops[1:])) < 4, tops
        curve = [[0, 0], [.3, 1], [.6, 3], [1, 0]]
        run = [motion.at(curve, i / 200) for i in range(201)]
        assert max(run) <= 3 and min(run) >= 0 and abs(motion.at(curve, .3) - 1) < 1e-6, 'curves stay between their keys'
        assert motion.slope(curve, 1) > 0, 'no stop at a key on the way'
        assert motion.blinks(['open'] * 5 + ['shut'] * 3 + ['open'] * 4, 33)[4] == 'half'
        # a hat's brim right over the eyes: closing them must show skin, never a black blot
        brim = np.array(a)
        eyes = [e['box'] for e in rig.eyes]
        top = min(y for _, y, _, _ in eyes)
        brim[top - 3:top] = np.where(brim[top - 3:top, :, 3:] > 0, (21, 23, 26, 255), brim[top - 3:top])
        capped = rigs.build(Image.fromarray(brim.astype(np.uint8)), eyes)
        assert all(tuple(e['fill'][:3]) == (246, 208, 77) for e in capped.eyes), [e['fill'] for e in capped.eyes]
        assert rigs.build(a, []).eyes == []
        for bad in ({}, {'ms': 500, 'tracks': {'fly': [[0, 1]]}}, {'ms': 500, 'tracks': {'lift': [[.5, 1], [0, 1]]}},
                    {'ms': 500, 'tracks': {'eyes': [[0, 'winking']]}}):
            try:
                motion.check(bad)
            except SystemExit:
                continue
            raise AssertionError('accepted %r' % bad)
        with contextlib.redirect_stdout(io.StringIO()):
            motion.move(os.path.join(d, 'out', 'open.png'), os.path.join(d, 'mv'),
                        {'name': 'bow', 'ms': 600, 'tracks': {'stretch': [[0, 0], [.5, -.12, 'out'], [1, 0]]}})
        meta = json.load(open(os.path.join(d, 'mv', 'bow', 'sheet.json')))
        assert len(meta['durations']) == meta['frames'] and 'fps' not in meta and meta['pixel'] == 4
        with contextlib.redirect_stdout(io.StringIO()):
            motion.move(os.path.join(d, 'out', 'open.png'), os.path.join(d, 'mv'), 'sleep')
        meta = json.load(open(os.path.join(d, 'mv', 'sleep', 'sheet.json')))
        sheet = Image.open(os.path.join(d, 'mv', 'sleep', 'sheet.png'))
        rows = -(-meta['frames'] // meta['columns'])
        assert sheet.width <= F.SHEET_MAX and sheet.size == (meta['columns'] * meta['frame_width'], rows * meta['frame_height'])
        print('pixelize + moods + move, no model: ok')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def puppet():
    """a character in parts: pieces on one grid, a head that turns, a file an app can play"""
    import contextlib, io
    import numpy as np
    from PIL import Image
    from pxf_pipeline import puppet as pup
    svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120" data-cell="4" data-ground="116" data-neck="60,80">
<g stroke="#15171A" stroke-width="6" fill="none">
<g data-part="tail" data-pivot="84,100" data-angles="-20,0,20" data-loose="1"><path d="M84 100L108 92"/></g>
<g data-part="body"><rect x="36" y="74" width="48" height="38" fill="#58B083"/></g>
<g data-part="horn" data-on="head" data-depth="-.5"><path d="M50 34V14H70V34Z" fill="#F3C95B"/></g>
<g data-part="head" data-on="head"><rect x="28" y="30" width="64" height="50" fill="#58B083"/></g>
<g data-part="eyes" data-on="head" data-depth="1"><g data-look="open"><path d="M46 50V60M74 50V60"/></g><g data-look="shut" display="none"><path d="M42 56H52M68 56H78"/></g></g>
<g data-part="hat" data-on="head" data-hop="1"><g data-look="none"></g><g data-look="cap" data-hides="horn" display="none"><path d="M34 32V20H86V32Z" fill="#E4573D"/></g></g>
</g></svg>'''
    d = tempfile.mkdtemp(prefix='pxf_puppet_', dir=os.environ.get('PXF_TMP') or None)
    try:
        path = os.path.join(d, 'doll.svg')
        open(path, 'w').write(svg)
        look = {'name': 'look', 'ms': 600, 'loop': True, 'tracks': {
            'turn': [[0, -1], [.5, 1], [1, -1]], 'look.eyes': [[0, 'open'], [.9, 'shut']], 'swing.tail': [[0, 20], [.5, -20], [1, 20]]}}
        with contextlib.redirect_stdout(io.StringIO()):
            p, acts = pup.puppet(path, os.path.join(d, 'out'), look, {'hat': 'cap'}, smooth=2)
        assert len(p.pal) == 4 and (p.w, p.h) == (30, 30), p.pal
        act = acts['look']
        x = act['parts']['eyes'][0]
        assert x[0] < -1 and x.max() > 1 and act['parts']['horn'][0][0] > 0, 'the face goes one way, what is behind the other'
        assert {act['parts']['tail'][3][0], act['parts']['tail'][3][9]} == {0, 2} and act['parts']['eyes'][2][-1] == 'shut'
        full = p.frame(act, 0, {'hat': 'cap'}, 2)
        assert {tuple(c) for c in full[full[..., 3] > 0][:, :3].tolist()} == {(21, 23, 26), (88, 176, 131), (228, 87, 61)}, 'the horn is under the cap'
        meta = json.load(open(os.path.join(d, 'out', 'puppet.json')))
        atlas = Image.open(os.path.join(d, 'out', 'atlas.png')).convert('RGBA')
        head = next(q for q in meta['parts'] if q['name'] == 'head')['pieces'][0][0]
        assert np.array_equal(np.array(atlas.crop((head[0], head[1], head[0] + head[2], head[1] + head[3]))), p.pieces['head', '', 0][0])
        assert meta['motions']['look']['samples'] == 18 and len(meta['motions']['look']['head'][0]) == 18
        with contextlib.redirect_stdout(io.StringIO()):
            pup.puppet(path, os.path.join(d, 'all'), 'happy,sad', smooth=1)        # looks it has not got are skipped
        for bad in (svg.replace('data-cell="4"', ''), svg.replace('data-cell="4"', 'data-cell="7"'), svg.replace('data-pivot="84,100"', '')):
            open(path, 'w').write(bad)
            try:
                pup.Puppet(path)
            except SystemExit:
                continue
            raise AssertionError('accepted a broken puppet')
        print('puppet: ok')
    finally:
        shutil.rmtree(d, ignore_errors=True)


if __name__ == '__main__':
    main()
    png_frames()
    forge()
    graft()
    local()
    puppet()
    print('smoke test passed')
