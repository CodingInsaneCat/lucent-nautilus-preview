"""Organização local da Lente. Executado fora do processo do Nautilus."""
import json
import os
from pathlib import Path
import resource
import sqlite3
import stat
import sys
import tempfile
import time
import warnings

COLORS = {'Vermelho':'#df5353','Laranja':'#e68b32','Amarelo':'#d5ac32','Verde':'#36a567',
          'Azul':'#3584e4','Roxo':'#9141ac','Cinza':'#92969d'}
TYPES = {
    'Imagens': set('jpg jpeg png webp bmp tif tiff gif heic heif avif ico svg'.split()),
    'Vídeos': set('mp4 mov mkv avi webm m4v mpg mpeg'.split()),
    'Áudio': set('mp3 wav flac m4a ogg opus aac'.split()),
    'Documentos': set('pdf txt md doc docx odt xls xlsx ods ppt pptx odp csv rtf'.split()),
    'Compactados': set('zip rar 7z tar gz bz2 xz'.split()),
}
IMAGE_INPUT = set('jpg jpeg png webp bmp tif tiff avif'.split())
OPERATIONS = {'jpeg':'JPEG','png':'PNG','resize':'JPEG','rotate':'PNG'}
MAX_SCAN = 30000
MAX_RESULTS = 150
MAX_SECONDS = 8
MAX_ITEMS = 128
MAX_TAGS = 24

def db_path():
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')/'lente-nautilus'/'organizer.sqlite3'

def connect():
    path = db_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink(): raise ValueError('O banco de organização não pode ser um link.')
    db = sqlite3.connect(path, timeout=3)
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript("""
    CREATE TABLE IF NOT EXISTS tagged(path TEXT, dev TEXT, ino TEXT, tag TEXT NOT NULL COLLATE NOCASE,
      PRIMARY KEY(path,tag));
    CREATE TABLE IF NOT EXISTS collections(name TEXT PRIMARY KEY COLLATE NOCASE, root TEXT NOT NULL,
      kind TEXT NOT NULL, pattern TEXT NOT NULL, tag TEXT NOT NULL, days INTEGER NOT NULL,
      recursive INTEGER NOT NULL);
    """)
    return db

def local_path(path):
    if not isinstance(path,str) or not os.path.isabs(path) or '\x00' in path:
        raise ValueError('Escolha um caminho local absoluto.')
    path = os.path.normpath(path)
    if path.startswith(('/proc/','/sys/','/dev/','/run/')) or path in ('/proc','/sys','/dev','/run'):
        raise ValueError('Este local especial não é suportado.')
    return path

def identity(path):
    s=os.lstat(local_path(path))
    if not (stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)):
        raise ValueError('Somente arquivos e pastas locais, sem links simbólicos.')
    return str(s.st_dev),str(s.st_ino)

def clean_tag(tag):
    t=str(tag).strip()
    if not t or len(t)>40 or any(ord(c)<32 or ord(c)==127 for c in t):
        raise ValueError('Etiqueta inválida (1 a 40 caracteres).')
    return t

def tags_for(db,path):
    try: dev,ino=identity(path)
    except (OSError,ValueError): return []
    return [r[0] for r in db.execute('SELECT tag FROM tagged WHERE path=? AND dev=? AND ino=? ORDER BY tag COLLATE NOCASE',(path,dev,ino))]

def edit_tags(db,paths,tag,add):
    tag=clean_tag(tag)
    ok,failed=0,[]
    with db:
        for raw in paths[:MAX_ITEMS]:
            try:
                p=local_path(raw)
                dev,ino=identity(p)
                db.execute('DELETE FROM tagged WHERE path=? AND (dev<>? OR ino<>?)',(p,dev,ino))
                if add:
                    existing=tags_for(db,p)
                    if len(existing)>=MAX_TAGS and tag.casefold() not in {t.casefold() for t in existing}:
                        raise ValueError('Limite de etiquetas atingido.')
                    db.execute('INSERT OR IGNORE INTO tagged VALUES (?,?,?,?)',(p,dev,ino,tag))
                else: db.execute('DELETE FROM tagged WHERE path=? AND tag=?',(p,tag))
                ok+=1
            except (OSError,ValueError) as exc: failed.append(f'{os.path.basename(raw)}: {exc}')
    return {'ok':ok,'failed':failed}

