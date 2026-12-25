#!/usr/bin/env python3
"""Compile the runtime's Cg shaders with NVIDIA's cgc before a VPK is built.

The Vita compiles them at run time with the owner's libshacccg.suprx, so a mistake shows only on the console: VPK 00.04
drew nothing because of a variable called "pass", a reserved word in Cg. cgc is not Sony's compiler: it finds language
errors, not every limit of the Vita. A shader with "#if KILL" in it is compiled once per value the backend uses (0, 1, 2),
and a pixel shader that still branches is refused: libshacccg can take for ever over branches (VPK 00.05).

usage: check_cg_shaders.py SOURCE.cpp...     every  kSomething(Vertex|Fragment)ShaderCg = R"(...)"  in them
cgc: $CGC, or the PATH (Debian / Ubuntu package nvidia-cg-toolkit). Without it the check is skipped with a warning.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

cgc = os.environ.get('CGC') or shutil.which('cgc')
if len(sys.argv) < 2:
    sys.exit(__doc__)
if not cgc:
    print('check_cg_shaders: WARNING: skipped, no cgc (apt-get install nvidia-cg-toolkit, or set CGC)', file=sys.stderr)
    sys.exit(0)
count = failed = 0
for path in sys.argv[1:]:
    for name, kind, text in re.findall(r'(k\w*(Vertex|Fragment)ShaderCg) = R"\((.*?)\)"', open(path).read(), re.S):
        for define in (['KILL=0', 'KILL=1', 'KILL=2'] if 'KILL' in text else [None]):
            count += 1
            with tempfile.TemporaryDirectory() as d:
                source, out = os.path.join(d, 'x.cg'), os.path.join(d, 'x.asm')
                with open(source, 'w') as f:
                    f.write(text)
                run = subprocess.run([cgc, '-profile', 'gp4vp' if kind == 'Vertex' else 'gp4fp', '-entry', 'main', '-o', out] +
                                     (['-D' + define] if define else []) + [source], capture_output=True, text=True)
                asm = open(out).read() if os.path.exists(out) else ''
            # "if (x) discard;" becomes IF / KIL / ENDIF: that one is allowed.
            asm = re.sub(r'IF\s[^;]*;\s*(MOV[^;]*;\s*)?KIL[^;]*;\s*ENDIF;', 'KIL;', asm)
            branches = re.findall(r'^\s*(?:IF|REP|BRK|CAL)\b.*$', asm, re.M) if kind == 'Fragment' else []
            if run.returncode or branches or not asm:
                failed += 1
                print(f'{path}: {name} {define or ""}:\n{run.stdout}{run.stderr}' + ''.join(f'  branch: {x}\n' for x in branches), file=sys.stderr)
if not count:
    sys.exit('check_cg_shaders: no shader found')
print(f'check_cg_shaders: {count} shader(s), {failed} error(s)')
sys.exit(1 if failed else 0)
