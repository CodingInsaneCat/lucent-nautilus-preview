"""Regressão do menu de arquivo sem precisar de uma sessão GTK/Nautilus."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]


class MenuTests(unittest.TestCase):
    def test_context_only_offers_preview(self):
        source=ast.parse((ROOT/'lente.py').read_text())
        provider=next(n for n in source.body if isinstance(n,ast.ClassDef) and n.name=='LenteProvider')
        method=next(n for n in provider.body if isinstance(n,ast.FunctionDef) and n.name=='get_file_items')
        # Execute the actual method with fake Nautilus/Gio dependencies.
        # No clipboard, local file access, or GTK session is required.
        win=object()
        panel=Mock()
        added=Mock()
        app=object()
        namespace={
            'PANELS':{win:panel},
            'Nautilus':SimpleNamespace(FileInfo=SimpleNamespace(get_location=lambda f:f)),
            'Gio':SimpleNamespace(Application=SimpleNamespace(get_default=lambda:app)),
            'added':added,
        }
        exec(compile(ast.Module(body=[method],type_ignores=[]),str(ROOT/'lente.py'),'exec'),namespace)
        menu=namespace['get_file_items']
        provider=SimpleNamespace(context=lambda:win,item=lambda *args:args)
        for files in [['/tmp/photo.jpg'],['remote://video.mov'],['a','b'],list(range(129))]:
            items=menu(provider,files)
            self.assertEqual(len(items),1)
            self.assertEqual(items[0][:2],('preview','Mostrar na prévia'))
            items[0][2]()
            panel.manual.assert_called_with(files[:128],len(files))
        self.assertEqual(menu(provider,[]),[])
        namespace['PANELS'].clear()
        self.assertEqual(menu(provider,['a']),[])
        added.assert_called_once_with(app,win)
        provider.context=lambda:None
        self.assertEqual(menu(provider,['a']),[])

    def test_background_menu_has_no_smart_folders(self):
        source=ast.parse((ROOT/'lente.py').read_text())
        provider=next(n for n in source.body if isinstance(n,ast.ClassDef) and n.name=='LenteProvider')
        method=next(n for n in provider.body if isinstance(n,ast.FunctionDef) and n.name=='get_background_items')
        namespace={}
        exec(compile(ast.Module(body=[method],type_ignores=[]),str(ROOT/'lente.py'),'exec'),namespace)
        self.assertEqual(namespace['get_background_items'](None,None),[])