def collection(raw):
    name=str(raw.get('name','')).strip()
    if not name or len(name)>60: raise ValueError('Informe um nome de até 60 caracteres.')
    root=local_path(raw.get('root',''))
    if not stat.S_ISDIR(os.lstat(root).st_mode): raise ValueError('Escolha uma pasta real.')
    kind=raw.get('kind','Todos')
    if kind not in ('Todos','Pastas',*TYPES): raise ValueError('Tipo inválido.')
    pattern=str(raw.get('pattern','')).strip()[:120]
    tag=str(raw.get('tag','')).strip()
    if tag: tag=clean_tag(tag)
    days=int(raw.get('days',0))
    if not 0<=days<=3650: raise ValueError('Dias deve estar entre 0 e 3650.')
    return dict(name=name,root=root,kind=kind,pattern=pattern,tag=tag,days=days,recursive=bool(raw.get('recursive',True)))

def save_collection(db,raw,previous=None):
    c=collection(raw)
    with db:
        # Renaming must never silently overwrite another saved collection.
        exists=db.execute('SELECT name FROM collections WHERE name=?',(c['name'],)).fetchone()
        if exists and (not previous or exists[0].casefold()!=previous.casefold()):
            raise ValueError('Já existe uma coleção com esse nome.')
        if previous: db.execute('DELETE FROM collections WHERE name=?',(previous,))
        db.execute('INSERT INTO collections VALUES (?,?,?,?,?,?,?)',tuple(c.values()))
    return c

def list_collections(db):
    keys=('name','root','kind','pattern','tag','days','recursive')
    return [dict(zip(keys,r)) for r in db.execute('SELECT * FROM collections ORDER BY name COLLATE NOCASE')]

def tagged_results(db,tag):
    rows=[]
    more=False
    stale=0
    for path,dev,ino in db.execute('SELECT path,dev,ino FROM tagged WHERE tag=? ORDER BY path',(clean_tag(tag),)):
        try:
            if identity(path)!=(dev,ino): raise ValueError()
        except (OSError,ValueError):
            stale+=1;continue
        if len(rows)>=MAX_RESULTS: more=True;break
        rows.append(path)
    return dict(paths=rows,limited=more,stale=stale,skipped=0)

def scan(db,raw):
    c=collection(raw)
    root=c['root']
    rootdev=os.lstat(root).st_dev
    deadline=time.monotonic()+MAX_SECONDS
    cutoff=time.time()-86400*c['days'] if c['days'] else None
    pattern=c['pattern'].casefold()
    tagged={}
    if c['tag']:
        tagged={p:(d,i) for p,d,i in db.execute('SELECT path,dev,ino FROM tagged WHERE tag=?',(c['tag'],))}
    queue=[root]; rows=[]; count=skipped=0; limited=False
    while queue:
        if count>=MAX_SCAN or time.monotonic()>=deadline or len(rows)>=MAX_RESULTS:
            limited=True;break
        parent=queue.pop()
        try:
            with os.scandir(parent) as entries:
                for e in entries:
                    if count>=MAX_SCAN or time.monotonic()>=deadline or len(rows)>=MAX_RESULTS:
                        limited=True;break
                    count+=1
                    if e.name.startswith('.'):continue
                    try:
                        s=e.stat(follow_symlinks=False)
                        if s.st_dev!=rootdev:continue
                        folder=stat.S_ISDIR(s.st_mode)
                        if not folder and not stat.S_ISREG(s.st_mode):continue
                        p=e.path
                        if folder and c['recursive']:queue.append(p)
                        suffix=Path(e.name).suffix.lower().lstrip('.')
                        if c['kind']=='Pastas' and not folder:continue
                        if c['kind'] in TYPES and (folder or suffix not in TYPES[c['kind']]):continue
                        if pattern and pattern not in e.name.casefold():continue
                        if cutoff and s.st_mtime<cutoff:continue
                        if c['tag'] and tagged.get(p)!=(str(s.st_dev),str(s.st_ino)):continue
                        rows.append(p)
                    except OSError:skipped+=1
        except OSError:skipped+=1
        if limited:break
    return dict(paths=sorted(rows,key=str.casefold),limited=limited,skipped=skipped,examined=count,stale=0)

