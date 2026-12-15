#!/usr/bin/env python3
"""Собирает Xiaoxiang_Cultivation_RU_resourcepack.zip из папки resourcepack/ (pack.mcmeta — первым)."""
import os, zipfile
here = os.path.dirname(os.path.abspath(__file__))
root = os.path.join(here, '..', 'resourcepack')
out = os.path.join(here, '..', 'Xiaoxiang_Cultivation_RU_resourcepack.zip')
files = []
for dp, _, fn in os.walk(root):
    for f in fn:
        files.append(os.path.relpath(os.path.join(dp, f), root).replace(os.sep, '/'))
files.sort(key=lambda p: (p != 'pack.mcmeta', p))
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for p in files:
        zi = zipfile.ZipInfo(p, date_time=(2026, 1, 1, 0, 0, 0))
        zi.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(zi, open(os.path.join(root, p), 'rb').read())
print(len(files), 'files ->', os.path.abspath(out))
