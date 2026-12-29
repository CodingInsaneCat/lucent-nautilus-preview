"""Lucent 1.9.0. O loop do Nautilus entrega os resultados diretamente via GIO."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
import importlib.util
import io
import html
import re
import itertools
import json
import os
from pathlib import Path
import sys
import time

from gi.repository import Gio, GLib

WORKER=Path(__file__).resolve().with_name('worker.py')
spec=importlib.util.spec_from_file_location('lente_formats',WORKER)
formats=importlib.util.module_from_spec(spec)
spec.loader.exec_module(formats)
CACHE=OrderedDict()
# At most two PNG decodes can be in progress; no unbounded task queue.
THUMB_SLOTS=BoundedSemaphore(2)
THUMB_POOL=ThreadPoolExecutor(max_workers=2,thread_name_prefix="lente-thumb")
# Separate bounded source highlighting; never competes for HEIC/image workers.
CODE_SLOTS=BoundedSemaphore(1)
CODE_POOL=ThreadPoolExecutor(max_workers=1,thread_name_prefix="lente-code")
MAX_BYTES=36*1024*1024
TIMEOUT=8
HEIF_DEADLINE=15
HEIF_QUICK_MS=3000
MEDIA=formats.IMAGE | formats.VIDEO | formats.AUDIO | {'pdf','zip'}
VISUAL=formats.IMAGE | formats.VIDEO | {'pdf'}
ATTRS=('standard::type,standard::is-symlink,standard::size,unix::device,unix::inode,'
       'time::modified,time::modified-nsec,time::changed,time::changed-nsec')
NOFOLLOW=Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS
P=GLib.PRIORITY_DEFAULT
NUMBERS=itertools.count(1)
DEBUG=os.environ.get('LENTE_DEBUG')=='1'

# Preview occupies up to 47% of the split area. GTK allocations are
# logical pixels, so the same ratio works at fractional HiDPI scales.
PANEL_MAX_PERCENT=47
PANEL_MIN_WIDTH=230
PANEL_DEFAULT_WIDTH=320
PANEL_SAVED_MAX=8192

def clamp_panel_position(span,position,gtk_min=0,gtk_max=None):
    """Clamp the split without violating GTK's child minimum allocations."""
    span=max(0,int(span))
    high=max(0,min(span,span if gtk_max is None else int(gtk_max)))
    low=max(0,min(high,int(gtk_min)))
    # Integer ceil: the preview never takes more than 47% of space
    # (except when GTK needs the minimum width to avoid clipping).
    left=(span*(100-PANEL_MAX_PERCENT)+99)//100
    low=min(high,max(low,left))
    return max(low,min(high,int(position)))

def preferred_panel_position(span,width,gtk_min=0,gtk_max=None):
    return clamp_panel_position(span,span-max(PANEL_MIN_WIDTH,int(width)),gtk_min,gtk_max)

PREVIEW_MAX_W=460
PREVIEW_MAX_H=405

def preview_size(w,h,available_width,available_height=PREVIEW_MAX_H):
    """Fit the preview into bounded logical pixels, never crop or letterbox."""
    scale=min(max(1,available_width)/w,PREVIEW_MAX_W/w,
              max(1,available_height)/h,PREVIEW_MAX_H/h)
    return max(1,round(w*scale)),max(1,round(h*scale))

def resolution_label(size):
    if not size or len(size)!=2:return ''
    w,h=size
    if not (w>0 and h>0):return ''
    long,short=max(w,h),min(w,h)
    if long>=7680 and short>=4320:return '8K'
    if long>=3840 and short>=2160:return '4K'
    if short in (144,240,360,480,540,720,1080,1440,2160,4320):return f'{short}p'
    return f'{w} × {h}'

