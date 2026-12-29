"""Generate a genuine HEIC fixture from synthetic HEVC intra frames (FFmpeg)."""
import json, struct, subprocess, tempfile
from pathlib import Path

def u16(n):return struct.pack('>H',n)
def u32(n):return struct.pack('>I',n)
def box(kind,*payload):
    p=b''.join(payload)
    return u32(len(p)+8)+kind.encode()+p
def full(kind,version,flags,*payload):
    return box(kind,bytes([version])+flags.to_bytes(3,'big'),*payload)

def frame(w,h,mp4):
    subprocess.run(['/usr/bin/ffmpeg','-v','error','-f','lavfi','-i',
                    f'testsrc2=size={w}x{h}:rate=1','-frames:v','1','-c:v','libx265',
                    '-preset','ultrafast','-x265-params','pools=2:frame-threads=1:log-level=error',
                    '-tag:v','hvc1',str(mp4)],check=True,stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,timeout=45)
    data=mp4.read_bytes()
    packet=json.loads(subprocess.check_output(['/usr/bin/ffprobe','-v','error','-select_streams','v:0',
                           '-show_entries','packet=pos,size','-of','json',str(mp4)]))['packets'][0]
    start=int(packet['pos']);sample=data[start:start+int(packet['size'])]
    k=data.index(b'hvcC')-4;n=struct.unpack_from('>I',data,k)[0]
    return sample,data[k:k+n]

def make_heic(path,w,h,thumbnail=None,rotation=0):
    path=Path(path)
    sizes=[(w,h)]+([thumbnail] if thumbnail else [])
    with tempfile.TemporaryDirectory() as d:
        frames=[frame(a,b,Path(d)/f'{i}.mp4') for i,(a,b) in enumerate(sizes)]
    ftyp=box('ftyp',b'heic',u32(0),b'mif1heicmiaf')
    properties=[];associations=[]
    for i,((a,b),(sample,hvcc)) in enumerate(zip(sizes,frames),1):
        start=len(properties)+1
        properties.extend([full('ispe',0,0,u32(a),u32(b)),hvcc,full('pixi',0,0,b'\x03\x08\x08\x08')])
        ids=[start,0x80|(start+1),start+2]
        if rotation:
            properties.append(box('irot',bytes([rotation&3])))
            ids.append(0x80|len(properties))
        associations.append(u16(i)+bytes([len(ids),*ids]))
    def meta(offset):
        loc=[];infos=[]
        for i,(sample,_) in enumerate(frames,1):
            loc.append(u16(i)+u16(0)+u16(1)+u32(offset)+u32(len(sample)))
            offset+=len(sample)
            infos.append(full('infe',2,0,u16(i),u16(0),b'hvc1',b'Image\0'))
        references=[full('iref',0,0,box('thmb',u16(2),u16(1),u16(1)))] if thumbnail else []
        return full('meta',0,0,
            full('hdlr',0,0,u32(0),b'pict',b'\0'*12,b'Picture\0'),
            full('pitm',0,0,u16(1)),
            full('iloc',0,0,b'\x44\x00',u16(len(frames)),*loc),
            full('iinf',0,0,u16(len(frames)),*infos),
            *references,
            box('iprp',box('ipco',*properties),full('ipma',0,0,u32(len(frames)),*associations)))
    m=meta(0);m=meta(len(ftyp)+len(m)+8)
    path.write_bytes(ftyp+m+box('mdat',*(x[0] for x in frames)))

if __name__=='__main__':
    import sys
    make_heic(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
