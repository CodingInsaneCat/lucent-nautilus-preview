"""Testes sem Nautilus/GTK, exclusivamente em diretórios temporários."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'lente_core')]
import organizer as o
import instalar

class OrganizerTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.files=self.root/'files';self.files.mkdir()
        (self.files/'sub').mkdir()
        self.photo=self.files/'foto verão.png'
        Image.new('RGBA',(2200,1100),(255,0,0,0)).save(self.photo)
        self.doc=self.files/'sub'/'relatório.pdf';self.doc.write_text('test')
        self.hidden=self.files/'.outro.png';self.hidden.write_bytes(b'')
        self.link=self.files/'link.png';self.link.symlink_to(self.photo)
        self.patch=patch.dict(os.environ,XDG_DATA_HOME=str(self.root/'data'))
        self.patch.start();self.addCleanup(self.patch.stop)
        self.db=o.connect();self.addCleanup(self.db.close)

    def rule(self,**kwargs):
        return dict(name='Minhas fotos',root=str(self.files),kind='Todos',pattern='',tag='',days=0,recursive=True,**{})|kwargs

    def test_tags_add_remove_and_multi(self):
        paths=[str(self.photo),str(self.doc)]
        self.assertEqual(o.edit_tags(self.db,paths,'Trabalho',True)['ok'],2)
        o.edit_tags(self.db,paths,'Azul',True)
        o.edit_tags(self.db,paths,'azul',True)
        self.assertEqual(o.tags_for(self.db,paths[0]),['Azul','Trabalho'])
        self.assertEqual(set(o.tagged_results(self.db,'Trabalho')['paths']),set(paths))
        o.edit_tags(self.db,[paths[0]],'Trabalho',False)
        self.assertEqual(o.tags_for(self.db,paths[0]),['Azul'])
        self.assertEqual(o.tagged_results(self.db,'Trabalho')['paths'],[paths[1]])

    def test_stale_and_symlink(self):
        p=str(self.photo)
        o.edit_tags(self.db,[p],'Azul',True)
        self.photo.rename(self.files/'movida.png')
        Image.new('RGB',(10,10)).save(self.photo)
        self.assertEqual(o.tags_for(self.db,p),[])
        self.assertEqual(o.tagged_results(self.db,'Azul')['stale'],1)
        self.assertEqual(o.edit_tags(self.db,[str(self.link)],'Azul',True)['ok'],0)

    def test_folders_saved_edited_deleted(self):
        o.save_collection(self.db,self.rule(kind='Imagens'))
        self.assertEqual(o.list_collections(self.db)[0]['name'],'Minhas fotos')
        with self.assertRaises(ValueError):o.save_collection(self.db,self.rule())
        updated=o.save_collection(self.db,self.rule(name='PDFs',kind='Documentos'),'Minhas fotos')
        self.assertEqual(o.list_collections(self.db)[0]['name'],'PDFs')
        self.assertEqual(o.scan(self.db,updated)['paths'],[str(self.doc)])
        # Removal affects only rule, not files.
        o.dispatch(dict(action='delete',name='PDFs'))
        self.assertFalse(o.list_collections(self.db));self.assertTrue(self.doc.exists())

    def test_scan_type_filter_name_date_and_tag(self):
        self.assertEqual(o.scan(self.db,self.rule(kind='Imagens'))['paths'],[str(self.photo)])
        self.assertEqual(o.scan(self.db,self.rule(kind='Documentos',recursive=False))['paths'],[])
        self.assertEqual(o.scan(self.db,self.rule(pattern='VERÃO'))['paths'],[str(self.photo)])
        os.utime(self.photo,(time.time()-14*86400,)*2)
        self.assertEqual(o.scan(self.db,self.rule(kind='Imagens',days=7))['paths'],[])
        o.edit_tags(self.db,[str(self.doc)],'Azul',True)
        self.assertEqual(o.scan(self.db,self.rule(tag='Azul'))['paths'],[str(self.doc)])
        self.assertEqual(o.scan(self.db,self.rule(kind='Pastas'))['paths'],[str(self.files/'sub')])

    def test_scan_bounded(self):
        with patch.object(o,'MAX_SCAN',1):
            self.assertTrue(o.scan(self.db,self.rule())['limited'])

    def test_conversion_original_untouched_and_collision(self):
        digest=hashlib.sha256(self.photo.read_bytes()).hexdigest()
        first=Path(o.convert_image(str(self.photo),'resize'))
        again=Path(o.convert_image(str(self.photo),'resize'))
        self.assertNotEqual(first,again)
        with Image.open(first) as img:
            self.assertEqual(img.size,(1920,960));self.assertEqual(img.getpixel((0,0)),(255,255,255))
        rotated=Path(o.convert_image(str(self.photo),'rotate'))
        with Image.open(rotated) as img:self.assertEqual(img.size,(1100,2200))
        with Image.open(o.convert_image(str(self.photo),'png')) as img:self.assertEqual(img.mode,'RGBA')
        self.assertEqual(hashlib.sha256(self.photo.read_bytes()).hexdigest(),digest)
        self.assertFalse(list(self.files.glob('.lente-*')))

    def test_worker_cli(self):
        p=subprocess.run(['/usr/bin/python3','-B',str(ROOT/'lente_core/organizer.py')],
                         input=json.dumps(dict(action='scan',collection=self.rule(kind='Imagens'))),
                         capture_output=True,text=True,timeout=20,check=True)
        self.assertEqual(json.loads(p.stdout)['result']['paths'],[str(self.photo)])

    def test_upgrade_from_14_without_overwriting_other_files(self):
        dest=self.root/'extension';dest.mkdir();(dest/'lente_core').mkdir()
        (dest/'unrelated.py').write_text('X=1')
        old={}
        for name in instalar.OLD_FILES:
            p=dest/name;p.write_text('old '+name);old[name]=instalar.digest(p)
        mark=dest/instalar.MARK;mark.write_text(json.dumps(old))
        with patch.object(instalar,'DEST',dest),patch.object(instalar,'verify'):
            (dest/'lente_core/organizer.py').write_text('unrelated')
            with self.assertRaises(RuntimeError):instalar.upgrade()
            self.assertEqual((dest/'lente.py').read_text(),'old lente.py')
            (dest/'lente_core/organizer.py').unlink()
            instalar.upgrade()
            self.assertIn('lente_core/organizer.py',json.loads(mark.read_text()))
            self.assertEqual((dest/'lente.py').read_bytes(),(ROOT/'lente.py').read_bytes())
            instalar.uninstall()
        self.assertEqual([p.name for p in dest.iterdir()],['unrelated.py'])
        self.assertTrue(o.db_path().exists())

    def test_upgrade_adopts_known_untracked_organizers(self):
        dest=self.root/'partial';dest.mkdir();(dest/'lente_core').mkdir()
        old={}
        for name in instalar.OLD_FILES:
            p=dest/name;p.write_text('old '+name);old[name]=instalar.digest(p)
        for name in set(instalar.FILES)-set(instalar.OLD_FILES):
            (dest/name).write_bytes((ROOT/name).read_bytes())
        mark=dest/instalar.MARK;mark.write_text(json.dumps(old))
        with patch.object(instalar,'DEST',dest),patch.object(instalar,'verify'):
            instalar.upgrade()
        self.assertEqual(set(json.loads(mark.read_text())),set(instalar.FILES))
        for name in instalar.FILES:
            self.assertEqual((dest/name).read_bytes(),(ROOT/name).read_bytes())

    def test_partial_upgrade_rollback_restores_untracked_files(self):
        dest=self.root/'partial-failure';dest.mkdir();(dest/'lente_core').mkdir()
        old={}
        for name in instalar.OLD_FILES:
            p=dest/name;p.write_text('old '+name);old[name]=instalar.digest(p)
        for name in set(instalar.FILES)-set(instalar.OLD_FILES):
            (dest/name).write_bytes((ROOT/name).read_bytes())
        mark=dest/instalar.MARK;mark.write_text(json.dumps(old))
        before={n:(dest/n).read_bytes() for n in instalar.FILES+[instalar.MARK]}
        real_replace=instalar.os.replace
        def fail_once(src,dst):
            if Path(dst)==mark and 'new' in Path(src).parts:
                raise OSError('simulated manifest write failure')
            return real_replace(src,dst)
        with patch.object(instalar,'DEST',dest),patch.object(instalar,'verify'),patch.object(instalar.os,'replace',side_effect=fail_once):
            with self.assertRaises(OSError):instalar.upgrade()
        self.assertEqual({n:(dest/n).read_bytes() for n in before},before)

    def test_upgrade_from_15_keeps_catalogue_and_other_extensions(self):
        dest=self.root/'extension15';dest.mkdir();(dest/'lente_core').mkdir()
        other=dest/'other.py';other.write_text('X=1')
        old={}
        for name in instalar.FILES:
            path=dest/name;path.write_text('old 1.5 '+name);old[name]=instalar.digest(path)
        mark=dest/instalar.MARK;mark.write_text(json.dumps(old))
        o.edit_tags(self.db,[str(self.photo)],'Vermelho',True)
        o.save_collection(self.db,self.rule(kind='Imagens'))
        with patch.object(instalar,'DEST',dest),patch.object(instalar,'verify'):
            instalar.upgrade()
            self.assertEqual(set(json.loads(mark.read_text())),set(instalar.FILES))
            self.assertEqual((dest/'lente_core/organizer_ui.py').read_bytes(),
                             (ROOT/'lente_core/organizer_ui.py').read_bytes())
        self.assertEqual(other.read_text(),'X=1')
        self.assertEqual(o.tags_for(self.db,str(self.photo)),['Vermelho'])
        self.assertEqual(o.list_collections(self.db)[0]['name'],'Minhas fotos')

    def test_worker_tag_roundtrip_for_inline_editor(self):
        p=str(self.photo)
        def call(req):
            proc=subprocess.run(['/usr/bin/python3','-B',str(ROOT/'lente_core/organizer.py')],
                input=json.dumps(req),capture_output=True,text=True,timeout=10,check=True)
            return json.loads(proc.stdout)['result']
        self.assertEqual(call(dict(action='edit_tags',paths=[p],tag='Azul',add=True))['ok'],1)
        self.assertEqual(call(dict(action='tags',paths=[p]))['items'],[['Azul']])
        self.assertEqual(call(dict(action='tagged',tag='Azul'))['paths'],[p])
        call(dict(action='edit_tags',paths=[p],tag='Azul',add=False))
        self.assertEqual(call(dict(action='tags',paths=[p]))['items'],[[]])

if __name__=='__main__':unittest.main()
