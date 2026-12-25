#!/usr/bin/env python3
"""Compile the runtime's Cg shaders with NVIDIA's cgc before a VPK is built.

The Vita compiles them at run time with the owner's libshacccg.suprx, so a mistake shows only on the console: VPK 00.04
drew nothing because of a variable called "pass", a reserved word in Cg. cgc is not Sony's compiler: it finds language
errors, not every limit of the Vita.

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
        count += 1
        with tempfile.NamedTemporaryFile('w', suffix='.cg') as f:
            f.write(text)
            f.flush()
            run = subprocess.run([cgc, '-profile', 'gp4vp' if kind == 'Vertex' else 'gp4fp', '-entry', 'main', '-o', os.devnull, f.name],
                                 capture_output=True, text=True)
        if run.returncode:
            failed += 1
            print(f'{path}: {name}:\n{run.stdout}{run.stderr}', file=sys.stderr)
if not count:
    sys.exit('check_cg_shaders: no shader found')
print(f'check_cg_shaders: {count} shader(s), {failed} error(s)')
sys.exit(1 if failed else 0)