# Known source formats; no filename heuristics that import or execute files.
_SOURCE_TYPES={
    'rs':('Rust','rust'), 'py':('Python','python'), 'pyw':('Python','python'),
    'js':('JavaScript','javascript'), 'mjs':('JavaScript','javascript'), 'cjs':('JavaScript','javascript'),
    'jsx':('JavaScript / JSX','jsx'), 'ts':('TypeScript','typescript'), 'tsx':('TypeScript / TSX','tsx'),
    'c':('C','c'), 'h':('C / C++','c'), 'cpp':('C++','cpp'), 'cxx':('C++','cpp'),
    'cc':('C++','cpp'), 'hpp':('C++','cpp'), 'hh':('C++','cpp'), 'hxx':('C++','cpp'),
    'cs':('C#','csharp'), 'java':('Java','java'), 'kt':('Kotlin','kotlin'), 'kts':('Kotlin','kotlin'),
    'go':('Go','go'), 'swift':('Swift','swift'), 'rb':('Ruby','ruby'), 'php':('PHP','php'),
    'lua':('Lua','lua'), 'dart':('Dart','dart'), 'zig':('Zig','zig'), 'r':('R','r'),
    'sh':('Shell','bash'), 'bash':('Bash','bash'), 'zsh':('Zsh','bash'), 'fish':('Fish','fish'),
    'ps1':('PowerShell','powershell'), 'sql':('SQL','sql'), 'json':('JSON','json'),
    'jsonc':('JSON com comentários','json'), 'xml':('XML','xml'), 'svg':('SVG','xml'),
    'html':('HTML','html'), 'htm':('HTML','html'), 'css':('CSS','css'), 'scss':('SCSS','scss'),
    'yaml':('YAML','yaml'), 'yml':('YAML','yaml'), 'toml':('TOML','toml'),
    'ini':('INI','ini'), 'conf':('Configuração','ini'), 'cfg':('Configuração','ini'),
    'properties':('Properties','properties'), 'env':('Variáveis de ambiente','bash'),
    'md':('Markdown','markdown'), 'rst':('reStructuredText','rst'),
    'dockerfile':('Dockerfile','docker'), 'cmake':('CMake','cmake'), 'mk':('Makefile','make'),
    'nix':('Nix','nix'), 'vue':('Vue','vue'), 'svelte':('Svelte','html'),
}
_SOURCE_NAMES={
    'dockerfile':('Dockerfile','docker'), 'containerfile':('Containerfile','docker'),
    'makefile':('Makefile','make'), 'gnumakefile':('Makefile','make'),
    'cmakelists.txt':('CMake','cmake'), 'meson.build':('Meson','meson'),
    '.bashrc':('Bash','bash'), '.zshrc':('Zsh','bash'), '.env':('Variáveis de ambiente','bash'),
}
_COMMON_WORDS=set('if else elif elsif then fi for foreach while do done until switch case default break continue return yield try catch except finally throw raise new delete import from export as in is not and or true false null nil none None True False NULL const let var function def class struct enum interface extends implements public private protected static final void int float double long short char bool boolean string package include use mod pub fn mut impl trait match loop self Self super crate where async await move unsafe ref type macro_rules extern union dyn val fun object override init guard defer select insert update delete create table drop alter join on into values limit order group by having distinct where not and or null true false begin end'.split())
_LANGUAGE_WORDS={
    'rust':set('as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while'.split()),
    'python':set('and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return True try while with yield match case'.split()),
    'javascript':set('async await break case catch class const continue debugger default delete do else export extends false finally for function if import in instanceof let new null of return static super switch this throw true try typeof var void while with yield'.split()),
    'typescript':set('abstract any as asserts async await boolean class const declare enum export extends function implements import infer interface is keyof let namespace never new number object private protected public readonly return string type typeof undefined unknown void'.split())|_COMMON_WORDS,
    'json':{'true','false','null'},
    'yaml':{'true','false','null','yes','no','on','off'},
    'toml':{'true','false'},
    'sql':set('select from where join inner left right outer full on as insert into values update set delete create table drop alter index distinct group by order asc desc having limit offset union all null not and or true false case when then else end count sum avg begin commit rollback with over partition returning'.split()),
}
_TYPE_WORDS=set('bool boolean byte char short int long float double string str usize isize u8 u16 u32 u64 u128 i8 i16 i32 i64 i128 f32 f64 void number object any never unknown'.split())

def source_language(path):
    name=Path(path).name.lower()
    if name in _SOURCE_NAMES:return _SOURCE_NAMES[name]
    if name.startswith('.env.'):return _SOURCE_NAMES['.env']
    return _SOURCE_TYPES.get(Path(name).suffix.lstrip('.'))

def display_date(value):
    """PT-BR abbreviated months, independent of process or OS locale."""
    match=re.fullmatch(r'(\d{2})/(\d{2})/(\d{4})\s+(\d{2}:\d{2})',str(value))
    if not match:return str(value)
    day,month,year,hour=match.groups()
    months=('jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez')
    if not 1<=int(month)<=12:return str(value)
    return f'{day} {months[int(month)-1]} {year} · {hour}'

def identity_description(name,meta):
    """UI subtitle using existing metadata only; never scan a folder's size."""
    kind=meta.get('kind','file')
    rows=dict(meta.get('rows',[]))
    if kind=='folder':
        count=rows.get('Itens visíveis')
        if count is None:return 'Pasta'
        return f'{count} '+('item' if str(count)=='1' else 'itens')
    lang=source_language(name) if kind=='text' else None
    what=lang[0] if lang else {'photo':'Imagem','video':'Vídeo','audio':'Áudio',
        'pdf':'Documento PDF','archive':'Arquivo compactado','text':'Documento de texto',
        'file':'Arquivo'}.get(kind,'Arquivo')
    codec=meta.get('video_codec') if kind=='video' else meta.get('audio_codec') if kind=='audio' else None
    if codec:what+=' '+codec
    size=rows.get('Tamanho')
    return what+(' · '+str(size) if size is not None else '')

