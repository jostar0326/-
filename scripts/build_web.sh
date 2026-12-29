#!/bin/bash
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
python3 - <<'PY'
import os, zipfile
root = os.getcwd()
out = os.path.join(root, 'dist', 'MHRise-Mod-Studio-web.zip')
os.makedirs(os.path.join(root, 'dist'), exist_ok=True)
need = ['server.py', 'start.sh', 'requirements.txt', 'static', 'assets', 'vendor']
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for item in need:
        p = os.path.join(root, item)
        if os.path.isfile(p):
            z.write(p, item)
        elif os.path.isdir(p):
            for dp, dn, fn in os.walk(p):
                dn[:] = [d for d in dn if d not in ('__pycache__',)]
                for f in fn:
                    fp = os.path.join(dp, f)
                    z.write(fp, os.path.relpath(fp, root))
print(out)
PY
