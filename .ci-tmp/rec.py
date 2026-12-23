"""Frame recorder in its own process. stdin: 'start x y w h' | 'stop t0 name file'. Times are time.perf_counter()."""
import sys,time,threading,zlib,mss
from PIL import Image,ImageChops
on=threading.Event(); idle=threading.Event(); idle.set(); frames=[]; box={}
def loop():
    with mss.mss() as g:
        while True:
            on.wait(); idle.clear()
            while on.is_set():
                t=time.perf_counter(); b=bytes(g.grab(box).raw)
                if not frames or zlib.crc32(b)!=frames[-1][2]: frames.append((t,b,zlib.crc32(b)))
                cnt[0]+=1
            idle.set()
cnt=[0]; threading.Thread(target=loop,daemon=True).start(); print('ready',flush=True)
for ln in sys.stdin:
    c=ln.split()
    if c[0]=='start':
        frames.clear(); cnt[0]=0; box.update(dict(zip(('left','top','width','height'),map(int,c[1:])))); on.set(); time.sleep(.1); print('ok',flush=True)
    else:
        on.clear(); idle.wait(); t0=float(c[1]); S=(box['width'],box['height'])
        im=lambda b:Image.frombytes('RGB',S,b,'raw','BGRX').resize((S[0]//4,S[1]//4))
        fr=[(t,im(b)) for t,b,_ in frames]; last=[i for t,i in fr if t<t0][-1]; end=fr[-1][1]
        def d(a,b):
            h=ImageChops.difference(a,b).convert('L').point(lambda v:255 if v>12 else 0).histogram(); return 100*h[255]/(a.width*a.height)
        seq=[]; pics=[]
        for t,i in fr:
            if t>=t0:
                x=d(last,i)
                if x>=.4: seq.append((round(1000*(t-t0)),round(x,1),round(d(i,end),1))); pics.append(i)
                last=i
        print(f"steps {len(seq)}  {seq[0][0] if seq else 0:4}..{seq[-1][0] if seq else 0:4} ms (ms, changed %, left to do %) {seq[:9]} {cnt[0]} frames",flush=True)
        if len(c)>3 and pics:
            w,h=pics[0].size; o=Image.new('RGB',((w+4)*min(6,len(pics)),h))
            for k,p in enumerate(pics[:6]): o.paste(p,(k*(w+4),0))
            o.save(c[3],quality=60)