def _add_span(out,kind,value):
    if not value:return
    if out and out[-1][0]==kind:
        out[-1]=(kind,out[-1][1]+value)
    else:out.append((kind,value))

def _basic_spans(text,alias):
    """Bounded lexical fallback; comments/strings take precedence over words."""
    words=_LANGUAGE_WORDS.get(alias,_COMMON_WORDS)
    if alias in ('jsx',):words=_LANGUAGE_WORDS['javascript']
    if alias in ('tsx',):words=_LANGUAGE_WORDS['typescript']
    comments=[]
    if alias in ('python','ruby','bash','fish','yaml','toml','docker','make','cmake','meson','nix','r','powershell','ini','properties'):
        comments.append(r'\#[^\n]*')
    if alias in ('sql','lua'):comments.append(r'--[^\n]*')
    if alias in ('html','xml','vue','markdown'):comments.append(r'<!--(?s:.*?)(?:-->|\Z)')
    if alias in ('rust','c','cpp','csharp','java','go','swift','kotlin','dart','zig','javascript','typescript','jsx','tsx','php','sql','css','scss','json'):
        comments.append(r'/\*(?s:.*?)(?:\*/|\Z)')
    if alias in ('rust','c','cpp','csharp','java','go','swift','kotlin','dart','zig','javascript','typescript','jsx','tsx','php','json'):
        comments.append(r'//[^\n]*')
    pattern=[]
    if comments:pattern.append('(?P<comment>'+'|'.join(comments)+')')
    pattern.append(r'(?P<string>"""(?s:.*?)(?:"""|\Z)|\x27\x27\x27(?s:.*?)(?:\x27\x27\x27|\Z)|"(?:\\.|[^"\\\n])*"?|\x27(?:\\.|[^\x27\\\n])*\x27|`(?:\\.|[^`\\])*`?)')
    pattern.append(r'(?P<number>\b(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?))')
    pattern.append(r'(?P<word>[^\W\d]\w*)')
    pattern.append(r'(?P<operator>[+*/%=!<>|&^~?:-]+)')
    matcher=re.compile('|'.join(pattern))
    out=[];pos=0
    for m in matcher.finditer(text):
        _add_span(out,'plain',text[pos:m.start()])
        kind=m.lastgroup
        value=m.group()
        if kind=='word':
            word=value.lower() if alias in ('sql','yaml') else value
            kind=('type' if alias not in ('json','yaml','toml') and word in _TYPE_WORDS else
                'keyword' if word in words else
                'type' if alias not in ('json','yaml','toml','ini','bash','sql','markdown') and value[0].isupper() else 'plain')
        _add_span(out,kind,value);pos=m.end()
    _add_span(out,'plain',text[pos:])
    return out

def highlight_source(text,alias,prefer_pygments=True):
    """Token categories, not executable markup. Pygments is optional."""
    if prefer_pygments:
        try:
            from pygments.lexers import get_lexer_by_name
            from pygments.token import Token
            lexer=get_lexer_by_name(alias)
            out=[]
            for _,token,value in lexer.get_tokens_unprocessed(text):
                if token in Token.Comment:kind='comment'
                elif token in Token.Keyword.Type:kind='type'
                elif token in Token.Keyword:kind='keyword'
                elif token in Token.Literal.String:kind='string'
                elif token in Token.Literal.Number:kind='number'
                elif token in Token.Name.Class or token in Token.Name.Builtin:kind='type'
                elif token in Token.Name.Function:kind='function'
                elif token in Token.Name.Tag:kind='keyword'
                elif token in Token.Name and value and value[0].isupper():kind='type'
                elif token in Token.Operator:kind='operator'
                else:kind='plain'
                _add_span(out,kind,value)
            if ''.join(v for _,v in out)==text:return out
        except Exception:
            pass
    return _basic_spans(text,alias)

CODE_PALETTES={
    True:{'keyword':'#D4A9EF','type':'#8ABCF0','function':'#9DC7EC','string':'#AACBA0',
          'number':'#D6C39D','comment':'#94949B','operator':'#B9BAC1'},
    False:{'keyword':'#70419B','type':'#245B91','function':'#225A85','string':'#386641',
           'number':'#805D20','comment':'#62666C','operator':'#50535B'},
}

def code_markup(spans,dark=False,high_contrast=False):
    """Escape the actual source, never treat it as Pango markup."""
    colors={} if high_contrast else CODE_PALETTES[bool(dark)]
    pieces=[]
    for kind,value in spans:
        value=html.escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','�',value),quote=False)
        color=colors.get(kind)
        pieces.append(f'<span foreground="{color}">{value}</span>' if color else value)
    return ''.join(pieces)

def invalidate(path):
    if path:
        for key in list(CACHE):
            if key[0]==path:CACHE.pop(key,None)

