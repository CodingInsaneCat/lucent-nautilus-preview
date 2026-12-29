#!/usr/bin/python3
"""Instalação por usuário. Só copia a extensão, não reinicia o Nautilus."""
from pathlib import Path
import ctypes
import hashlib
import json
import os
import shutil
import sys
import tempfile

SOURCE=Path(__file__).resolve().parent
DEST=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')/'nautilus-python/extensions'
OLD_FILES=['lente_core/worker.py','lente_core/engine.py','lente_core/panel.css','lente.py']
FILES=OLD_FILES+['lente_core/organizer.py','lente_core/organizer_ui.py']
MARK='lente_core/lente-manifest.json'
# Known compatibility hashes for files that older manifests may omit.
LEGACY_EXTRA_HASHES={
    'lente_core/organizer.py':{
        '5d0961231ef9e76c0eda58593d21f898b3ccc8c68955f368dc0c0ad745b608ea',
    },
    'lente_core/organizer_ui.py':{
        '915851a8e2dc57770777ac01c7ea35b8e0b71c2442ff19709d7fd55a32c49c9d',
        '06499537462050cc5b7e807e177bb1dd5e41df921e5977504ec3711f5e351616',
    },
}

def check(ok,error):
    if not ok:raise RuntimeError(error)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def verify():
    import gi
    for module,version in [('Gtk','4.0'),('Nautilus','4.1'),('Adw','1')]:
        gi.require_version(module,version)
    from gi.repository import Gtk,Nautilus,Adw
    from PIL import Image
    check(Gtk.get_minor_version()>=12 and Adw.get_minor_version()>=5,'É necessário GTK 4.12 e libadwaita 1.5 ou mais recentes.')
    check(Path('/usr/lib/x86_64-linux-gnu/nautilus/extensions-4/libnautilus-python.so').is_file() or
          any(Path('/usr/lib').glob('*/nautilus/extensions-4/libnautilus-python.so')),
          'Falta a ponte python3-nautilus.')
    for name in FILES:
        file=SOURCE/name
        check(file.is_file() and not file.is_symlink(),'Pacote incompleto: '+name)
        if name.endswith('.py'):compile(file.read_bytes(),str(file),'exec')
    errors=[]
    css=Gtk.CssProvider()
    css.connect('parsing-error',lambda p,s,e:errors.append(str(e)))
    css.load_from_path(str(SOURCE/'lente_core/panel.css'))
    check(not errors,'Falha no CSS: '+str(errors))
    for command in ('ffmpeg','ffprobe','heif-thumbnailer','heif-info','pdfinfo','pdftoppm'):
        if not os.access('/usr/bin/'+command,os.X_OK):
            print('Componente opcional ausente:',command)
    try:
        lib=ctypes.CDLL('libheif.so.1')
        has_decoder=lib.heif_have_decoder_for_format
        has_decoder.argtypes=[ctypes.c_int]
        has_decoder.restype=ctypes.c_int
        print('Leitor HEIC nativo:', 'codec HEVC disponível' if has_decoder(1)
              else 'codec HEVC indisponível; será tentado o leitor alternativo')
    except (OSError,AttributeError):
        print('Leitor HEIC nativo indisponível; será tentado o leitor alternativo.')
    print('Dependências básicas e sintaxe verificadas. A janela não foi aberta.')

def install():
    verify()
    DEST.mkdir(mode=0o700,parents=True,exist_ok=True)
    for name in ['lente_core','lente.py']:
        p=DEST/name
        check(not p.exists() and not p.is_symlink(),'Destino já ocupado: '+str(p)+' · nada sobrescrito.')
    with tempfile.TemporaryDirectory(prefix='.lente-',dir=DEST) as d:
        tmp=Path(d)
        (tmp/'lente_core').mkdir()
        for name in FILES:shutil.copyfile(SOURCE/name,tmp/name)
        (tmp/MARK).write_text(json.dumps({name:digest(tmp/name) for name in FILES}))
        (tmp/'lente_core').rename(DEST/'lente_core')
        try:os.link(tmp/'lente.py',DEST/'lente.py')
        except Exception:
            (DEST/'lente_core').rename(tmp/'lente_core')
            raise
    print('Lucent instalado em',DEST)
    print('Após concluir transferências, execute nautilus -q e abra Arquivos novamente. Atalho Alt+P.')

