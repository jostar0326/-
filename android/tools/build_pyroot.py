#!/usr/bin/env python3
"""把便携 Python + modstudio 后端 + 依赖打成 assets/pyroot.zip。"""
import os, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../android
MODSTUDIO = os.path.dirname(ROOT)
PYPORT = os.environ.get('TERMUX_PREFIX', '/tmp/termuxprefix')
APPSTAGE = os.environ.get('APPSTAGE', '/tmp/appstage/modstudio')
OUT = os.path.join(ROOT, 'assets', 'pyroot.zip')

def add_tree(z, src, arc, skip_pycache=True):
    for dp, dn, fn in os.walk(src):
        if skip_pycache:
            dn[:] = [d for d in dn if d != '__pycache__']
        for f in sorted(fn):
            if f.endswith(('.pyc', '.pyo')) or f == 'Thumbs.db':
                continue
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, src).replace(os.sep, '/')
            z.write(full, arc + '/' + rel)

def main():
    if not os.path.isfile(os.path.join(PYPORT, 'bin', 'python3.14')):
        raise SystemExit('missing Termux python: ' + PYPORT)
    if not os.path.isfile(os.path.join(APPSTAGE, 'server.py')):
        raise SystemExit('missing staged app: ' + APPSTAGE)
    bad = []
    for dp, dn, fn in os.walk(PYPORT):
        for f in fn:
            if f != f.rstrip():
                bad.append(os.path.join(dp, f))
    if bad:
        raise SystemExit('runtime has filenames with trailing spaces: ' + ', '.join(bad[:5]))
    tmp = OUT + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        add_tree(z, PYPORT, 'usr')
        add_tree(z, APPSTAGE, 'modstudio')
    os.replace(tmp, OUT)
    n = len(zipfile.ZipFile(OUT).namelist())
    print('pyroot.zip: %d files, %.1f MB' % (n, os.path.getsize(OUT) / 1048576))

if __name__ == '__main__':
    main()