def cache_value(key,value):
    # A changed file must not occupy the cache twice. Other PDF pages
    # of the same unchanged file remain available.
    for old in list(CACHE):
        if old[0]==key[0] and old[2:]!=key[2:]:CACHE.pop(old,None)
    CACHE[key]=value
    CACHE.move_to_end(key)
    def cost(entry):
        meta,buf=entry
        # Account for the bounded source text and its token objects as well
        # as the image buffer; images retain their existing shared byte cost.
        return (buf.get_size() if buf else 0)+len(meta.get('text',''))*4+len(meta.get('code_spans',[]))*96
    while len(CACHE)>28 or sum(cost(entry) for entry in CACHE.values())>MAX_BYTES:
        CACHE.popitem(last=False)

class FileWatch:
    """One local selected file. Watch its parent for atomic replacements."""
    def __init__(self,path,callback,debounce=220):
        if not path or not os.path.isabs(path):raise ValueError('Caminho inválido')
        self.path=path
        self.file=Gio.File.new_for_path(path)
        self.callback=callback
        self.debounce=debounce
        self.timer=0
        parent=self.file.get_parent()
        flags=Gio.FileMonitorFlags.WATCH_MOVES
        self.monitor=parent.monitor_directory(flags,None) if parent else self.file.monitor_file(flags,None)
        self.handler=self.monitor.connect('changed',self.changed)

    def changed(self,monitor,file,other,event):
        if self.callback is None:return
        if not (file and file.equal(self.file) or other and other.equal(self.file)):return
        events=(Gio.FileMonitorEvent.CHANGED,Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,Gio.FileMonitorEvent.DELETED,
                Gio.FileMonitorEvent.CREATED,Gio.FileMonitorEvent.MOVED,Gio.FileMonitorEvent.RENAMED,
                Gio.FileMonitorEvent.MOVED_IN,Gio.FileMonitorEvent.MOVED_OUT)
        if event not in events:return
        invalidate(self.path)
        if self.timer:GLib.source_remove(self.timer)
        self.timer=GLib.timeout_add(self.debounce,self.fire)

    def fire(self):
        self.timer=0
        invalidate(self.path)
        if self.callback is not None:self.callback()
        return GLib.SOURCE_REMOVE

    def close(self):
        self.callback=None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer=0
        if self.monitor is not None:
            self.monitor.disconnect(self.handler)
            self.monitor.cancel()
            self.monitor=None

def decode_thumbnail(data):
    from PIL import Image
    with Image.open(io.BytesIO(data),formats=['PNG']) as im:
        if not (0<im.width<=1024 and 0<im.height<=1024):return None
        return list(im.size),im.convert('RGBA').tobytes()

def trace(msg):
    if DEBUG:
        try:print('Lucent 1.9.0',msg,file=sys.stderr,flush=True)
        except (OSError,ValueError):pass

class Failure(Exception):
    def __init__(self,code,message):
        self.code=code
        self.message=message
        super().__init__(message)

def describe(error):
    if isinstance(error,Failure):return error
    if isinstance(error,TimeoutError):return Failure('L03','Tempo de leitura excedido. Selecione o arquivo novamente.')
    if isinstance(error,GLib.Error):
        if error.matches(Gio.io_error_quark(),Gio.IOErrorEnum.PERMISSION_DENIED):
            return Failure('L01','Sem permissão para ler este item.')
        if error.matches(Gio.io_error_quark(),Gio.IOErrorEnum.NOT_FOUND):
            return Failure('L02','O item foi movido ou removido.')
        return Failure('L04','Erro de leitura do sistema (GIO '+str(error.code)+').')
    return Failure('L05','Erro interno do leitor ('+type(error).__name__+').')

def unpack(out):
    # Keep pixels in GBytes, sharing the GIO buffer with GTK.
    try:
        header,sep,_=GLib.Bytes.new_from_bytes(out,0,min(out.get_size(),262144)).get_data().partition(b'\n')
        if not sep:raise ValueError()
        info=json.loads(header)
        w,h=info.get('wh',[0,0])
        n=out.get_size()-len(header)-1
        if not (0<=w<=1120 and 0<=h<=1120 and w*h*4==n):raise ValueError()
        return info,GLib.Bytes.new_from_bytes(out,len(header)+1,n) if n else None
    except (TypeError,AttributeError,ValueError,IndexError):
        raise Failure('L14','O leitor enviou uma imagem incompleta.') from None

def close_stream(stream):
    def closed(s,res):
        try:s.close_finish(res)
        except GLib.Error:pass
    stream.close_async(P,None,closed)

def folder_icon(info,file):
    """Use the real themed GIcon and Nautilus' optional local custom icon."""
    custom=info.get_attribute_string('metadata::custom-icon')
    if custom:
        try:
            if '://' in custom:
                icon_file=Gio.File.new_for_uri(custom)
            elif os.path.isabs(custom):
                icon_file=Gio.File.new_for_path(custom)
            else:
                icon_file=file.resolve_relative_path(custom)
            if icon_file.is_native():
                return Gio.FileIcon.new(icon_file)
        except (TypeError,ValueError,GLib.Error):
            pass
    return info.get_icon() or Gio.ThemedIcon.new('folder')

