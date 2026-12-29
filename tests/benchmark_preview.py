#!/usr/bin/python3
"""Benchmark reproduzível. Compare duas pastas extraídas; não usa arquivos pessoais.
Uso: /usr/bin/python3 -B tests/benchmark_preview.py /caminho/Lente-1.6
"""
import hashlib
import io
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]

def child(root,video_path,cache_dir,n):
    os.environ['XDG_CACHE_HOME']=cache_dir
    from gi.repository import Gio,GLib
    sys.path.insert(0,str(Path(root)/'lente_core'))
    import engine
    times=[];reused=0
    for i in range(n+1):
        engine.CACHE.clear()  # GNOME disk thumbnail remains; in-memory cache does not.
        loop=GLib.MainLoop(); results=[]
        def done(value):
            results.append(value);loop.quit()
        start=time.perf_counter()
        request=engine.Request(done)
        request.start(video_path)
        timer=GLib.timeout_add(17000,lambda:(loop.quit(),False)[1])
        if not results:loop.run()
        if GLib.MainContext.default().find_source_by_id(timer):GLib.source_remove(timer)
        if not results:request.cancel();raise RuntimeError('Prévia não retornou.')
        elapsed=(time.perf_counter()-start)*1000
        meta,raw=results[0]
        assert meta.get('play') and raw and meta['wh']==[960,540],meta
        if i:
            times.append(round(elapsed,2));reused+=bool(meta.get('thumbnail_reused'))
    print(json.dumps({'mediana_ms':round(statistics.median(times),2),'amostras_ms':times,'reutilizadas':reused}))

def main(previous):
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    if not (previous/'lente_core/engine.py').is_file():raise SystemExit('Informe a pasta extraída da versão anterior.')
    with tempfile.TemporaryDirectory(prefix='lente-bench-') as d:
        home=Path(d);video=home/'sintetico.mp4'
        subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=1920x1080:rate=20',
                        '-t','2','-c:v','libx264','-threads','2','-preset','ultrafast',str(video)],check=True)
        cached=home/'cache-valid';empty=home/'cache-empty';empty.mkdir()
        uri=video.as_uri()
        target=cached/'thumbnails'/'xx-large'/(hashlib.md5(uri.encode()).hexdigest()+'.png')
        target.parent.mkdir(parents=True)
        meta=PngInfo();meta.add_text('Thumb::URI',uri);meta.add_text('Thumb::MTime',str(int(video.stat().st_mtime)))
        out=subprocess.run(['/usr/bin/ffmpeg','-v','error','-ss','0.24','-i',str(video),'-frames:v','1','-vf','scale=960:540',
                            '-threads','1','-f','image2pipe','-vcodec','png','pipe:1'],check=True,stdout=subprocess.PIPE).stdout
        with Image.open(io.BytesIO(out)) as im:im.save(target,pnginfo=meta)
        for title,cache in [('sem miniatura GNOME',empty),('miniatura GNOME válida 960×540',cached)]:
            samples=[[],[]];reused=[0,0]
            for order in ((0,1),(1,0)):
                for k in order:
                    root=(previous,ROOT)[k]
                    result=subprocess.run(['/usr/bin/python3','-B',str(Path(__file__).resolve()),'--child',
                       str(root),str(video),str(cache),'8'],check=True,capture_output=True,text=True)
                    data=json.loads(result.stdout)
                    samples[k].extend(data['amostras_ms'])
                    reused[k]+=data['reutilizadas']
            print(title)
            for root,ts,r in zip((previous,ROOT),samples,reused):
                print(f'  {root.name}: {statistics.median(ts):.1f} ms (mediana, {len(ts)} amostras; {r} miniaturas reaproveitadas)')
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--child':child(*sys.argv[2:5],int(sys.argv[5]))
    elif len(sys.argv)==2:main(Path(sys.argv[1]).resolve())
    else:raise SystemExit(__doc__)
