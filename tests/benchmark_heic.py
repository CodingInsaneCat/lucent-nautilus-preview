#!/usr/bin/python3
"""Measure the actual asynchronous GIO reader, first visible pixels and final image.
No photos are modified or uploaded. Pass local file(s) or generate synthetic fixtures.
Usage: /usr/bin/python3 -B tests/benchmark_heic.py [arquivo.heic ...]
"""
import ctypes
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

from gi.repository import GLib
from heic_fixture import make_heic

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lente_core'))
import engine

def read(file):
    t=time.monotonic()
    first=[]
    result=[]
    loop=GLib.MainLoop()
    def partial(value):
        if value[1] and not first:
            first.append(((time.monotonic()-t)*1000,value[0]['wh']))
    def done(value):
        if not isinstance(value,Exception):partial(value)
        result.append(((time.monotonic()-t)*1000,value))
        loop.quit()
    request=engine.Request(done,partial)
    request.start(str(file.resolve()))
    # Guard against a broken callback, independently of the request deadline.
    timer=GLib.timeout_add(18000,lambda:(request.cancel(),loop.quit(),False)[2])
    if not result:loop.run()
    if GLib.MainContext.default().find_source_by_id(timer):GLib.source_remove(timer)
    if not result:raise RuntimeError('Sem resposta do leitor (18 s)')
    elapsed,value=result[0]
    if isinstance(value,Exception):raise value
    meta,raw=value
    if not raw:raise RuntimeError(meta.get('note','Sem imagem'))
    return first[0],elapsed,meta

def measure(file,label,runs):
    first_times=[]
    final_times=[]
    for _ in range(runs):
        engine.invalidate(str(file.resolve()))
        first,elapsed,meta=read(file)
        first_times.append(first[0])
        final_times.append(elapsed)
    _,cached,_=read(file)
    print(f'{label}: primeira imagem {statistics.median(first_times):.1f} ms ({first[1][0]} × {first[1][1]}); '
          f'final {statistics.median(final_times):.1f} ms ({meta["wh"][0]} × {meta["wh"][1]}); '
          f'releitura em cache {cached:.1f} ms; leitor: {meta.get("heif_source","cache/GNOME")}; n={runs}')
    if meta.get('note'):print('  '+meta['note'])
    if meta.get('diagnostic'):print('  '+meta['diagnostic'])

if __name__=='__main__':
    print('heif-thumbnailer: '+('disponível' if os.access('/usr/bin/heif-thumbnailer',os.X_OK) else 'ausente'))
    try:
        lib=ctypes.CDLL('libheif.so.1')
        lib.heif_get_version.restype=ctypes.c_char_p
        print('libheif: '+lib.heif_get_version().decode())
    except (OSError,AttributeError):print('libheif: indisponível')
    if len(sys.argv)>1:
        for i,path in enumerate(sys.argv[1:],1):
            try:measure(Path(path),f'Arquivo {i}',1)
            except Exception as exc:print(f'Arquivo {i}: {exc}')
    else:
        with tempfile.TemporaryDirectory(prefix='lente-heic-bench-') as d:
            for name,w,h,thumb in [('12MP',4032,3024,(320,240)),('48MP',8064,6048,(320,240))]:
                path=Path(d)/(name+'.heic')
                make_heic(path,w,h,thumbnail=thumb)
                measure(path,name,3)
