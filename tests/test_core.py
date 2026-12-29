"""Headless regressions for the reader, folder metadata and responsive geometry.
Requires Python/Pillow/GIO but not GTK, Nautilus, or a display.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import threading
import time
import ctypes
from unittest.mock import patch

from lucent_test_environment import cache

from PIL import Image
from PIL.PngImagePlugin import PngInfo
from gi.repository import Gio, GLib

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'lente_core'))
import engine
import worker
from heic_fixture import make_heic

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name)
        self.jpg=self.d/'photo.jpg'
        Image.new('RGB',(500,320),'#2266aa').save(self.jpg)
        engine.CACHE.clear()

    def read(self,path,partial=None):
        loop=GLib.MainLoop()
        values=[]
        def done(value):
            values.append(value)
            loop.quit()
        request=engine.Request(done,partial)
        request.start(str(path))
        timer=GLib.timeout_add(17000,lambda:(loop.quit(),False)[1])
        if not values:loop.run()
        if GLib.MainContext.default().find_source_by_id(timer):
            GLib.source_remove(timer)
        self.assertEqual(len(values),1)
        if isinstance(values[0],Exception):raise values[0]
        return values[0]

    def seed(self,file,size=(180,110)):
        uri=Gio.File.new_for_path(str(file)).get_uri()
        p=Path(cache.name)/'thumbnails'/('xx-large' if max(size)>512 else 'large')/(hashlib.md5(uri.encode()).hexdigest()+'.png')
        p.parent.mkdir(parents=True,exist_ok=True)
        info=PngInfo()
        info.add_text('Thumb::URI',uri)
        info.add_text('Thumb::MTime',str(int(file.stat().st_mtime)))
        Image.new('RGB',size,'gold').save(p,pnginfo=info)

    def test_folder_icon_and_partial(self):
        partial=[]
        meta,raw=self.read(self.d,partial.append)
        self.assertIsInstance(meta['icon'],Gio.Icon)
        self.assertIsInstance(partial[0][0]['icon'],Gio.Icon)
        self.assertIn('folder',meta['icon'].to_string())
        self.assertEqual(meta['list'],['photo.jpg'])
        self.assertIsNone(raw)

    def test_custom_folder_icon(self):
        info=Gio.FileInfo()
        info.set_icon(Gio.ThemedIcon.new('folder'))
        info.set_attribute_string('metadata::custom-icon',self.jpg.as_uri())
        file=Gio.File.new_for_path(str(self.d))
        icon=engine.folder_icon(info,file)
        self.assertIsInstance(icon,Gio.FileIcon)
        self.assertEqual(icon.get_file().get_path(),str(self.jpg))
        info.set_attribute_string('metadata::custom-icon','https://example.invalid/icon.png')
        self.assertIsInstance(engine.folder_icon(info,file),Gio.ThemedIcon)
        info.set_attribute_string('metadata::custom-icon','photo.jpg')
        self.assertEqual(engine.folder_icon(info,file).get_file().get_path(),str(self.jpg))

    def test_panel_split_matches_reference_ratio(self):
        # All sizes are logical units; the same calculations work for
        # fractional GNOME display scales.
        for span in (500,760,968,1024,1280,1440,1536,1920,2194,2560,3840):
            upper=span-engine.PANEL_MIN_WIDTH
            pos=engine.clamp_panel_position(span,0,0,upper)
            self.assertLessEqual((span-pos)*100,47*span)
            self.assertLess(47*span-(span-pos)*100,100)
            self.assertEqual(engine.clamp_panel_position(span,pos,0,upper),pos)
            self.assertEqual(engine.clamp_panel_position(span,upper,0,upper),upper)
        self.assertEqual(engine.clamp_panel_position(968,339,0,738),514)
        self.assertEqual(engine.clamp_panel_position(2034,0,0,1804),1079)

    def test_panel_saved_width_and_narrow_window(self):
        # Old preferences can request a larger panel; they are clamped
        # immediately on opening, without changing the default width.
        self.assertEqual(engine.preferred_panel_position(968,680,0,738),514)
        self.assertEqual(engine.preferred_panel_position(968,320,0,738),648)
        self.assertEqual(engine.preferred_panel_position(1600,1000,0,1370),848)
        # If the native minimum is larger than 47% in a narrow window,
        # retain the legal GTK position and avoid clipping or oscillation.
        for span,minimum in ((400,230),(480,240),(600,320)):
            upper=span-minimum
            pos=engine.clamp_panel_position(span,0,0,upper)
            self.assertEqual(pos,upper)
            self.assertEqual(engine.clamp_panel_position(span,pos,0,upper),pos)
        self.assertEqual(engine.clamp_panel_position(1000,100,700,770),700)
        self.assertEqual(engine.clamp_panel_position(1000,900,700,770),770)

    def test_presentation_date_and_size(self):
        self.assertEqual(engine.display_date('29/12/2026  12:28'),'29 dez 2026 · 12:28')
        self.assertEqual(engine.display_date('03/03/2026 16:19'),'03 mar 2026 · 16:19')
        self.assertEqual(engine.display_date('17/99/2026 10:23'),'17/99/2026 10:23')
        self.assertEqual(engine.identity_description('main.rs',{'kind':'text','rows':[['Tamanho','178 KB']]}),'Rust · 178 KB')
        self.assertEqual(engine.identity_description('movie.mov',{'kind':'video','video_codec':'HEVC','rows':[['Tamanho','142 MB']]}),'Vídeo HEVC · 142 MB')
        self.assertEqual(engine.identity_description('photo.heic',{'kind':'photo','rows':[['Tamanho','6,1 MB']]}),'Imagem · 6,1 MB')
        for count,expected in [('1','1 item'),('16','16 itens'),('512 ou mais','512 ou mais itens')]:
            self.assertEqual(engine.identity_description('Example',{'kind':'folder','rows':[['Itens visíveis',count]]}),expected)
        self.assertEqual(engine.identity_description('Example',{'kind':'folder','rows':[]}), 'Pasta')

    def test_source_lexers_preserve_text_and_escape_markup(self):
        import gi
        gi.require_version('Pango','1.0')
        from gi.repository import Pango
        for filename,source in [
            ('main.rs','mod library;\nuse chrono::{Datelike, Duration};\nlet x = "<tag>&"; // comentário'),
            ('main.py','def f():\n    return "<b>&" # comentário'),
            ('main.ts','const value: number = 5; // comment'),
            ('test.sql','SELECT 1 FROM table_name -- comment'),
            ('Dockerfile','FROM ubuntu\n# comment\nRUN echo "hello"'),
            ('config.json','{"example": true, "count": 12}'),
            ('CMakeLists.txt','project(Example)\n# comentario')]:
            lang,alias=engine.source_language(filename)
            for prefer in (True,False):
                spans=engine.highlight_source(source,alias,prefer)
                self.assertEqual(''.join(value for _,value in spans),source)
                self.assertTrue(any(kind!='plain' for kind,_ in spans),filename)
                for dark in (True,False):
                    result=Pango.parse_markup(engine.code_markup(spans,dark),-1,'\0')
                    self.assertTrue(result[0])
                    self.assertEqual(result[2],source)
        spans=engine.highlight_source('mod library;\nuse std::{Cell, RefCell};','rust',False)
        self.assertIn(('keyword','mod'),spans)
        self.assertIn(('type','Cell'),spans)
        self.assertNotIn('<span',engine.code_markup(spans,True,True))
        self.assertIsNone(engine.source_language('notes.txt'))

    def test_source_preview_is_bounded_async_and_cached(self):
        source=self.d/'main.rs'
        original=('mod library;\nuse chrono::{Datelike, Duration};\n'+'let a = 1; // comment\n'*2500).encode()
        source.write_bytes(original)
        threads=[]
        old=engine.highlight_source
        def highlight(*args,**kwargs):
            threads.append(threading.get_ident())
            return old(*args,**kwargs)
        with patch.object(engine,'highlight_source',side_effect=highlight):
            meta,raw=self.read(source)
            self.assertEqual(meta['kind'],'text')
            self.assertEqual(meta['language'],'Rust')
            self.assertEqual(meta['note'],'Trecho inicial do arquivo.')
            self.assertLessEqual(len(meta['text'].splitlines()),220)
            self.assertEqual(''.join(v for _,v in meta['code_spans']),meta['text'])
            self.assertEqual(threads and threads[0]!=threading.get_ident(),True)
            self.assertIs(self.read(source)[0],meta)
            self.assertEqual(len(threads),1)
        self.assertIsNone(raw)
        self.assertEqual(source.read_bytes(),original)

    def test_source_busy_worker_uses_immediate_builtin_fallback(self):
        source=self.d/'main.rs'
        source.write_text('mod library;\nuse std::Cell;')
        self.assertTrue(engine.CODE_SLOTS.acquire(blocking=False))
        try:
            with patch.object(engine.CODE_POOL,'submit',side_effect=AssertionError('must not queue')):
                meta,raw=self.read(source)
        finally:engine.CODE_SLOTS.release()
        self.assertIn(('keyword','mod'),meta['code_spans'])
        self.assertIn(('type','Cell'),meta['code_spans'])
        self.assertIsNone(raw)

    def test_photo_geometry(self):
        fit=engine.preview_size
        self.assertEqual(fit(400,800,300),(202,405))
        self.assertEqual(fit(800,400,300),(300,150))
        self.assertEqual(fit(800,400,600),(460,230))
        self.assertEqual(fit(400,800,160),(160,320))
        self.assertEqual(fit(800,800,600),(405,405))
        self.assertEqual(fit(1600,100,220),(220,14))
        self.assertEqual(fit(800,400,300,100),(200,100))

    def test_video_geometry_and_metadata(self):
        # Real FFmpeg decodes both orientations; the UI uses these dimensions
        # for its responsive poster and as a fallback before playback starts.
        for dims in [(320,180),(180,320),(300,300)]:
            video=self.d/('video-%sx%s.mp4'%dims)
            subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i',
                  'testsrc2=size=%sx%s:rate=4'%dims,'-t','1','-c:v','libx264','-threads','1',str(video)],check=True)
            meta,raw=self.read(video)
            self.assertTrue(meta['play'] and raw)
            self.assertEqual(meta['video_wh'],list(dims))
            w,h=meta['wh']
            for available in (160,300,600):
                dw,dh=engine.preview_size(w,h,available)
                self.assertLessEqual(dw,min(available,engine.PREVIEW_MAX_W))
                self.assertLessEqual(dh,engine.PREVIEW_MAX_H)
                self.assertAlmostEqual(dw/dh,w/h,delta=.03)

    def test_resolution_label(self):
        for dims,out in [([3840,2160],'4K'),([2160,3840],'4K'),([1920,1080],'1080p'),
                         ([7680,4320],'8K'),([180,320],'180 × 320'),(None,'')]:
            self.assertEqual(engine.resolution_label(dims),out)

    def test_video_reuses_valid_large_thumbnail(self):
        video=self.d/'video.mp4'
        subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i',
                        'testsrc2=size=1920x1080:rate=4','-t','1','-c:v','libx264',
                        '-threads','1','-preset','ultrafast',str(video)],check=True)
        self.seed(video,(960,540))
        partial=[]
        meta,raw=self.read(video,partial.append)
        self.assertTrue(meta.get('thumbnail_reused'),meta)
        self.assertEqual(meta['video_codec'],'H264')
        self.assertEqual(meta['duration_label'],'00:01')
        self.assertEqual(meta['wh'],[960,540])
        self.assertEqual(raw.get_size(),960*540*4)
        self.assertTrue(partial)
        cached,buf=self.read(video)
        self.assertIs(raw,buf)

    def test_video_smaller_thumbnail_keeps_normal_decoder(self):
        video=self.d/'video-small.mp4'
        subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i',
                        'testsrc2=size=320x180:rate=4','-t','1','-c:v','libx264',
                        '-threads','1',str(video)],check=True)
        self.seed(video,(720,405))
        meta,raw=self.read(video)
        self.assertFalse(meta.get('thumbnail_reused'))
        self.assertTrue(meta['play'] and raw)
        self.assertEqual(meta['wh'],[960,540])

    def test_thumbnail_decode_off_main_context(self):
        self.seed(self.jpg)
        slow=self.d/'slow.py'
        slow.write_text('import time;time.sleep(3)')
        identities=[]
        original=engine.decode_thumbnail
        def decode(data):
            identities.append(threading.get_ident())
            return original(data)
        with patch.object(engine,'decode_thumbnail',side_effect=decode),patch.object(engine,'WORKER',slow),patch.object(engine,'TIMEOUT',.4):
            meta,raw=self.read(self.jpg)
        self.assertTrue(raw)
        self.assertTrue(identities)
        self.assertNotEqual(identities[0],threading.get_ident())

    def test_cache_prunes_changed_identity(self):
        self.read(self.jpg)
        old=list(engine.CACHE)
        self.assertEqual(len(old),1)
        Image.new('RGB',(17,19),'cyan').save(self.jpg)
        meta,raw=self.read(self.jpg)
        self.assertEqual(meta['wh'],[17,19])
        self.assertEqual(len(engine.CACHE),1)
        self.assertNotIn(old[0],engine.CACHE)
        engine.invalidate(str(self.jpg))
        self.assertFalse(engine.CACHE)

    def test_request_cancel_suppresses_late_callback(self):
        done=[]
        req=engine.Request(done.append)
        req.start(str(self.jpg))
        req.cancel()
        loop=GLib.MainLoop()
        GLib.timeout_add(50,lambda:(loop.quit(),False)[1])
        loop.run()
        self.assertFalse(done)
        self.assertTrue(req.cancelled.is_cancelled())

    def test_jpeg_and_cache(self):
        data,pixels=self.read(self.jpg)
        self.assertEqual(data['wh'],[500,320])
        self.assertEqual(pixels.get_size(),640000)
        self.assertIs(pixels,self.read(self.jpg)[1])

    def test_real_heic_native_primary_and_cache(self):
        # The fixture contains an actual HEVC still image, not a PNG renamed
        # to .heic. No thumbnailer executable is required.
        try:
            native=ctypes.CDLL('libheif.so.1')
            if not native.heif_have_decoder_for_format(1):self.skipTest('libheif HEVC decoder unavailable')
        except OSError:self.skipTest('libheif unavailable')
        fixture=self.d/'genuine.heic'
        try:make_heic(fixture,1600,1200)
        except subprocess.CalledProcessError:self.skipTest('FFmpeg libx265 encoder unavailable')
        meta,raw=self.read(fixture)
        self.assertEqual(meta.get('kind'),'photo')
        self.assertEqual(meta.get('wh'),[1120,840],meta)
        self.assertEqual(raw.get_size(),1120*840*4)
        self.assertIn(['Dimensões','1600 × 1200 px'],meta['rows'])
        self.assertNotIn('note',meta)
        self.assertIs(raw,self.read(fixture)[1])
        # Assert a decoded frame has meaningful varied pixel values.
        im=Image.frombytes('RGBA',(1120,840),raw.get_data())
        self.assertGreater(len(set(im.resize((24,18)).getdata())),40)

    def test_real_heic_embedded_small_is_upgraded_and_rotation_preserved(self):
        try:
            native=ctypes.CDLL('libheif.so.1')
            if not native.heif_have_decoder_for_format(1):self.skipTest('libheif HEVC decoder unavailable')
        except OSError:self.skipTest('libheif unavailable')
        for name,thumb,rotation,expected in (
            ('small-thumb',(320,240),0,[1120,840]),
            ('large-thumb',(1024,768),0,[1024,768]),
            ('portrait',None,1,[840,1120])):
            fixture=self.d/(name+'.heic')
            try:make_heic(fixture,1600,1200,thumbnail=thumb,rotation=rotation)
            except subprocess.CalledProcessError:self.skipTest('FFmpeg libx265 encoder unavailable')
            partial=[]
            meta,raw=self.read(fixture,partial.append)
            if name=='small-thumb':
                self.assertTrue(partial)
                self.assertEqual(partial[0][0]['wh'],[320,240])
            self.assertEqual(meta.get('wh'),expected,meta)
            self.assertEqual(raw.get_size(),expected[0]*expected[1]*4)
            self.assertNotIn('note',meta)
            if rotation:self.assertIn(['Dimensões','1200 × 1600 px'],meta['rows'])

    def test_staged_heif_prefers_legacy_cli_and_defers_primary(self):
        calls=[]
        def fake(name,args,timeout=4,pass_fds=()):
            calls.append((name,args))
            if name=='heif-info':return b'image: 4032x3024 (id=1), primary'
            size=(1120,840) if '-p' in args else (320,240)
            with os.fdopen(os.dup(pass_fds[0]),'wb') as out:
                Image.new('RGB',size,'blue').save(out,'PNG')
            return b''
        with patch.object(worker,'call',side_effect=fake),patch.object(worker,'NativeHeif',side_effect=AssertionError('legacy CLI first')):
            early={'rows':[]}
            first=worker.staged_heif(str(self.d/'photo.heic'),early,'quick')
            self.assertEqual(early['wh'],[320,240])
            self.assertTrue(early['reduced'])
            self.assertEqual(len(first),320*240*4)
            self.assertEqual(len([c for c in calls if c[0]=='heif-thumbnailer']),1)
            self.assertNotIn('-p',calls[0][1])
            final={'rows':[]}
            last=worker.staged_heif(str(self.d/'photo.heic'),final,'quality',prefer_cli=True)
            self.assertEqual(final['wh'],[1120,840])
            self.assertEqual(len(last),1120*840*4)
            self.assertNotIn('reduced',final)
            self.assertIn('-p',calls[2][1])

    def staged_worker(self,quality='success',quick_delay=0):
        fake=self.d/'stages.py'
        fake.write_text("""import json,sys,time