def upgrade():
    if not (DEST/MARK).exists():
        install()
        return
    verify()
    check(not (DEST/'lente_core').is_symlink() and not (DEST/MARK).is_symlink(),
          'A pasta do Lucent precisa ser local.')
    old=json.loads((DEST/MARK).read_text())
    check(set(old) in (set(OLD_FILES),set(FILES)),'Manifesto de versão desconhecida.')
    existing=set(old)
    for name in FILES:
        f=DEST/name
        if name in old:
            check(f.is_file() and not f.is_symlink() and digest(f)==old[name],
                  'Arquivo local alterado: '+name+'. Nada foi sobrescrito.')
        elif f.exists() or f.is_symlink():
            # Adopt only an exact, known Lente file. Arbitrary files and
            # symlinks still abort before any changes have been made.
            check(f.is_file() and not f.is_symlink(),
                  'Novo destino já ocupado: '+name+' · tipo de arquivo não permitido.')
            known=LEGACY_EXTRA_HASHES.get(name,set()) | {digest(SOURCE/name)}
            check(digest(f) in known,
                  'Novo destino já ocupado: '+name+' · SHA-256 não reconhecido. Nada foi sobrescrito.')
            existing.add(name)
            print('Arquivo de versão anterior reconhecido:',name)
    with tempfile.TemporaryDirectory(prefix='.lente-update-',dir=DEST) as d:
        tmp=Path(d)
        for folder in ('prev','new'):
            (tmp/folder/'lente_core').mkdir(parents=True)
        for name in [n for n in FILES if n in existing]+[MARK]:
            shutil.copyfile(DEST/name,tmp/'prev'/name)
        for name in FILES:
            shutil.copyfile(SOURCE/name,tmp/'new'/name)
        (tmp/'new'/MARK).write_text(json.dumps({name:digest(tmp/'new'/name) for name in FILES}))
        changed=[]
        try:
            for name in FILES+[MARK]:
                os.replace(tmp/'new'/name,DEST/name)
                changed.append(name)
        except BaseException:
            for name in reversed(changed):
                if (tmp/'prev'/name).exists():os.replace(tmp/'prev'/name,DEST/name)
                else:(DEST/name).unlink(missing_ok=True)
            raise
    print('Lucent 1.9.0 atualizado. As preferências foram mantidas.')
    print('Termine as transferências e execute nautilus -q. Abra Arquivos outra vez.')

def uninstall():
    manifest=DEST/MARK
    check(not (DEST/'lente_core').is_symlink() and manifest.is_file() and not manifest.is_symlink(),'Instalação do Lucent não encontrada.')
    known=json.loads(manifest.read_text())
    check(set(known) in (set(OLD_FILES),set(FILES)),'Manifesto de versão desconhecida.')
    for file in known:
        p=DEST/file
        check(not p.is_symlink() and (not p.exists() or (p.is_file() and digest(p)==known[file])),
              'Arquivo alterado. Faça uma cópia e confira antes de remover: '+str(p))
    for file in reversed(list(known)):
        (DEST/file).unlink(missing_ok=True)
    manifest.unlink()
    for folder in [DEST/'lente_core/__pycache__',DEST/'__pycache__']:
        if not folder.is_dir() or folder.is_symlink():continue
        for name in (['lente'] if folder.parent==DEST else ['engine','worker','organizer','organizer_ui']):
            for pyc in folder.glob(name+'.cpython-*.pyc'):
                if pyc.is_file() and not pyc.is_symlink():pyc.unlink()
    core=DEST/'lente_core'
    for folder in (core/'__pycache__',core):
        if not folder.is_symlink() and folder.is_dir() and not any(folder.iterdir()):folder.rmdir()
    print('Lucent removido. As preferências e o catálogo de etiquetas e coleções foram mantidos.')
    print('Após concluir transferências, execute nautilus -q e abra Arquivos novamente.')

if __name__=='__main__':
    os.umask(0o077)
    try:
        check(os.geteuid()!=0,'Execute como seu usuário, sem sudo.')
        commands={'verificar':verify,'instalar':install,'atualizar':upgrade,'remover':uninstall}
        check(len(sys.argv)==2 and sys.argv[1] in commands,'Uso: /usr/bin/python3 instalar.py verificar|instalar|atualizar|remover')
        commands[sys.argv[1]]()
    except Exception as e:
        sys.exit('Lucent • '+str(e))