class Request:
    """One selection, one GLib deadline. All state lives on the main context."""
    def __init__(self,done,partial=None):
        self.done=done
        self.partial=partial
        self.cancelled=Gio.Cancellable()
        self.timer=0
        self.proc=None
        self.thumb=None
        self.thumb_pending=False
        self.pending_value=None
        self.thumb_timer=0
        self.thumb_future=None
        self.code_future=None
        self.thumb_launch_timer=0
        self.reuse_video_thumbnail=False
        self.worker_started=False
        self.heif_timer=0
        self.heif_stage=None
        self.heif_preview=None
        self.key=None
        self.base=None
        self.number=next(NUMBERS)
        self.t0=time.monotonic()

    def log(self,event):
        trace(f'#{self.number} {event} {(time.monotonic()-self.t0)*1000:.1f}ms')

    def cancel(self):
        if self.done is None:return
        self.log('cancelada')
        self.stop()

    def stop(self):
        self.done=self.partial=None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer=0
        if self.thumb_timer:
            GLib.source_remove(self.thumb_timer)
            self.thumb_timer=0
        self.pending_value=None
        if self.heif_timer:
            GLib.source_remove(self.heif_timer)
            self.heif_timer=0
        self.heif_preview=None
        if self.thumb_launch_timer:
            GLib.source_remove(self.thumb_launch_timer)
            self.thumb_launch_timer=0
        if self.thumb_future is not None:
            self.thumb_future.cancel()
            self.thumb_future=None
        if self.code_future is not None:
            self.code_future.cancel()
            self.code_future=None
        self.cancelled.cancel()
        self.thumb=None
        self.thumb_pending=False
        if self.proc:
            self.proc.force_exit()
            self.proc=None

    def finish(self,value):
        cb=self.done
        if cb is None:return
        if isinstance(value,tuple) and isinstance(value[0],dict):
            meta,raw=value
            kind=meta['kind']
            # Keep the first embedded image if the upgrade fails or is worse.
            if self.heif_preview:
                early,early_raw=self.heif_preview
                if not raw or max(early['wh'])>max(meta.get('wh',[0,0])):
                    diagnostic=meta.get('note')
                    rows=dict(early['rows'])
                    rows.update(dict(meta.get('rows',[])))
                    raw=early_raw
                    meta=dict(early,rows=list(rows.items()),reduced=True,
                              note='Prévia em resolução reduzida')
                    if diagnostic:meta['diagnostic']=diagnostic
            # A fast decoder failure must not cancel the concurrent cache read.
            # Give the local thumbnail a brief chance to arrive.
            if self.thumb_pending and self.timer and (not raw or
                    (kind=='photo' and max(meta.get('wh',[0,0]))<1024)):
                self.pending_value=value
                if not self.thumb_timer:
                    self.thumb_timer=GLib.timeout_add(350,self.thumbnail_wait_expired)
                return
            cacheable=(not meta.get('note') or bool(raw and meta.get('reduced'))
                       or (kind=='text' and meta.get('note')=='Trecho inicial do arquivo.'))
            if self.thumb and (not raw or (kind=='photo' and
                    max(self.thumb[0]['wh'])>max(meta.get('wh',[0,0])))):
                note=meta.get('note','')
                meta=dict(meta,wh=self.thumb[0]['wh'])
                if kind=='photo':
                    # The user has a real image to inspect; preserve it and
                    # don't repeatedly start the expensive failed conversion.
                    if note:self.log('decodificação: '+note)
                    meta['note']='Miniatura do GNOME · resolução reduzida'
                    if note and not meta.get('diagnostic'):meta['diagnostic']=note
                    cacheable=True
                elif kind=='video' and meta.get('thumbnail_reused'):
                    # The GNOME thumbnail already meets the reader's 960px
                    # frame limit. Preserve probed metadata and cache the pair.
                    cacheable=True
                else:
                    meta['note']='Miniatura do GNOME'+(' · '+note if note else '')
                    cacheable=False
                raw=self.thumb[1]
            value=meta,raw
            if self.key and cacheable:
                cache_value(self.key,value)
            if meta.get('diagnostic') and raw:self.log('diagnóstico '+meta['diagnostic'])
            self.log('pronta '+kind+(' com aviso' if meta.get('note') else ''))
        else:self.log('concluída')
        self.stop()
        cb(value)

    def thumbnail_wait_expired(self):
        self.thumb_timer=0
        self.thumbnail_finished()
        return GLib.SOURCE_REMOVE

    def thumbnail_finished(self):
        self.thumb_pending=False
        if self.reuse_video_thumbnail and not self.worker_started and self.done is not None:
            if self.thumb_launch_timer:
                GLib.source_remove(self.thumb_launch_timer)
                self.thumb_launch_timer=0
            try:self.read_worker(metadata_only=bool(self.thumb and max(self.thumb[0]['wh'])>=960))
            except Exception as exc:self.failure(exc)
        if self.thumb_timer:
            GLib.source_remove(self.thumb_timer)
            self.thumb_timer=0
        if self.pending_value is not None:
            value,self.pending_value=self.pending_value,None
            self.finish(value)

    def failure(self,error):
        problem=describe(error)
        self.log(problem.code)
        if self.base:
            self.finish((dict(self.base,note=problem.message+' ['+problem.code+']'),None))
        else:self.finish(problem)

    def expired(self):
        self.timer=0
        if self.pending_value is not None:self.thumbnail_finished()
        else:self.failure(TimeoutError())
        return False

    def guarded(self,handler,optional=False):
        def invoke(source,result):
            if self.done is None:return
            try:handler(source,result)
            except Exception as exc:
                if self.done is None:raise
                if optional:
                    self.log('sem miniatura')
                    self.thumbnail_finished()
                else:self.failure(exc)
        return invoke

    def start(self,path,page=1):
        if self.done is None:return
        self.path=path
        self.page=page
        self.ext=Path(path).suffix.lower().lstrip('.')
        self.file=Gio.File.new_for_path(path)
        deadline=HEIF_DEADLINE if self.ext in formats.HEIF else TIMEOUT
        self.timer=GLib.timeout_add(int(deadline*1000),self.expired)
        self.log('início')
        attrs=ATTRS+',standard::icon,metadata::custom-icon'
        if self.ext in VISUAL and page==1:attrs+=',thumbnail::path,thumbnail::is-valid'
        self.file.query_info_async(attrs,NOFOLLOW,P,self.cancelled,self.guarded(self.queried))

    def queried(self,f,res):
        i=f.query_info_finish(res)
        typ=i.get_file_type()
        self.log('atributos')
        date=['Modificação',formats.date(i.get_attribute_uint64('time::modified'))]
        if i.get_is_symlink() or typ==Gio.FileType.SYMBOLIC_LINK:
            self.finish((dict(kind='file',rows=[],note='Link simbólico. O destino não foi lido.'),None))
            return
        if typ==Gio.FileType.DIRECTORY:
            self.base=dict(kind='folder',rows=[date],icon=folder_icon(i,f))
            if self.partial:self.partial((dict(self.base,rows=list(self.base['rows'])),None))
            self.entries=[]
            self.examined=0
            f.enumerate_children_async('standard::name',NOFOLLOW,P,self.cancelled,self.guarded(self.listed))
            return
        if typ!=Gio.FileType.REGULAR:
            self.finish((dict(kind='file',rows=[],note='Arquivo especial. Prévia desativada.'),None))
            return
        self.key=(self.path,self.page,i.get_size(),*(i.get_attribute_as_string(k) for k in
            ('unix::device','unix::inode','time::modified','time::modified-nsec','time::changed','time::changed-nsec')))
        if self.key in CACHE:
            self.log('cache')
            self.finish(CACHE[self.key])
            return
        ext=self.ext
        self.base=dict(kind='file',rows=[['Tamanho',formats.fmt(i.get_size())],date])
        if not i.get_size():
            self.finish((dict(self.base,note='Arquivo vazio.'),None))
        elif ext in MEDIA:
            self.base['kind']=('photo' if ext in formats.IMAGE else 'video' if ext in formats.VIDEO
                               else 'audio' if ext in formats.AUDIO else 'pdf' if ext=='pdf' else 'archive')
            if self.page==1 and ext in VISUAL and i.get_attribute_boolean('thumbnail::is-valid'):
                name=i.get_attribute_byte_string('thumbnail::path')
                if name:
                    path=Path(name)
                    root=Path(GLib.get_user_cache_dir())/'thumbnails'
                    if path.parent.parent==root and path.parent.name in ('normal','large','x-large','xx-large') and path.suffix=='.png':
                        self.thumb_pending=True
                        self.reuse_video_thumbnail=ext in formats.VIDEO and path.parent.name=='xx-large'
                        thumb=Gio.File.new_for_path(name)
                        thumb.query_info_async('standard::type,standard::size',NOFOLLOW,P,self.cancelled,
                                               self.guarded(self.thumbnail_info,True))
            if self.reuse_video_thumbnail:
                # Give an already valid high-resolution cached frame at most
                # 120ms to arrive. Otherwise launch the normal decoder.
                self.thumb_launch_timer=GLib.timeout_add(120,self.launch_video_worker)
            else:self.read_worker()
        elif ext in formats.TEXT or source_language(self.path) or not ext or Gio.content_type_guess(self.path,None)[0].startswith('text/'):
            self.read_bytes(f,32769,self.text)
        else:self.finish((dict(self.base,note='Sem prévia para este formato.'),None))

    def listed(self,f,res):
        self.more(f.enumerate_children_finish(res))

    def more(self,it):
        it.next_files_async(512,P,self.cancelled,self.guarded(self.names))

    def names(self,it,res):
        batch=it.next_files_finish(res)
        self.examined+=len(batch)
        for item in batch:
            name=item.get_name()
            if name and not name.startswith('.'):self.entries.append(name)
            if len(self.entries)>=formats.MAX_ITEMS:break
        limit=len(self.entries)>=formats.MAX_ITEMS or self.examined>=2048
        if batch and not limit:
            self.more(it)
            return
        close_stream(it)
        self.base['rows'].insert(0,['Itens visíveis',str(len(self.entries))+(' ou mais' if limit else '')])
        self.base['list']=sorted(self.entries,key=str.casefold)[:12]
        self.finish((self.base,None))

    def read_bytes(self,f,limit,deliver,optional=False):
        def error(exc):
            if self.done is None:return
            if optional:
                self.log('sem miniatura')
                self.thumbnail_finished()
            else:self.failure(exc)
        def opened(source,res):
            try:stream=source.read_finish(res)
            except Exception as exc:
                error(exc);return
            if self.done is None:
                close_stream(stream);return
            try:stream.read_bytes_async(limit,P,self.cancelled,read)
            except Exception as exc:
                close_stream(stream);error(exc)
        def read(stream,res):
            try:data=stream.read_bytes_finish(res).get_data() or b''
            except Exception as exc:
                error(exc);return
            finally:close_stream(stream)
            if self.done is not None:
                try:deliver(data)
                except Exception as exc:error(exc)
        f.read_async(P,self.cancelled,opened)

    def text(self,data):
        if b'\0' in data:
            self.finish((dict(self.base,note='Sem prévia para este formato.'),None))
            return
        lines=data[:32768].decode('utf-8-sig','replace').splitlines()
        self.base.update(kind='text',text='\n'.join(s[:500] for s in lines[:220]))
        if len(data)>32768 or len(lines)>220 or any(len(s)>500 for s in lines):
            self.base['note']='Trecho inicial do arquivo.'
        lang=source_language(self.path)
        if not lang:
            self.finish((self.base,None))
            return
        self.base['language']=lang[0]
        text=self.base['text']
        # At most one optional lexer job, no backlog if selection changes
        # rapidly. The fast, built-in lexer is always available.
        if not CODE_SLOTS.acquire(blocking=False):
            self.base['code_spans']=highlight_source(text,lang[1],False)
            self.finish((self.base,None))
            return
        try:future=CODE_POOL.submit(highlight_source,text,lang[1])
        except Exception:
            CODE_SLOTS.release()
            self.base['code_spans']=highlight_source(text,lang[1],False)
            self.finish((self.base,None))
            return
        self.code_future=future
        def decoded(f):
            CODE_SLOTS.release()
            if not self.cancelled.is_cancelled():GLib.idle_add(self.code_decoded,f,priority=P)
        future.add_done_callback(decoded)

    def code_decoded(self,future):
        if self.done is None:return GLib.SOURCE_REMOVE
        self.code_future=None
        try:self.base['code_spans']=future.result()
        except Exception:self.base['code_spans']=[('plain',self.base['text'])]
        self.finish((self.base,None))
        return GLib.SOURCE_REMOVE

    def thumbnail_info(self,f,res):
        i=f.query_info_finish(res)
        if i.get_file_type()==Gio.FileType.REGULAR and 0<i.get_size()<=8*1024*1024:
            self.read_bytes(f,i.get_size(),self.thumbnail,True)
        else:self.thumbnail_finished()

    def thumbnail(self,data):
        # PNG decoding and pixel conversion no longer run on Nautilus' GTK
        # main context. A full pool means skip the optional cached thumbnail,
        # not block the selection or enqueue an unlimited backlog.
        if not THUMB_SLOTS.acquire(blocking=False):
            self.thumbnail_finished()
            return
        try:future=THUMB_POOL.submit(decode_thumbnail,data)
        except Exception:
            THUMB_SLOTS.release()
            self.thumbnail_finished()
            return
        self.thumb_future=future
        def decoded(f):
            THUMB_SLOTS.release()
            if self.cancelled.is_cancelled():return
            GLib.idle_add(self.thumbnail_decoded,f,priority=P)
        future.add_done_callback(decoded)

    def thumbnail_decoded(self,future):
        if self.done is None or not self.thumb_pending:return GLib.SOURCE_REMOVE
        self.thumb_future=None
        try:result=future.result()
        except Exception:result=None
        if result:
            size,pixels=result
            raw=GLib.Bytes.new(pixels)
            self.thumb=(dict(self.base,wh=size),raw)
            self.log('miniatura')
            if self.partial and (not self.heif_preview or
                    max(size)>max(self.heif_preview[0]['wh'])):
                self.partial(self.thumb)
        self.thumbnail_finished()
        return GLib.SOURCE_REMOVE

    def launch_video_worker(self):
        self.thumb_launch_timer=0
        if self.done is not None and not self.worker_started:
            try:self.read_worker()
            except Exception as exc:self.failure(exc)
        return GLib.SOURCE_REMOVE

    def read_worker(self,metadata_only=False):
        if self.worker_started:return
        self.worker_started=True
        if self.ext in ('heic','heif'):
            self.heif_stage='quick'
        self.spawn_worker(metadata_only=metadata_only)
        if self.heif_stage=='quick':
            self.heif_timer=GLib.timeout_add(HEIF_QUICK_MS,self.quick_expired)

    def quick_expired(self):
        self.heif_timer=0
        if self.done is not None and self.heif_stage=='quick':
            self.log('HEIC primeira etapa excedida')
            if self.proc:
                self.proc.force_exit()
                self.proc=None
            self.start_quality(False)
        return GLib.SOURCE_REMOVE

    def start_quality(self,prefer_cli):
        if self.done is None:return
        if self.heif_timer:
            GLib.source_remove(self.heif_timer)
            self.heif_timer=0
        self.heif_stage='quality'
        try:self.spawn_worker(prefer_cli=prefer_cli)
        except Exception as exc:self.failure(exc)

    def spawn_worker(self,metadata_only=False,prefer_cli=False):
        flags=Gio.SubprocessFlags.STDIN_PIPE|Gio.SubprocessFlags.STDOUT_PIPE|Gio.SubprocessFlags.STDERR_SILENCE
        launcher=Gio.SubprocessLauncher.new(flags)
        launcher.set_cwd('/')
        launcher.set_environ(['LC_ALL=C.UTF-8','PATH=/usr/bin:/bin','OMP_NUM_THREADS=1',
                              'OPENBLAS_NUM_THREADS=1','HOME=/nonexistent'])
        try:self.proc=launcher.spawnv(['/usr/bin/python3','-I','-B',str(WORKER)])
        except GLib.Error as err:
            raise Failure('L10','Não foi possível iniciar o leitor (GIO '+str(err.code)+').') from None
        self.log('leitor')
        req=GLib.Bytes.new(json.dumps(dict(path=self.path,page=self.page,metadata_only=metadata_only,heif_stage=self.heif_stage,prefer_cli=prefer_cli)).encode('ascii'))
        self.proc.communicate_async(req,self.cancelled,self.guarded(self.received))

    def received(self,proc,res):
        # A killed first-stage process may report completion after the
        # quality worker starts. It must not overwrite the new request.
        if proc!=self.proc:return
        quick=self.heif_stage=='quick'
        try:
            ok,out,_=proc.communicate_finish(res)
        except GLib.Error as exc:
            self.proc=None
            if quick:
                self.start_quality(False)
                return
            raise Failure('L11','Falha de comunicação com o leitor (GIO '+str(exc.code)+').') from None
        self.proc=None
        if quick:
            if self.heif_timer:
                GLib.source_remove(self.heif_timer)
                self.heif_timer=0
            if not ok or not proc.get_successful():
                self.start_quality(False)
                return
            try:meta,raw=unpack(out)
            except Failure:
                self.start_quality(False)
                return
            if raw:
                self.log('HEIC primeira imagem '+str(meta.get('heif_source','')))
                if not meta.get('reduced'):
                    self.finish((meta,raw))
                    return
                self.heif_preview=(meta,raw)
                if self.partial and (not self.thumb or max(meta['wh'])>=max(self.thumb[0]['wh'])):
                    visible=dict(meta)
                    visible.pop('note',None)
                    self.partial((visible,raw))
            self.start_quality(meta.get('heif_source')=='thumbnailer')
            return
        if not ok or not proc.get_successful():
            if proc.get_if_signaled():raise Failure('L12','O sistema encerrou o leitor (sinal '+str(proc.get_term_sig())+').')
            raise Failure('L13','O leitor encerrou com código '+str(proc.get_exit_status())+'.')
        self.finish(unpack(out))

    def batch(self,items):
        self.timer=GLib.timeout_add(4000,self.expired)
        queue=iter(items)
        collected=[]
        def step():
            if self.done is None:return
            item=next(queue,None)
            if item is None:
                self.finish((sum(collected),len(collected)))
                return
            def ready(f,res):
                try:
                    info=f.query_info_finish(res)
                    if info.get_file_type()==Gio.FileType.REGULAR:collected.append(info.get_size())
                except GLib.Error:pass
                step()
            Gio.File.new_for_path(item).query_info_async('standard::type,standard::size',NOFOLLOW,P,self.cancelled,self.guarded(ready))
        step()