def convert_image(path,operation):
    from PIL import Image, ImageOps
    if operation not in OPERATIONS:raise ValueError('Ação inválida.')
    path=Path(local_path(path))
    if path.suffix.lower().lstrip('.') not in IMAGE_INPUT:raise ValueError('Formato não suportado.')
    # O_NOFOLLOW and fstat prevent selecting a FIFO/device or symlink as input.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as fp:
        if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode):raise ValueError('Arquivo regular necessário.')
        Image.MAX_IMAGE_PIXELS=40_000_000
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with Image.open(fp,formats=['JPEG','PNG','WEBP','BMP','TIFF','AVIF']) as source:
                if getattr(source,'n_frames',1)!=1:raise ValueError('Imagens animadas ou multipágina não são convertidas.')
                image=ImageOps.exif_transpose(source)
                if operation=='resize':image.thumbnail((1920,1920),Image.Resampling.LANCZOS)
                if operation=='rotate':image=image.transpose(Image.Transpose.ROTATE_270)
                fmt=OPERATIONS[operation]
                rgba=image.convert('RGBA')
                if fmt=='JPEG':
                    base=Image.new('RGB',rgba.size,'white')
                    base.paste(rgba,mask=rgba.getchannel('A'))
                    image=base
                else:image=rgba
                # Re-encoded copies intentionally do not carry EXIF/GPS or other metadata.
                image.info.clear()
                ext='.jpg' if fmt=='JPEG' else '.png'
                suffix={'jpeg':'-convertida','png':'-convertida','resize':'-1920','rotate':'-90graus'}[operation]
                tmp=None
                try:
                    with tempfile.NamedTemporaryFile(prefix='.lente-',suffix=ext,dir=path.parent,delete=False) as out:
                        tmp=Path(out.name)
                        image.save(out,format=fmt,**({'quality':92} if fmt=='JPEG' else {}))
                    for i in range(1000):
                        dest=path.with_name(path.stem+suffix+(f'-{i}' if i else '')+ext)
                        try:
                            os.link(tmp,dest)
                            return str(dest)
                        except FileExistsError:continue
                    raise ValueError('Não foi possível criar um nome exclusivo.')
                finally:
                    if tmp:tmp.unlink(missing_ok=True)

def dispatch(req):
    action=req['action']
    if action=='convert':
        paths=req['paths'][:20]; out=[]; failed=[]
        for p in paths:
            try:out.append(convert_image(p,req['operation']))
            except Exception as e:failed.append(f'{os.path.basename(p)}: {e}')
        return dict(paths=out,failed=failed)
    with connect() as db:
        if action=='preview_tags':return tags_for(db,local_path(req['path']))
        if action=='tags':
            paths=[local_path(p) for p in req['paths'][:MAX_ITEMS]]
            return {'items':[tags_for(db,p) for p in paths],
                    'known':[r[0] for r in db.execute('SELECT DISTINCT tag FROM tagged ORDER BY tag COLLATE NOCASE')]}
        if action=='edit_tags':return edit_tags(db,req['paths'],req['tag'],req['add'])
        if action=='collections':
            return {'collections':list_collections(db),'tags':[r[0] for r in db.execute('SELECT DISTINCT tag FROM tagged ORDER BY tag COLLATE NOCASE')]}
        if action=='save':return save_collection(db,req['collection'],req.get('previous'))
        if action=='delete':
            db.execute('DELETE FROM collections WHERE name=?',(req['name'],));return {}
        if action=='scan':return scan(db,req['collection'])
        if action=='tagged':return tagged_results(db,req['tag'])
        raise ValueError('Ação desconhecida.')

if __name__=='__main__':
    os.umask(0o077)
    # Bounding resources independently of the Nautilus main process.
    resource.setrlimit(resource.RLIMIT_AS,(1024*1024*1024,1024*1024*1024))
    resource.setrlimit(resource.RLIMIT_CPU,(35,40))
    try: result={'result':dispatch(json.load(sys.stdin))}
    except Exception as e: result={'error':str(e)}
    print(json.dumps(result,ensure_ascii=True))