req=json.load(sys.stdin)
quick=req['heif_stage']=='quick'
if quick:
    time.sleep(%r)
    size=[320,240]
    meta=dict(kind='photo',rows=[['Dimensões','4032 × 3024 px']],wh=size,reduced=True,heif_source='thumbnailer',note='Prévia em resolução reduzida')
else:
    time.sleep(.65)
    if %r=='failure':raise SystemExit(1)
    size=[1120,840]
    meta=dict(kind='photo',rows=[['Dimensões','4032 × 3024 px']],wh=size)
sys.stdout.buffer.write(json.dumps(meta).encode()+b'\\n'+b'\\0'*(size[0]*size[1]*4))
""" % (quick_delay,quality))
        return fake

    def test_heif_first_frame_precedes_slow_quality_stage(self):
        file=self.d/'slow.heic'
        file.write_bytes(b'test')
        partial=[]
        t=time.monotonic()
        def seen(data):partial.append((time.monotonic()-t,data))
        with patch.object(engine,'WORKER',self.staged_worker()):
            meta,raw=self.read(file,seen)
        end=time.monotonic()-t
        self.assertEqual(partial[0][1][0]['wh'],[320,240])
        self.assertNotIn('note',partial[0][1][0])
        self.assertEqual(meta['wh'],[1120,840])
        self.assertGreater(end-partial[0][0],.5)
        self.assertEqual(raw.get_size(),1120*840*4)
        self.assertIs(raw,self.read(file)[1])

    def test_heif_keeps_partial_if_quality_worker_fails(self):
        file=self.d/'fail.heif'
        file.write_bytes(b'test')
        partial=[]
        with patch.object(engine,'WORKER',self.staged_worker('failure')):
            meta,raw=self.read(file,partial.append)
        self.assertTrue(partial)
        self.assertTrue(meta['reduced'])
        self.assertEqual(meta['wh'],[320,240])
        self.assertEqual(raw.get_size(),320*240*4)
        self.assertIn('L13',meta['diagnostic'])

    def test_heif_stalled_quick_stage_is_cancelled_and_quality_starts(self):
        file=self.d/'stall.heic'
        file.write_bytes(b'test')
        partial=[]
        with patch.object(engine,'WORKER',self.staged_worker(quick_delay=4)),patch.object(engine,'HEIF_QUICK_MS',150):
            t=time.monotonic()
            meta,raw=self.read(file,partial.append)
        self.assertLess(time.monotonic()-t,2.5)
        self.assertEqual(meta['wh'],[1120,840])
        self.assertFalse(partial)

    def test_heif_cli_falls_back_to_primary_when_embedded_fails(self):
        calls=[]
        def fake(name,args,timeout=4,pass_fds=()):
            calls.append((name,args))
            if name=='heif-info':return b'image: 4032x3024 (id=1), primary'
            if '-p' not in args:raise subprocess.CalledProcessError(1,name)
            with os.fdopen(os.dup(pass_fds[0]),'wb') as out:
                Image.new('RGB',(1120,840),'green').save(out,'PNG')
            return b''
        meta={'rows':[]}
        with patch.object(worker,'NativeHeif',side_effect=OSError('unavailable')),patch.object(worker,'call',side_effect=fake):
            raw=worker.photo(str(self.d/'fallback.heic'),'heic',meta)
        self.assertEqual(meta['wh'],[1120,840])
        self.assertEqual(len(raw),1120*840*4)
        self.assertEqual(len([c for c in calls if c[0]=='heif-thumbnailer']),2)

    def test_file_watch_detects_atomic_replacement_and_invalidates(self):
        self.read(self.jpg)
        calls=[]
        loop=GLib.MainLoop()
        watcher=engine.FileWatch(str(self.jpg),lambda:(calls.append(True),loop.quit()),debounce=70)
        try:
            new=self.d/'replacement.jpg'
            Image.new('RGB',(70,90),'pink').save(new)
            os.replace(new,self.jpg)
            timer=GLib.timeout_add(3000,lambda:(loop.quit(),False)[1])
            loop.run()
            if GLib.MainContext.default().find_source_by_id(timer):GLib.source_remove(timer)
            self.assertEqual(calls,[True])
            self.assertFalse(engine.CACHE)
            self.assertEqual(self.read(self.jpg)[0]['wh'],[70,90])
        finally:watcher.close()
        Image.new('RGB',(90,70),'pink').save(self.jpg)
        GLib.timeout_add(180,lambda:(loop.quit(),False)[1])
        loop.run()
        self.assertEqual(calls,[True])

    def test_file_watch_ignores_other_file(self):
        calls=[]
        loop=GLib.MainLoop()
        watcher=engine.FileWatch(str(self.jpg),lambda:calls.append(True),debounce=50)
        try:
            (self.d/'unrelated.txt').write_text('changed')
            GLib.timeout_add(140,lambda:(loop.quit(),False)[1])
            loop.run()
            self.assertFalse(calls)
        finally:watcher.close()

    def test_heif_thumbnailer_prefers_embedded(self):
        calls=[]
        def fake(name,args,timeout=4,pass_fds=()):
            calls.append((name,args,timeout))
            if name=='heif-info':return b'image: 4032x3024 (id=1), primary'
            with os.fdopen(os.dup(pass_fds[0]),'wb') as out:
                Image.new('RGB',(900,675),'blue').save(out,'PNG')
            return b''
        meta={'rows':[]}
        with patch.object(worker,'call',side_effect=fake):
            raw=worker.photo(str(self.d/'face.heic'),'heic',meta)
        self.assertNotIn('-p',calls[0][1])
        self.assertGreater(calls[0][2],4)
        self.assertEqual(meta['wh'],[900,675])
        self.assertEqual(len(raw),900*675*4)
        self.assertIn(['Dimensões','4032 × 3024 px'],meta['rows'])

    def test_heif_keeps_embedded_when_upgrade_times_out(self):
        def fake(name,args,timeout=4,pass_fds=()):
            if name=='heif-info':return b'image: 4000x3000 (id=1), primary'
            if '-p' in args:raise subprocess.TimeoutExpired(name,timeout)
            with os.fdopen(os.dup(pass_fds[0]),'wb') as out:
                Image.new('RGB',(320,240),'blue').save(out,'PNG')
            return b''
        meta={'rows':[]}
        with patch.object(worker,'call',side_effect=fake):
            raw=worker.photo(str(self.d/'face.heic'),'heic',meta)
        self.assertEqual(meta['wh'],[320,240])
        self.assertEqual(len(raw),320*240*4)
        self.assertTrue(meta['reduced'])

    def test_heif_upgrade_succeeds(self):
        def fake(name,args,timeout=4,pass_fds=()):
            if name=='heif-info':return b'image: 4000x3000 (id=1), primary'
            size=(1000,750) if '-p' in args else (250,188)
            with os.fdopen(os.dup(pass_fds[0]),'wb') as out:
                Image.new('RGB',size,'blue').save(out,'PNG')
            return b''
        meta={'rows':[]}
        with patch.object(worker,'call',side_effect=fake):worker.photo(str(self.d/'face.heic'),'heic',meta)
        self.assertEqual(meta['wh'],[1000,750])
        self.assertNotIn('note',meta)

    def test_heif_timeout_with_gnome_thumbnail(self):
        f=self.d/'foto.heic'
        f.write_bytes(b'example')
        self.seed(f)
        slow=self.d/'slow.py'
        slow.write_text('import time; time.sleep(3)')
        partial=[]
        with patch.object(engine,'WORKER',slow),patch.object(engine,'HEIF_DEADLINE',.35):
            meta,raw=self.read(f,partial.append)
        self.assertEqual(partial[0][0]['wh'],[180,110])
        self.assertEqual(meta['wh'],[180,110])
        self.assertIn('GNOME',meta['note'])
        self.assertIn('L03',meta['diagnostic'])
        self.assertNotIn('L03',meta['note'])
        with patch.object(engine.Request,'read_worker',side_effect=AssertionError('cache expected')):
            self.assertIs(self.read(f)[1],raw)

    def test_fast_failure_waits_for_thumbnail(self):
        f=self.d/'fake.heic'
        f.write_bytes(b'example')
        self.seed(f)
        partial=[]
        bad=self.d/'bad.py'
        bad.write_text('raise SystemExit(1)')
        # Force an asynchronous thumbnail read to arrive after the worker.
        orig=engine.Request.thumbnail_info
        def late(job,source,result):
            def resume():
                if job.done is not None:orig(job,source,result)
                return False
            GLib.timeout_add(100,resume)
        with patch.object(engine,'WORKER',bad),patch.object(engine.Request,'thumbnail_info',late):
            meta,raw=self.read(f,partial.append)
        self.assertTrue(raw)
        self.assertTrue(partial)
        self.assertIn('L13',meta['diagnostic'])

    def test_keep_bigger_gnome_thumbnail(self):
        self.seed(self.jpg,(900,576))
        meta,raw=self.read(self.jpg)
        # GIO recognises xx-large on supported systems; verify arbitration
        # independently of whether this particular GLib advertises it.
        job=engine.Request(lambda _:None)
        job.thumb=({'wh':[900,576]},GLib.Bytes.new(b'x'))
        results=[]
        job.done=results.append
        job.finish(({'kind':'photo','wh':[500,320],'rows':[]},GLib.Bytes.new(b'y')))
        self.assertEqual(results[0][0]['wh'],[900,576])

    def test_no_thumbnail_still_reports_error(self):
        bad=self.d/'missing.py'
        with patch.object(engine,'WORKER',bad):
            meta,raw=self.read(self.jpg)
        self.assertIn('L13',meta['note'])
        self.assertIsNone(raw)

    def test_text_and_zip_and_video(self):
        import zipfile
        p=self.d/'a.txt'
        p.write_text('Olá!')
        self.assertEqual(self.read(p)[0]['text'],'Olá!')
        z=self.d/'a.zip'
        with zipfile.ZipFile(z,'w') as archive:archive.writestr('a.txt','oi')
        self.assertEqual(self.read(z)[0]['list'],['a.txt'])
        video=self.d/'a.mp4'
        subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=128x72:rate=5','-t','1','-c:v','libx264','-threads','1',str(video)],check=True)
        meta,raw=self.read(video)
        self.assertTrue(meta['play'] and raw)

if __name__=='__main__':unittest.main(verbosity=2)
