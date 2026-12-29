"""Lente • leitor separado do Nautilus. Entrada JSON, saída JSON + pixels RGBA."""
import datetime
import ctypes
import signal
import io
import json
import math
import os
import re
import resource
import stat
import subprocess
import sys
import time
from pathlib import Path

IMAGE = set('jpg jpeg jfif png webp bmp gif avif tif tiff ico heic heif jpe'.split())
VIDEO = set('mp4 m4v mov mkv webm avi mpg mpeg ogv m2ts mts 3gp'.split())
AUDIO = set('mp3 wav m4a ogg oga opus flac aac wma'.split())
TEXT = set('txt md log py js ts jsx tsx csv json xml yaml yml toml ini conf sh css html rs java go c cpp h sql rb srt vtt rst cfg kotlin kt dart ipynb properties dockerfile env'.split())
# No streaming, manifest, concat, device or network demuxers.
FORMATS = 'mov,matroska,webm,avi,mpeg,mpegts,ogg,mp3,wav,flac,aac,asf'
MAX_ITEMS = 512
SIDE = 1120
HEIF = {'heic','heif','avif'}
HEIF_TIMEOUT = 12

def fmt(n):
    for unit in ['B', 'KB', 'MB', 'GB', 'TB', 'PB']:
        if n < 1000 or unit == 'PB':
            return (f'{n:.0f}' if n >= 100 or unit == 'B' else f'{n:.1f}').replace('.', ',')+' '+unit
        n /= 1000

def date(n):
    return datetime.datetime.fromtimestamp(n).strftime('%d/%m/%Y  %H:%M')

def hms(t):
    t = max(0, int(t))
    return (f'{t//3600}:' if t >= 3600 else '') + f'{t//60%60:02d}:{t%60:02d}'

