"""Testes locais com dados sintéticos. Não dependem de um monitor."""
from pathlib import Path
import io
import os
import subprocess
import sys
import tempfile
import hashlib
from unittest.mock import Mock,patch
import time
import unittest
import zipfile

from lucent_test_environment import cache

from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import lente
from gi.repository import Gtk,Gdk,Gio,GLib,GObject,Pango

class Item(GObject.Object):
    file=GObject.Property(type=GObject.Object)

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name)
        self.im=Image.new('RGB',(500,320),'#1f5a70')
        self.jpg=self.d/'foto $ç ; (1).jpg'
        self.im.save(self.jpg)

    def wait(self,start,partial=None):
        loop=GLib.MainLoop()
        results=[]
        def done(value):
            results.append(value)
            loop.quit()
        request=lente.engine.Request(done,partial)
        start(request)
        if not results:
            timer=GLib.timeout_add(17000,lambda:loop.quit())
            loop.run()
            lente.remove(timer)
        self.assertEqual(len(results),1)
        if isinstance(results[0],Exception):raise results[0]
        return results[0]

    def read(self,file,page=1,partial=None):
        return self.wait(lambda job:job.start(str(file),page),partial)

    def pump(self,ms):
        loop=GLib.MainLoop()
        GLib.timeout_add(ms,lambda:loop.quit())
        loop.run()

    def panel(self):
        p=lente.Panel.__new__(lente.Panel)
        p.closed=False
        p.generation=p.wait=p.idle=p.rebind=p.delay=0
        p.slot=p.stream=p.event=p.selection=None
        p.scroller=Mock()
        p.busy=Mock()
        p.render=Mock()
        p.blank=Mock()
        self.addCleanup(p.cancel)
        return p

    def test_photo(self):
        exif=Image.Exif()
        exif[274]=6
        exif[272]='Camera 42'
        self.im.save(self.jpg,exif=exif)
        m,data=self.read(self.jpg)
        self.assertEqual(m['wh'],[320,500])
        self.assertIn(['Câmera','Camera 42'],m['rows'])
        self.assertEqual(data.get_size(),320*500*4)
        tex=Gdk.MemoryTexture.new(320,500,Gdk.MemoryFormat.R8G8B8A8,data,1280)
        self.assertEqual(tex.get_height(),500)

    def test_panel_css_parses(self):
        provider=Gtk.CssProvider()
        errors=[]
        provider.connect('parsing-error',lambda p,s,e:errors.append(str(e)))
        provider.load_from_path(str(ROOT/'lente_core/panel.css'))
        self.assertFalse(errors,errors)

    def test_gtk_paned_drag_is_clamped(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        p=self.panel()
        p.resize=p.clamp_idle=p.align_tick=0
        p.clamping=False
        p.width=320
        p.pane=Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        p.pane.set_resize_start_child(True)
        p.pane.set_resize_end_child(False)
        p.pane.set_shrink_end_child(False)
        p.frame=Gtk.Box()
        p.frame.set_size_request(lente.engine.PANEL_MIN_WIDTH,-1)
        p.pane.set_start_child(Gtk.Box())
        p.pane.set_end_child(p.frame)
        win=Gtk.Window(default_width=960,default_height=500)
        win.set_child(p.pane)
        self.addCleanup(win.destroy)
        self.addCleanup(p.cancel_panel_alignment)
        p.pane.connect('notify::position',p.resized)
        for prop in ('min-position','max-position'):
            p.pane.connect('notify::'+prop,p.geometry_changed)
        with patch.object(lente,'save'):
            win.present()
            self.pump(150)
            span=p.pane.get_width()
            self.assertGreater(span,500)
            p.pane.set_position(span//4)
            self.pump(50)
            self.assertLessEqual((span-p.pane.get_position())*100,47*span)
            p.pane.set_position(span-300)
            self.pump(50)
            self.assertEqual(p.pane.get_position(),span-300)
            p.cancel_panel_alignment()

    def test_responsive_photo_widget(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        raw=GLib.Bytes.new(bytes(400*800*4))
        texture=Gdk.MemoryTexture.new(400,800,Gdk.MemoryFormat.R8G8B8A8,raw,1600)
        preview=lente.PhotoPreview(texture,'vertical.png')
        self.assertEqual(preview.get_request_mode(),Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH)
        self.assertEqual(preview.measure(Gtk.Orientation.HORIZONTAL,-1)[0],0)
        self.assertEqual(preview.measure(Gtk.Orientation.VERTICAL,160)[:2],(320,320))
        self.assertEqual(preview.measure(Gtk.Orientation.VERTICAL,300)[:2],(405,405))

    def test_extension_chip_full_text(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        chip=lente.extension_chip('HEIC')
        self.assertEqual(chip.get_text(),'HEIC')
        self.assertEqual(chip.get_ellipsize(),Pango.EllipsizeMode.NONE)
        self.assertGreater(chip.measure(Gtk.Orientation.HORIZONTAL,-1)[0],0)
        self.assertEqual(lente.extension_chip('MPEG4').get_text(),'MPEG4')

    def test_details_badges_and_compact_actions(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        p=self.panel();p.file=Gio.File.new_for_path(str(self.jpg));p.path=p.file.get_path()
        root=lente.box();p.body=Mock(return_value=root)
        raw=GLib.Bytes.new(bytes(4*4*4))
        rows=[['Dimensões','5568 × 3712 px'],['Câmera','NIKON D5'],
              ['Exposição','ƒ/4 · ISO 51200'],['Tamanho','6,2 MB'],['Modificação','29/12/2026 12:28']]
        lente.Panel.render(p,({'kind':'photo','wh':[4,4],'rows':rows},raw))
        widgets=list(lente.nodes(root))
        self.assertTrue(any(isinstance(w,Gtk.Label) and w.get_text()=='Detalhes' for w in widgets))
        self.assertFalse(any(isinstance(w,Gtk.Label) and w.get_text()=='INFORMAÇÕES DO ARQUIVO' for w in widgets))
        chips=[w.get_text() for w in widgets if isinstance(w,Gtk.Label) and w.has_css_class('lente-info-chip')]
        self.assertCountEqual(chips,['5568 × 3712 px','NIKON D5','ƒ/4 · ISO 51200'])
        self.assertEqual([w.get_text() for w in widgets if w.has_css_class('lente-date-chip')],['29 dez 2026 · 12:28'])
        self.assertEqual([w.get_text() for w in widgets if w.has_css_class('lente-size-chip')],['6,2 MB'])
        identity=next(w for w in widgets if w.has_css_class('lente-identity'))
        self.assertEqual(identity.get_first_child().get_text(),self.jpg.name)
        self.assertEqual(identity.get_first_child().get_next_sibling().get_text(),'JPG')
        self.assertIn('Imagem · 6,2 MB',[w.get_text() for w in widgets if isinstance(w,Gtk.Label)])
        for icon in [w for w in widgets if w.has_css_class('lente-info-icon')]:
            self.assertEqual(icon.get_pixel_size(),14)
        for b in [w for w in widgets if isinstance(w,Gtk.Button)]:
            if isinstance(b.get_child(),Gtk.Image):self.assertEqual(b.get_child().get_pixel_size(),13)

    def test_responsive_media_paintable(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        poster=Gdk.MemoryTexture.new(800,400,Gdk.MemoryFormat.R8G8B8A8,GLib.Bytes.new(bytes(800*400*4)),3200)
        portrait=Gdk.MemoryTexture.new(400,800,Gdk.MemoryFormat.R8G8B8A8,GLib.Bytes.new(bytes(400*800*4)),1600)
        preview=lente.PhotoPreview(poster,'video.mp4')
        self.assertEqual(preview.measure(Gtk.Orientation.VERTICAL,300)[:2],(150,150))
        preview.set_paintable(portrait)
        self.assertEqual(preview.measure(Gtk.Orientation.VERTICAL,300)[:2],(405,405))
        self.assertEqual(preview.measure(Gtk.Orientation.VERTICAL,160)[:2],(320,320))
        preview.set_paintable(None)
        self.assertEqual(preview.measure(Gtk.Orientation.VERTICAL,300)[:2],(150,150))
        self.assertEqual(preview.paintable_handlers,[])

    def test_panel_actions_preserve_zoom_and_open(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        p=self.panel()
        p.file=Gio.File.new_for_path(str(self.jpg))
        p.path=str(self.jpg)
        container=lente.box()
        p.body=Mock(return_value=container)
        raw=GLib.Bytes.new(bytes(4*4*4))
        lente.Panel.render(p,({'kind':'photo','wh':[4,4],'rows':[]},raw))
        buttons=[w for w in lente.nodes(container) if isinstance(w,Gtk.Button)]
        self.assertEqual([w.get_icon_name() for w in reversed(buttons)],['document-open-symbolic','edit-find-symbolic','edit-copy-symbolic'])
        self.assertTrue(any(w.get_tooltip_text()=='Abrir arquivo' for w in buttons))

    def test_video_overlay_and_file_information(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        p=self.panel()
        p.file=Gio.File.new_for_path(str(self.d/'clipe.mov'))
        p.path=p.file.get_path()
        container=lente.box()
        p.body=Mock(return_value=container)
        p.play=Mock()
        metadata={'kind':'video','wh':[160,90],'video_wh':[3840,2160],
                  'video_codec':'HEVC','play':True,'duration_label':'01:01',
                  'rows':[['Vídeo','3840 × 2160 · HEVC'],['Duração','01:01'],
                          ['Áudio','AAC · 48000 Hz'],['Tamanho','142 MB'],
                          ['Modificação','03/03/2026 16:19']]}
        raw=GLib.Bytes.new(bytes(160*90*4))
        lente.Panel.render(p,(metadata,raw))
        widgets=list(lente.nodes(container))
        overlays=[w for w in widgets if isinstance(w,Gtk.Overlay)]
        self.assertEqual(len(overlays),1)
        overlay=overlays[0]
        self.assertIsInstance(overlay.get_child(),lente.PhotoPreview)
        play=next(w for w in widgets if isinstance(w,Gtk.Button) and w.get_icon_name()=='media-playback-start-symbolic')
        self.assertIs(play.get_parent(),overlay)
        badge=next(w for w in widgets if isinstance(w,Gtk.Label) and w.has_css_class('lente-duration'))
        self.assertIs(badge.get_parent(),overlay)
        self.assertEqual(badge.get_text(),'01:01')
        self.assertIn('MOV · 4K',[w.get_text() for w in widgets if isinstance(w,Gtk.Label)])
        self.assertIn('Vídeo HEVC · 142 MB',[w.get_text() for w in widgets if isinstance(w,Gtk.Label)])
        self.assertEqual(len([w for w in widgets if w.has_css_class('lente-info-icon')]),5)
        play.emit('clicked')
        p.play.assert_called_once()
        self.assertEqual(len([w for w in widgets if isinstance(w,Gtk.Button)]),3)

    def test_source_preview_native_gutter_and_identity(self):
        if not Gtk.init_check():self.skipTest('Sem sessão gráfica GTK')
        p=self.panel()
        p.file=Gio.File.new_for_path(str(self.d/'main.rs'))
        p.path=p.file.get_path()
        container=lente.box()
        p.body=Mock(return_value=container)
        source='mod library;\nuse std::{Cell, RefCell};\nlet x = "<code>&";'
        meta={'kind':'text','text':source,'code_spans':lente.engine.highlight_source(source,'rust',False),
              'rows':[['Tamanho','178 KB'],['Modificação','29/12/2026 12:28']]}
        lente.Panel.render(p,(meta,None))
        widgets=list(lente.nodes(container))
        gutter=next(w for w in widgets if w.has_css_class('lente-code-gutter'))
        self.assertEqual(gutter.get_text(),'1\n2\n3')
        self.assertFalse(gutter.get_selectable())
        code=next(w for w in widgets if w.has_css_class('lente-source-text'))
        self.assertEqual(code.get_text(),source)
        self.assertTrue(code.get_selectable())
        self.assertIn('Rust · 178 KB',[w.get_text() for w in widgets if isinstance(w,Gtk.Label)])
        identity=next(w for w in widgets if w.has_css_class('lente-identity'))
        self.assertEqual(identity.get_first_child().get_text(),'main.rs')
        self.assertEqual(identity.get_first_child().get_next_sibling().get_text(),'RS')

    def test_removed_organizer_is_not_loaded(self):
        self.assertFalse(hasattr(lente,'organizer_ui'))
        self.assertFalse(hasattr(lente.Panel,'show_organizer'))
        self.assertEqual(lente.LenteProvider.get_background_items(None,None),[])

    def test_images(self):
        for ext in ['png','webp','gif','tiff','bmp']:
            p=self.d/('a.'+ext)
            self.im.save(p)
            self.assertEqual(self.read(p)[0]['wh'],[500,320])

    def test_cache_change(self):
        m,buf=self.read(self.jpg)
        self.assertIs(buf,self.read(self.jpg)[1])
        self.im.resize((14,18)).save(self.jpg)
        self.assertEqual(self.read(self.jpg)[0]['wh'],[14,18])

    def test_text(self):
        p=self.d/'código.py'
        p.write_text('teste ábç <b>\n'*12000)
        m,_=self.read(p)
        self.assertLessEqual(len(m['text'].splitlines()),220)
        self.assertIn('ábç <b>',m['text'])
        self.assertIn('note',m)

    def test_folder(self):
        (self.d/'.oculto').write_text('o')
        m,_=self.read(self.d)
        self.assertEqual(m['list'],[self.jpg.name])
        self.assertIsInstance(m['icon'],Gio.Icon)
        self.assertIn('folder',m['icon'].to_string())
        self.assertEqual(self.wait(lambda j:j.batch([str(self.d),str(self.jpg)])),(self.jpg.stat().st_size,1))

    def test_zip(self):
        z=self.d/'itens.zip'
        with zipfile.ZipFile(z,'w') as f:f.writestr('pasta/olá.txt','sem extração')
        self.assertIn('pasta/olá.txt',self.read(z)[0]['list'])
        self.assertFalse((self.d/'pasta').exists())

    def test_pdf(self):
        p=self.d/'dois.pdf'
        self.im.save(p,save_all=True,append_images=[Image.new('RGB',(300,300),'gold')])
        m,first=self.read(p)
        n,last=self.read(p,9)
        self.assertEqual((m['pages'],n['page']),(2,2))
        self.assertNotEqual(first,last)

    def test_video(self):
        video=self.d/'clipe.mp4'
        subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=256x144:rate=8','-t','2','-c:v','libx264','-threads','1',str(video)],check=True)
        m,raw=self.read(video)
        self.assertTrue(m['play'] and raw)
        self.assertIn(['Duração','00:02'],m['rows'])

    def test_audio(self):
        audio=self.d/'onda.wav'
        subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=600:duration=2',str(audio)],check=True)
        m,raw=self.read(audio)
        self.assertTrue(m['play'])
        self.assertFalse(raw)

    def test_unreadable(self):
        p=self.d/'corrompido.jpg'
        p.write_bytes(b'not jpeg')
        self.assertIn('note',self.read(p)[0])
        l=self.d/'atalho.jpg'
        l.symlink_to(self.jpg)
        self.assertFalse(self.read(l)[1])
        fif=self.d/'pipe.txt'
        os.mkfifo(fif)
        self.assertIn('note',self.read(fif)[0])

    def test_model(self):
        store=Gio.ListStore.new(Item)
        for i in range(201):
            store.append(Item(file=Gio.File.new_for_path(str(self.d/str(i)))))
        for m in (store,Gtk.TreeListModel.new(store,False,False,lambda item:None)):
            model=Gtk.MultiSelection.new(m)
            self.assertEqual(lente.selected(model),(0,[]))
            model.select_item(124,True)
            self.assertEqual(lente.selected(model)[1][0].get_basename(),'124')
            model.select_all()
            n,files=lente.selected(model)
            self.assertEqual((n,len(files)),(201,128))

    def test_cancel(self):
        callback=Mock()
        job=lente.engine.Request(callback)
        job.cancel()
        job.start(str(self.jpg))
        self.pump(35)
        callback.assert_not_called()

    def test_stale_result(self):
        p=self.panel()
        first=p.request(p.render)
        late=first.done
        p.cancel()
        p.request(p.render).finish('b')
        late('a')
        p.render.assert_called_once_with('b')

    def test_same_selection(self):
        p=self.panel()
        f=Gio.File.new_for_path(str(self.jpg))
        p.choose(1,[f])
        self.pump(39)
        for n in range(200):p.choose(1,[Gio.File.new_for_uri(f.get_uri())])
        self.pump(400)
        p.render.assert_called_once()
        self.assertEqual(p.render.call_args.args[0][0]['kind'],'photo')
        self.assertEqual(p.generation,2)

    def test_fast_arrows(self):
        p=self.panel()
        files=[self.d/(str(i)+'.txt') for i in range(100)]
        for f in files:
            f.write_text(f.stem)
            p.choose(1,[Gio.File.new_for_path(str(f))])
        self.pump(180)
        p.render.assert_called_once()
        self.assertEqual(p.render.call_args.args[0][0]['text'],'99')
        p.busy.assert_not_called()

    def test_switch_during_decode(self):
        p=self.panel()
        slow=self.d/'slow.py'
        slow.write_text('import time;time.sleep(3)')
        txt=self.d/'final.txt'
        txt.write_text('fim')
        with patch.object(lente.engine,'WORKER',slow):
            p.choose(1,[Gio.File.new_for_path(str(self.jpg))])
            self.pump(80)
            first=p.event
            self.assertIsNotNone(first.proc)
            p.choose(1,[Gio.File.new_for_path(str(txt))])
            self.pump(200)
        self.assertTrue(first.cancelled.is_cancelled())
        p.render.assert_called_once()
        p.busy.assert_not_called()
        self.assertEqual(p.render.call_args.args[0][0]['text'],'fim')

    def test_missing(self):
        with self.assertRaises(lente.engine.Failure) as caught:self.read(self.d/'gone')
        self.assertEqual(caught.exception.code,'L02')

    def test_folder_limit(self):
        for n in range(620):(self.d/str(n)).touch()
        m,_=self.read(self.d)
        self.assertEqual(len(m['list']),12)
        self.assertIn(['Itens visíveis','512 ou mais'],m['rows'])

    def test_install(self):
        env=dict(os.environ,XDG_DATA_HOME=str(self.d),PYTHONDONTWRITEBYTECODE='1')
        def run(action):
            return subprocess.run(['/usr/bin/python3',str(ROOT/'instalar.py'),action],env=env,capture_output=True)
        dest=self.d/'nautilus-python/extensions'
        dest.mkdir(parents=True)
        (dest/'outra.py').write_text('X=1')
        self.assertEqual(run('instalar').returncode,0)
        self.assertTrue((dest/'lente.py').exists())
        self.assertNotEqual(run('instalar').returncode,0)
        self.assertEqual(run('remover').returncode,0)
        self.assertEqual(list(dest.iterdir()),[dest/'outra.py'])
    def test_basic_without_worker(self):
        from unittest.mock import patch
        f=self.d/'leitura.txt'
        f.write_text('Prévia local • 123')
        with patch.object(lente.engine.Request,'read_worker',side_effect=AssertionError('worker não deve iniciar')) as spy:
            self.assertEqual(self.read(f)[0]['text'],'Prévia local • 123')
            self.assertIn(f.name,self.read(self.d)[0]['list'])
            self.assertEqual(self.read(self.d)[0]['kind'],'folder')
            spy.assert_not_called()

    def test_worker_missing(self):
        from unittest.mock import patch
        with patch.object(lente.engine,'WORKER',self.d/'ausente.py'):
            meta,buf=self.read(self.jpg)
            self.assertIn('L13',meta['note'])
            self.assertTrue(meta['rows'])
            self.assertNotIn(str(self.d),meta['note'])

    def test_timeout(self):
        from unittest.mock import patch
        p=self.d/'slow.py'
        p.write_text('import time;time.sleep(3)')
        start=time.monotonic()
        with patch.object(lente.engine,'WORKER',p),patch.object(lente.engine,'TIMEOUT',.16):
            self.assertIn('L03',self.read(self.jpg)[0]['note'])
            self.assertLess(time.monotonic()-start,2)

    def test_inflight_cancel(self):
        p=self.d/'slow.py'
        p.write_text('import time;time.sleep(3)')
        done=Mock()
        with patch.object(lente.engine,'WORKER',p):
            job=lente.engine.Request(done)
            job.start(str(self.jpg))
            self.pump(90)
            self.assertIsNotNone(job.proc)
            job.cancel()
            self.pump(50)
            self.assertIsNone(job.proc)
            done.assert_not_called()

    def seed(self,delta=0):
        from PIL.PngImagePlugin import PngInfo
        uri=Gio.File.new_for_path(str(self.jpg)).get_uri()
        p=Path(cache.name)/'thumbnails'/'large'/(hashlib.md5(uri.encode()).hexdigest()+'.png')
        p.parent.mkdir(parents=True,exist_ok=True)
        info=PngInfo()
        info.add_text('Thumb::URI',uri)
        info.add_text('Thumb::MTime',str(int(self.jpg.stat().st_mtime)+delta))
        Image.new('RGB',(180,110),'#cf8040').save(p,pnginfo=info)
        return p

    def test_rescue_thumbnail(self):
        self.seed()
        partial=[]
        slow=self.d/'slow.py'
        slow.write_text('import time;time.sleep(3)')
        with patch.object(lente.engine,'WORKER',slow),patch.object(lente.engine,'TIMEOUT',.3):
            meta,raw=self.read(self.jpg,partial=partial.append)
        self.assertEqual(partial[0][0]['wh'],[180,110])
        self.assertEqual(meta['wh'],[180,110])
        self.assertEqual(raw.get_size(),180*110*4)
        self.assertIn('GNOME',meta['note'])
        self.assertIn('L03',meta['diagnostic'])
        self.assertNotIn('L03',meta['note'])

    def test_progressive(self):
        self.seed()
        partial=[]
        meta,raw=self.read(self.jpg,partial=partial.append)
        self.assertEqual(partial[0][0]['wh'],[180,110])
        self.assertEqual(meta['wh'],[500,320])
        self.assertNotIn('note',meta)
        self.read(self.jpg,partial=partial.append)
        self.assertEqual(len(partial),1)

    def test_stale_thumb(self):
        self.seed(-30)
        partial=[]
        meta,raw=self.read(self.jpg,partial=partial.append)
        self.assertEqual(meta['wh'],[500,320])
        self.assertFalse(partial)

    def test_large_file(self):
        for path in [self.d/'normal.txt',self.d/'nome.semformato']:
            path.write_bytes(b'abc'+bytes([0])+b'xyz')
            self.assertNotIn('text',self.read(path)[0])

    def test_update_preserves_edits(self):
        env=dict(os.environ,XDG_DATA_HOME=str(self.d),PYTHONDONTWRITEBYTECODE='1')
        def run(action):
            return subprocess.run(['/usr/bin/python3',str(ROOT/'instalar.py'),action],env=env,capture_output=True)
        self.assertEqual(run('instalar').returncode,0)
        self.assertEqual(run('atualizar').returncode,0)
        p=self.d/'nautilus-python/extensions/lente.py'
        p.write_text('minha edição local')
        self.assertNotEqual(run('atualizar').returncode,0)
        self.assertEqual(p.read_text(),'minha edição local')

if __name__=='__main__':unittest.main(verbosity=2)
