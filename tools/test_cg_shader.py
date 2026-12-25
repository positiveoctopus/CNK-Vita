#!/usr/bin/env python3
"""The Vita's Cg pixel programs against the desktop GLSL one, pixel by pixel, on the PC.

The desktop shader (kFragmentShader with VITA_PROFILE 1) is the one checked against the CPU rasterizer. The Cg ones are
turned into GLSL by NVIDIA's cgc and both draw the same random states: texture functions, fog, alpha tests, DATE, blend
modes. Says nothing about libshacccg or the Vita's GPU.

usage: CGC=/path/to/cgc test_cg_shader.py gs_gpu_backend.cpp [states]      needs: moderngl, numpy, an EGL driver (llvmpipe)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import moderngl
import numpy as np

W = H = 32
source = open(sys.argv[1]).read()
states = int(sys.argv[2]) if len(sys.argv) > 2 else 600
cgc = os.environ.get('CGC') or shutil.which('cgc') or sys.exit('no cgc')


def text(name):
    return re.search(name + r' = R"\((.*?)\)"', source, re.S).group(1)


def glsl(cg, profile, *define):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'x.cg')
        open(path, 'w').write(cg)
        subprocess.run([cgc, '-profile', profile, '-entry', 'main', '-o', path + '.out', *define, path], capture_output=True, text=True, check=True)
        return open(path + '.out').read()


ctx = moderngl.create_standalone_context(backend='egl')
head = '#version 330 core\n#define VITA_PROFILE 1\n'
ref = ctx.program(vertex_shader=head + text('kVertexShader'), fragment_shader=head + text('kFragmentShader'))
vertex = '''#version 330 core
layout(location = 0) in vec3 aPos; layout(location = 1) in vec4 aColor; layout(location = 2) in vec4 aTex;
uniform vec2 uTargetSize; out vec4 v0, v1;
void main() { v0 = aColor; v1 = aTex;
  gl_Position = vec4(aPos.x / uTargetSize.x * 2.0 - 1.0, aPos.y / uTargetSize.y * 2.0 - 1.0, 0.0, 1.0); }'''
cgs = []
for kill in range(3):
    body = re.sub(r'^#version.*$', '', glsl(text('kFragmentShaderCg'), 'glslf', f'-DKILL={kill}'), flags=re.M)
    for a, b in ((r'gl_TexCoord\[(\d)\]', r'v\1'), ('gl_FragColor', 'oColor'), ('texture2D', 'texture')):
        body = re.sub(a, b, body)
    cgs.append(ctx.program(vertex_shader=vertex, fragment_shader='#version 330 core\nin vec4 v0, v1; out vec4 oColor;\n' + body))

rng = np.random.default_rng(1)
WEIGHTS = [(0, 0, 0), (1, 1, 1), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1), (1, 0, 1)]
tex = ctx.texture((16, 16), 4, rng.integers(0, 256, 16 * 16 * 4, dtype=np.uint8).tobytes())
tex.filter = (moderngl.NEAREST, moderngl.NEAREST)
date = ctx.texture((W, H), 4, rng.integers(0, 256, W * H * 4, dtype=np.uint8).tobytes())
date.filter = (moderngl.NEAREST, moderngl.NEAREST)
fbo = ctx.framebuffer([ctx.texture((W, H), 4)])
vbo = ctx.buffer(reserve=6 * 11 * 4)


def put(program, name, value, integer):
    for n in (name, '_' + name):
        if n in program:
            u = program[n]
            u.value = value if isinstance(value, tuple) else (int(value) if integer else float(value))


def draw(program, state, integer):
    for name, value in state.items():
        put(program, name, value, integer and name not in ('uFix', 'uZMax'))
    for name, unit in (('uTex', 0), ('uDateTex', 1)):
        put(program, name, unit, True)
    tex.use(0)
    date.use(1)
    fbo.use()
    fbo.clear(0.2, 0.4, 0.6, 0.8)
    names = ('aPos', 'aColor', 'aTex')
    ctx.vertex_array(program, [(vbo, '3f 4f 4f', *names)], skip_errors=True).render(moderngl.TRIANGLES)
    return np.frombuffer(fbo.read(components=4), np.uint8).reshape(H, W, 4).astype(int)


worst = bad = pixels = dropped = 0
used = [0, 0, 0]
for i in range(states):
    r = lambda n: int(rng.integers(0, n))
    fst, atst, dated = r(2), r(8) if r(2) else 1, r(4) == 0
    state = dict(uTargetSize=(W, H), uTme=r(4) and 1, uFst=fst, uTfx=r(4), uTcc=r(2), uFge=r(2), uAtst=atst, uAref=r(256), uFba=r(8) == 0,
                 uFactorFix=r(2), uFix=r(256), uBlendShader=r(3) == 0, uBA=r(2) * 2, uBB=r(2) * 2, uBD=r(2) * 2, uTexSize=(16.0, 16.0),
                 uFogColor=tuple(float(r(256)) for _ in range(3)), uZMax=65535.0, uDate=dated, uDatm=r(2), uAlphaOut=r(2),
                 uDateSize=(W, H))
    # As flushBatch sets them on the Vita.
    tme, tfx = bool(state['uTme']), state['uTfx']
    direct, plain = fst or not tme, not tme or not state['uTcc']
    vita = dict(state, uFst=int(direct), uUvScale=(1 / 16, 1 / 16) if direct else (1.0, 1.0),
                uRgbW=(float(tme and tfx != 1), float(tme and tfx == 1), float(not tme)), uAddA=tfx >= 2,
                uAlphaW=(float(not plain and tfx == 0), float(not plain and tfx == 2), float(not plain and tfx in (1, 3)), float(plain)),
                uAB=(state['uBA'] == 0) - (state['uBB'] == 0) if state['uBlendShader'] else 0,
                uD=not state['uBlendShader'] or state['uBD'] == 0, uAtstW=tuple(map(float, WEIGHTS[atst])))
    corners = []
    for x, y in ((0, 0), (W, 0), (0, H), (W, H)):
        q = 1.0 if fst else float(rng.uniform(0.5, 2.0))
        # Texel centres off the texel edges, where two correct programs may round apart.
        st = ((x / 2 + 0.23) , (y / 2 + 0.23)) if fst else ((x / W + 0.013), (y / H + 0.013))
        flat = state['uFge'] and r(2)
        corners.append([x, y, 0, *rng.integers(0, 256, 4), *st, q if fst else 1.0, 255 if flat else r(256)])
    data = [corners[k] for k in (0, 1, 2, 1, 3, 2)]
    vbo.write(np.array(data, 'f4').tobytes())
    kill = 2 if dated else (1 if atst != 1 else 0)
    used[kill] += 1
    a, b = draw(ref, state, True), draw(cgs[kill], vita, False)
    delta = np.abs(a - b).max(axis=2)
    pixels += delta.size
    dropped += int((a == [51, 102, 153, 204]).all(axis=2).sum())
    worst = max(worst, int(delta.max()))
    n = int((delta > 1).sum())
    bad += n
    if n > 8 and bad < 200:
        print('state', i, 'kill', kill, n, 'pixels differ', state)
print(f'test_cg_shader: {states} states {used}, {pixels} pixels ({dropped} dropped), {bad} differ by more than 1 (worst {worst})')
sys.exit(1 if bad > pixels // 2000 else 0)