# A cancelled worker must not leave a HEIC/FFmpeg/Poppler process running.
# This Linux worker runs independently from GTK and launches children itself.
def call(name, args, timeout=4, pass_fds=()):
    parent=os.getpid()
    libc=ctypes.CDLL(None,use_errno=True)
    def child_setup():
        # PR_SET_PDEATHSIG: terminate the decoder if GIO cancels the worker.
        if libc.prctl(1,signal.SIGKILL,0,0,0)!=0 or os.getppid()!=parent:
            os._exit(125)
    return subprocess.run(['/usr/bin/'+name, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout, check=True, pass_fds=pass_fds,
                          preexec_fn=child_setup,
                          env={'PATH':'/usr/bin:/bin','LC_ALL':'C.UTF-8','HOME':'/nonexistent',
                               'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}).stdout


def pixels(im, meta):
    from PIL import Image
    im.thumbnail((SIDE,SIDE), Image.Resampling.LANCZOS, reducing_gap=2)
    meta['wh'] = list(im.size)
    return im.convert('RGBA').tobytes()

class HeifError(ctypes.Structure):
    _fields_=[('code',ctypes.c_int),('subcode',ctypes.c_int),('message',ctypes.c_char_p)]

class NativeHeif:
    """Stable libheif C API. Instantiated only inside the disposable worker."""
    def __init__(self):
        self.lib=ctypes.CDLL('libheif.so.1')
        ptr=ctypes.c_void_p
        integer=ctypes.c_int
        ref=ctypes.POINTER(ptr)
        def bind(name,ret,*args):
            fn=getattr(self.lib,'heif_'+name)
            fn.restype=ret
            fn.argtypes=args
            return fn
        self.context_alloc=bind('context_alloc',ptr)
        self.context_free=bind('context_free',None,ptr)
        self.read=bind('context_read_from_file',HeifError,ptr,ctypes.c_char_p,ptr)
        self.primary=bind('context_get_primary_image_handle',HeifError,ptr,ref)
        self.width=bind('image_handle_get_width',integer,ptr)
        self.height=bind('image_handle_get_height',integer,ptr)
        self.count=bind('image_handle_get_number_of_thumbnails',integer,ptr)
        self.ids=bind('image_handle_get_list_of_thumbnail_IDs',integer,ptr,ctypes.POINTER(ctypes.c_uint32),integer)
        self.thumbnail=bind('image_handle_get_thumbnail',HeifError,ptr,ctypes.c_uint32,ref)
        self.release_handle=bind('image_handle_release',None,ptr)
        self.decode=bind('decode_image',HeifError,ptr,ref,integer,integer,ptr)
        self.release_image=bind('image_release',None,ptr)
        self.image_width=bind('image_get_width',integer,ptr,integer)
        self.image_height=bind('image_get_height',integer,ptr,integer)
        self.plane=bind('image_get_plane_readonly',ptr,ptr,integer,ctypes.POINTER(integer))
        try:self.threads=bind('context_set_max_decoding_threads',None,ptr,integer)
        except AttributeError:self.threads=None
        try:
            self.icc_size=bind('image_get_raw_color_profile_size',ctypes.c_size_t,ptr)
            self.icc_read=bind('image_get_raw_color_profile',HeifError,ptr,ptr)
        except AttributeError:self.icc_size=self.icc_read=None

    @staticmethod
    def checked(err):
        if err.code:raise ValueError('libheif error '+str(err.code)+':'+str(err.subcode))

    def dimensions(self,handle):
        return self.width(handle),self.height(handle)

    def frame(self,handle):
        from PIL import Image
        channel=10  # heif_channel_interleaved
        w,h=self.dimensions(handle)
        if min(w,h)<=0 or w*h>55_000_000:raise ValueError('Dimensões HEIF fora do limite')
        image=ctypes.c_void_p()
        try:
            # Colorspace RGB=1, interleaved RGBA=11. Let libheif apply irot/imir.
            self.checked(self.decode(handle,ctypes.byref(image),1,11,None))
            if not image:raise ValueError('HEIF sem imagem')
            w,h=self.image_width(image,channel),self.image_height(image,channel)
            stride=ctypes.c_int()
            address=self.plane(image,channel,ctypes.byref(stride))
            if min(w,h)<=0 or w*h>55_000_000 or not address or not w*4<=stride.value<=w*4+65536:
                raise ValueError('Plano HEIF inválido')
            size=stride.value*h
            if size>256*1024*1024:raise ValueError('Plano HEIF muito grande')
            # Map the decoder's plane while its owner is alive. Pillow performs one
            # high-quality downsample; no PNG encode/decode or full RGBA IPC.
            plane=(ctypes.c_ubyte*size).from_address(address)
            try:im=Image.frombuffer('RGBA',(w,h),plane,'raw','RGBA',stride.value,1)
            except (TypeError,ValueError,BufferError):
                im=Image.frombytes('RGBA',(w,h),ctypes.string_at(address,size),'raw','RGBA',stride.value,1)
            im.thumbnail((SIDE,SIDE),Image.Resampling.LANCZOS,reducing_gap=2)
            # Preserve embedded ICC colors when present. Invalid profiles are optional.
            if self.icc_size and self.icc_read:
                try:
                    length=self.icc_size(image)
                    if 0<length<=4*1024*1024:
                        from PIL import ImageCms
                        profile=ctypes.create_string_buffer(length)
                        self.checked(self.icc_read(image,profile))
                        im=ImageCms.profileToProfile(im,io.BytesIO(profile.raw),ImageCms.createProfile('sRGB'),outputMode='RGBA')
                except Exception:pass
            return list(im.size),im.tobytes()
        finally:
            if image:self.release_image(image)

    def preview(self,path,meta,thumbnail_only=False):
        ctx=self.context_alloc()
        if not ctx:raise MemoryError('libheif')
        main=ctypes.c_void_p()
        holders=[]
        try:
            if self.threads:self.threads(ctx,2)
            self.checked(self.read(ctx,os.fsencode(path),None))
            self.checked(self.primary(ctx,ctypes.byref(main)))
            w,h=self.dimensions(main)
            if w<=0 or h<=0 or w*h>55_000_000:raise ValueError('Dimensões HEIF fora do limite')
            # Any embedded photo must be large enough for a 460px preview at 2×.
            # Otherwise decode the primary and retain the small image only as fallback.
            best=None
            count=min(16,max(0,self.count(main)))
            if count:
                ids=(ctypes.c_uint32*count)()
                for i in range(max(0,min(count,self.ids(main,ids,count)))):
                    handle=ctypes.c_void_p()
                    try:
                        self.checked(self.thumbnail(main,ids[i],ctypes.byref(handle)))
                        if handle:holders.append(handle)
                    except ValueError:
                        if handle:self.release_handle(handle)
                holders.sort(key=lambda x:max(self.dimensions(x)),reverse=True)
                if holders:
                    try:
                        candidate=self.frame(holders[0])
                        tw,th=candidate[0]
                        if abs((tw/th)/(w/h)-1)<=.05:best=candidate
                    except (ValueError,OSError,MemoryError):pass
            threshold=min(1024,max(w,h))
            meta['rows'].append(['Dimensões',f'{w} × {h} px'])
            meta['heif_target']=threshold
            if thumbnail_only and best is None:return b''
            if not thumbnail_only and (best is None or max(best[0])<threshold):
                try:
                    primary=self.frame(main)
                    if best is None or max(primary[0])>max(best[0]):best=primary
                except (ValueError,OSError,MemoryError):
                    if best is None:raise
                    meta['diagnostic']='Não foi possível ampliar a miniatura incorporada.'
            if best is None:raise ValueError('HEIF sem pixels')
            meta['wh'],raw=best
            if max(meta['wh'])<threshold:
                meta['reduced']=True
                meta['note']='Prévia em resolução reduzida'
            return raw
        finally:
            for handle in holders:self.release_handle(handle)
            if main:self.release_handle(main)
            self.context_free(ctx)


def cli_heif_frame(path,meta,primary=False,timeout=4):
    """Thumbnailer route; do not delay first pixels for a full decode."""
    from PIL import Image
    fd=os.memfd_create('lente')
    try:
        args=(['-p'] if primary else [])+['-s',str(SIDE),path,'/proc/self/fd/'+str(fd)]
        call('heif-thumbnailer',args,timeout=timeout,pass_fds=(fd,))
        os.lseek(fd,0,0)
        with os.fdopen(os.dup(fd),'rb') as fp, Image.open(fp,formats=['PNG','JPEG']) as im:
            raw=pixels(im,meta)
    finally:os.close(fd)
    meta['heif_source']='thumbnailer'
    # Bounded and optional: metadata must not postpone a usable image.
    try:
        out=call('heif-info',[path],.35).decode('ascii','ignore')
        dims=re.search(r'^image: (\d+)x(\d+).*primary',out,re.M)
        if dims:
            w,h=map(int,dims.groups())
            meta['rows'].append(['Dimensões',f'{w} × {h} px'])
            meta['heif_target']=min(1024,max(w,h))
    except (OSError,subprocess.SubprocessError):pass
    if max(meta['wh'])<meta.get('heif_target',1024):
        meta['reduced']=True
        meta['note']='Prévia em resolução reduzida'
    return raw

def staged_heif(path,meta,stage,prefer_cli=False):
    # Prefer heif-thumbnailer. A quick pass never waits for a
    # second, full-size decode. The engine publishes its result first.
    def cli(primary=False):
        candidate={'rows':[]}
        raw=cli_heif_frame(path,candidate,primary,5 if primary else 2.2)
        meta['rows'].extend(candidate.pop('rows'))
        meta.update(candidate)
        return raw
    def native(thumb_only=False):
        candidate={'rows':[]}
        raw=NativeHeif().preview(path,candidate,thumbnail_only=thumb_only)
        meta['rows'].extend(candidate.pop('rows'))
        meta.update(candidate,heif_source='libheif')
        return raw
    recover=(OSError,AttributeError,ValueError,MemoryError,subprocess.SubprocessError)
    if stage=='quick':
        try:return cli()
        except recover:
            # No usable CLI result: try *only* an embedded native thumbnail.
            # If absent, let the quality stage decode the full image.
            try:return native(True)
            except recover:return b''
    if prefer_cli:
        try:return cli(True)
        except recover:return native()
    try:return native()
    except recover:return cli(True)

def photo(path, ext, meta):
    from PIL import Image, ImageOps
    Image.MAX_IMAGE_PIXELS = 55_000_000
    # Pillow can read AVIF natively on recent distros; HEIC/HEIF use libheif.
    if ext in HEIF:
        if ext=='avif':
            try:
                with Image.open(path,formats=['AVIF']) as im:
                    meta['rows'].append(['Dimensões',f'{im.width} × {im.height} px'])
                    return pixels(ImageOps.exif_transpose(im),meta)
            except (OSError,ValueError,KeyError):
                pass
        # Native decoder avoids the CLI and intermediate PNG. It is optional;
        # retain the old thumbnailer as a compatibility fallback.
        try:
            native_meta={'rows':[]}
            raw=NativeHeif().preview(path,native_meta)
            meta['rows'].extend(native_meta.pop('rows'))
            meta.update(native_meta)
            return raw
        except (OSError,AttributeError,ValueError,MemoryError):
            pass
        # Try an embedded thumbnail first. Only request the full primary
        # image if it is too small, and only within the same wall-time budget.
        deadline=time.monotonic()+HEIF_TIMEOUT
        def decode(primary=False):
            fd=os.memfd_create('lente')
            try:
                args=(['-p'] if primary else [])+['-s',str(SIDE),path,'/proc/self/fd/'+str(fd)]
                call('heif-thumbnailer',args,timeout=max(.1,deadline-time.monotonic()),pass_fds=(fd,))
                os.lseek(fd,0,0)
                with os.fdopen(os.dup(fd),'rb') as fp, Image.open(fp,formats=['PNG','JPEG']) as im:
                    candidate={}
                    return candidate,pixels(im,candidate)
            finally:
                os.close(fd)
        primary_attempted=False
        try:candidate,raw=decode()
        except (OSError,ValueError,subprocess.SubprocessError):
            # Some HEIC files expose no usable embedded thumbnail at all.
            primary_attempted=True
            candidate,raw=decode(True)
        if not primary_attempted and max(candidate['wh'])<800 and deadline-time.monotonic()>1:
            try:
                bigger,full=decode(True)
                if max(bigger['wh'])>max(candidate['wh']):
                    candidate,raw=bigger,full
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                # A usable embedded preview is better than a timeout error.
                if isinstance(exc,subprocess.TimeoutExpired):
                    meta['diagnostic']='O decodificador excedeu o tempo limite. [L21]'
                else:meta['diagnostic']='Não foi possível ampliar a miniatura incorporada.'
        meta.update(candidate)
        if max(meta['wh'])<800:
            meta['reduced']=True
        # Metadata is optional; do not make it a prerequisite for decoding.
        try:
            out=call('heif-info',[path],.8).decode('ascii','ignore')
            dims=re.search(r'^image: (\d+)x(\d+).*primary',out,re.M)
            if dims:
                meta['rows'].append(['Dimensões',f'{dims[1]} × {dims[2]} px'])
                if max(map(int,dims.groups()))<=max(meta['wh']):meta.pop('reduced',None)
        except (OSError,subprocess.SubprocessError):
            pass
        if meta.get('reduced'):meta['note']='Prévia em resolução reduzida'
        return raw
    with Image.open(path,formats=['JPEG','PNG','BMP','WEBP','TIFF','AVIF','GIF','ICO']) as im:
        if im.width*im.height > 92_000_000:
            raise ValueError('Imagem grande')
        dims=im.size
        try:
            ex=im.getexif()
            if ex.get(274) in (5,6,7,8):
                dims=dims[::-1]
            camera=str(ex.get(272,'')).strip()[:70]
            sub=ex.get_ifd(34665) if 34665 in ex else {}
            stamp=sub.get(36867,ex.get(306))
            if stamp:
                meta['rows'].append(['Captura',datetime.datetime.strptime(str(stamp).strip(),'%Y:%m:%d %H:%M:%S').strftime('%d/%m/%Y  %H:%M')])
            if camera:
                meta['rows'].append(['Câmera',camera])
            params=[]
            if sub.get(33437): params.append(f'ƒ/{float(sub[33437]):g}')
            if sub.get(34855): params.append(f'ISO {sub[34855]}')
            if sub.get(33434):
                e=float(sub[33434])
                params.append(f'1/{round(1/e)} s' if 0<e<1 else f'{e:g} s')
            if params: meta['rows'].append(['Exposição','  ·  '.join(params)])
        except Exception:
            pass
        meta['rows'].insert(0,['Dimensões',f'{dims[0]} × {dims[1]} px'])
        if im.format=='JPEG':
            im.draft('RGB',(SIDE,SIDE))
        im.thumbnail((SIDE,SIDE),Image.Resampling.LANCZOS,reducing_gap=2)
        return pixels(ImageOps.exif_transpose(im),meta)

def media(path,meta,metadata_only=False):
    args=['-v','error','-protocol_whitelist','file,pipe','-format_whitelist',FORMATS,
          '-probesize','4000000','-analyzeduration','2500000']
    info=json.loads(call('ffprobe',args+['-show_entries','stream=index,codec_type,codec_name,width,height,sample_rate:stream_disposition=attached_pic:stream_side_data=rotation:format=duration,format_name','-of','json',path]))
    streams=info.get('streams',[])
    video=next((s for s in streams if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    sound=next((s for s in streams if s.get('codec_type')=='audio'),None)
    if not video and not sound:
        raise ValueError('Sem mídia')
    meta['play']=True
    try:duration=float(info.get('format',{}).get('duration',0) or 0)
    except (ValueError,TypeError):duration=0
    if not math.isfinite(duration) or duration<0:duration=0
    if duration:
        meta['duration_label']=hms(duration)
        meta['rows'].append(['Duração',meta['duration_label']])
    if sound:
        meta['audio_codec']=str(sound.get('codec_name') or '').upper()
        meta['rows'].append(['Áudio',meta['audio_codec']+('  ·  '+str(sound['sample_rate'])+' Hz' if sound.get('sample_rate') else '')])
    if not video or meta['kind']=='audio':
        meta['kind']='audio'
        return b''
    w,h=video.get('width',0),video.get('height',0)
    if any(int(s.get('rotation',0))%180 for s in video.get('side_data_list',[])):
        w,h=h,w
    if w>0 and h>0:meta['video_wh']=[w,h]
    meta['video_codec']=str(video.get('codec_name') or '').upper()
    meta['rows'].insert(0,['Vídeo',f"{w} × {h}  ·  {meta['video_codec']}"])
    if metadata_only:
        meta['thumbnail_reused']=True
        return b''
    if w*h>42_000_000: return b''
    from PIL import Image
    seek=min(1.2,duration*.12)
    for sec in ([seek,0] if seek else [0]):
        try:
            data=call('ffmpeg',['-nostdin',*args,'-threads','2','-ss',str(sec),'-i',path,
                     '-map','0:'+str(video['index']),'-an','-sn','-dn','-frames:v','1','-vf',
                     'scale=960:960:force_original_aspect_ratio=decrease','-threads','1','-f','image2pipe','-vcodec','ppm','pipe:1'])
            # PPM avoids PNG compression and decompression for transient frames.
            with Image.open(io.BytesIO(data),formats=['PPM']) as im: return pixels(im,meta)
        except (OSError,subprocess.SubprocessError):
            continue
    return b''

def document(path,meta,page):
    from PIL import Image
    info=call('pdfinfo',[path]).decode('utf8','replace')
    count=int(re.search(r'^Pages:\s*(\d+)',info,re.M)[1])
    page=max(1,min(page,count))
    meta.update(page=page,pages=count)
    data=call('pdftoppm',['-f',str(page),'-l',str(page),'-singlefile','-scale-to',str(SIDE),'-png',path])
    with Image.open(io.BytesIO(data)) as im: return pixels(im,meta)

def preview(request):
    path=request['path']
    if not os.path.isabs(path): raise ValueError()
    s=os.lstat(path)
    result={'kind':'file','rows':[]}
    if stat.S_ISLNK(s.st_mode): return dict(result,note='Link simbólico. O destino não foi lido.'),b''
    if not stat.S_ISREG(s.st_mode):return dict(result,note='Arquivo especial. Prévia desativada.'),b''
    ext=Path(path).suffix.lower().lstrip('.')
    rows=result['rows']
    raw=b''
    try:
        if not s.st_size:
            result['note']='Arquivo vazio.'
        elif ext in IMAGE:
            result['kind']='photo'
            stage=request.get('heif_stage')
            if ext in ('heic','heif') and stage in ('quick','quality'):
                raw=staged_heif(path,result,stage,request.get('prefer_cli') is True)
            else:raw=photo(path,ext,result)
        elif ext in AUDIO or ext in VIDEO:
            result['kind']='audio' if ext in AUDIO else 'video'
            raw=media(path,result,request.get("metadata_only") is True)
        elif ext=='pdf':
            result['kind']='pdf'
            raw=document(path,result,request.get('page',1))
        elif ext=='zip' and s.st_size<64*1024*1024:
            import zipfile
            result['kind']='archive'
            with zipfile.ZipFile(path) as z:
                items=z.infolist()
                rows.append(['Entradas',str(len(items))])
                result['list']=[x.filename[:160] for x in items[:12]]
        if result['kind']=='file' and not result.get('note'):
            result['note']='Sem prévia para este formato.'
    except FileNotFoundError:
        result['note']='Arquivo ou componente de leitura ausente. [L20]'
    except PermissionError:
        result['note']='Sem permissão para ler este item. [L01]'
    except subprocess.TimeoutExpired:
        result['note']='O decodificador excedeu o tempo limite. [L21]'
    except subprocess.CalledProcessError:
        result['note']='O decodificador não conseguiu abrir o arquivo. [L22]'
    except Exception as exc:
        result['note']='Falha ao decodificar ('+type(exc).__name__+'). [L23]'
    rows.extend([['Tamanho',fmt(s.st_size)],['Modificação',date(s.st_mtime)]])
    return result,raw

def main():
    resource.setrlimit(resource.RLIMIT_AS,(1400*1024**2,1400*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU,(12,13))
    try:
        result,raw=preview(json.load(sys.stdin))
    except Exception:
        result,raw={'kind':'file','rows':[],'note':'O arquivo não está disponível para leitura.'},b''
    header=json.dumps(result,ensure_ascii=True).encode('ascii')
    sys.stdout.buffer.write(header+b'\n')
    sys.stdout.buffer.write(raw)

if __name__=='__main__': main()
