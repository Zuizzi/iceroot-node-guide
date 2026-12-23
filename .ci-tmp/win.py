import sys,os,time,json,random,shutil,subprocess,importlib.util,importlib.machinery,traceback
T=os.environ['TOOL']; sys.path.insert(0,T); sys.argv=['x']
theme,mode=os.environ['TH'],os.environ.get('MODE','shots')
cfgd=os.path.join(os.environ['OUT'],'cfg-'+os.environ['TAG']); shutil.rmtree(cfgd,ignore_errors=True); os.makedirs(cfgd+'/IceRootNodeTool/history'); os.environ['APPDATA']=cfgd
import node_ops as ops,node_watch as watch,node_theme as th
key=os.path.join(cfgd,'key'); open(key,'w').write('x')
ADDR="tice17hhdftt6c4l5c2aqj0q35x3fuw4fscprl3ypjgye72gnyy8g5d0q5adjap"
R=dict(name='node@203.0.113.10',host='203.0.113.10',port=22,user='node',key=key,watch=True,role='relay')
Fo=dict(name='forger@198.51.100.20',host='198.51.100.20',port=22,user='forger',key=key,watch=True,role='forger',relay=R['name'],link='wireguard')
nodes=[] if mode=='empty' else [R,Fo]
json.dump(dict(host='' if mode=='empty' else R['host'],port=22,user='' if mode=='empty' else 'node',key=key,theme=theme,nodes=nodes,current=R['name'],alerts={'enabled':True,'tray':False}),open(cfgd+'/IceRootNodeTool/config.json','w'))
cp=ops.load_config(); assert cp.get('nodes')==nodes,cp
now=time.time(); random.seed(1)
import node_slots as slots
try: H=slots.ask(slots.RELAY,'/network/status')[0]['current_block_identifier']['index']
except Exception: H=121200
if nodes:
  for n in nodes:
    with open(watch.history_path(n),'w') as f:
      f.write(','.join(watch.FIELDS)+'\n')
      t=now-6.5*86400
      while t<now-60:
        h=int(H-(now-t)/8.05); down=43300<now-t<43900; lag=30 if 42900<now-t<=43300 else random.choice([0,0,0,1])
        p=0 if down else 5 if lag==30 else 7 if 64000<now-t<68000 else 8
        f.write(f"{int(t)},{0 if down else 1},{0 if down else 1},1,{'' if down else h-lag},{'' if down else h},{p if n is R else ''},{8 if n is R else ''},{16+int(2.4*(1-(now-t)/6.5/86400))}\n"); t+=300
  watch.add_event(R['name'],'ok','Relay upgraded to v0.2.0-testnet.1','',now-40000)
  watch.add_event(Fo['name'],'ok','Forger restarted','',now-150000)
import node_forger as forger
RUNS=[]
class N:
    def __init__(s,h,p,u,k): s.host,s.port,s.user=h,int(p),u; s.a=False
    def connect(s,*a,**k): time.sleep(.2); s.a=True; return s
    def alive(s): return s.a
    def close(s): s.a=False
    def run(s,script,on_line=None,**k):
        RUNS.append((time.time(),s.host,script[:60]))
        st=globals().get('STATE','ok')
        if script==ops.STATUS:
            api=json.dumps({"sync_status":{"synced":True,"current_index":H,"target_index":H},"genesis_block_identifier":{"hash":ops.GENESIS},"metadata":{"chain_id":ops.CHAIN_ID}})
            return 0,f"active=active\nsince=Tue 2026-12-22 14:24:03 CET\nrestarts=0\nversion=0.2.0\nrelease=v0.2.0-testnet.1\napi={api}\npeers=8 of 8 peers\nnetheight={H}\ndisk=18\nmem=448Mi of 7.8Gi\nreboot=no\nntp=yes\n"
        if script==forger.FORGER_STATUS:
            miss=st=='bad'
            return 0,f"active=active\nsince=Mon 2026-12-14 08:41:12 CET\nrestarts=0\nversion=0.2.0\nrelease=v0.2.0-testnet.1\nnever_signed=no\nrecords={0 if miss else 1}\nrecord_age={'' if miss else 540}\nvalidator={ADDR}\nrelays=[\"10.90.0.1:17668\"]\nlink={'down' if miss else 'up'}\nforged=204\ndisk=9\nmem=290Mi of 1.9Gi\nreboot=no\nntp=yes\n"
        if on_line: on_line('>> Restarting'); on_line('active')
        return 0,'active'
ops.Node=N
l=importlib.machinery.SourceFileLoader('app',T+'/iceroot_node_tool.pyw'); sp=importlib.util.spec_from_loader('app',l); m=importlib.util.module_from_spec(sp); l.exec_module(m)
import node_screens as ns
for x in (m,ns,th): pass
th.FONT; 
watch.Watcher.__init__.__defaults__
ops.latest_release=lambda *a,**k:None
m.upd.latest=lambda *a,**k:{"version":"","tag":""}
errs=[]
m.tk.Tk.report_callback_exception=lambda s,*a:(errs.append(a),traceback.print_exception(*a))
a=m.App(); a.geometry(os.environ.get('GEO','1240x880')+'+0+0')
def spin(s):
    a.after(int(s*1000),a.quit); a.mainloop()

import threading
from PIL import ImageGrab, Image
import mss, zlib
OUT,TAG=os.environ['OUT'],os.environ['TAG']
frames=[]; rec=threading.Event()
def recorder():
    with mss.mss() as g:
        box={'left':0,'top':30,'width':1240,'height':840}
        while True:
            rec.wait(); t=time.perf_counter(); im=g.grab(box); frames.append((t,im.rgb if False else bytes(im.raw)))
threading.Thread(target=recorder,daemon=True).start()
def act(name,f,keep=False):
    frames.clear(); rec.set(); spin(.12); t0=time.perf_counter(); f(); t1=time.perf_counter(); spin(.7); rec.clear(); time.sleep(.05)
    fr=list(frames); W,H=1240,840; out=[]; prev=None
    for t,b in fr:
        h=zlib.crc32(b)
        if h!=prev: out.append((t,b)); prev=h
    ch=[(t,b) for t,b in out if t>=t0]
    # size of each change, in % of pixels
    def diff(x,y):
        from PIL import ImageChops
        a1=Image.frombytes('RGB',(W,H),x,'raw','BGRX').resize((310,210)); b1=Image.frombytes('RGB',(W,H),y,'raw','BGRX').resize((310,210))
        d=ImageChops.difference(a1,b1).convert('L').point(lambda v:255 if v>12 else 0); return 100*d.histogram()[255]/(310*210)
    base=[b for t,b in fr if t<t0][-1]; seq=[]; last=base
    for t,b in ch: seq.append((round(1000*(t-t0)),round(diff(last,b),1))); last=b
    big=[x for x in seq if x[1]>=.4]
    print(f"{TAG:5} {name:20} code {1000*(t1-t0):5.0f} ms | steps {len(big):2} from {big[0][0] if big else 0:4} to {big[-1][0] if big else 0:4} ms | {big[:14]} | {len(fr)} frames",flush=True)
    if keep:
        for i,(t,b) in enumerate(ch[:8]): Image.frombytes('RGB',(W,H),b,'raw','BGRX').resize((620,420)).save(os.path.join(OUT,f'{TAG}-{name}-{i}-{round(1000*(t-t0))}.png'))
spin(9)
import tkinter
print(TAG,'font',th.FONT,'windows',ops.is_windows(),'size',a.winfo_width(),a.winfo_height(),'scale',a.winfo_fpixels('1i'),'snap',list(a.feed.snap)[:3],a.feed.snap.get('error'),flush=True)
ImageGrab.grab().save(os.path.join(OUT,TAG+'-home.png'))
for r in (1,2):
    act(f'home-relay{r}',lambda:a.open_node(R['name']),r==2); spin(1)
    act(f'relay-forger{r}',lambda:a.pick_node(Fo['name']),r==2); spin(1)
    act(f'forger-home{r}',lambda:a.show('home'),r==2)
    act(f'home-forger{r}',lambda:a.open_node(Fo['name']),r==2); spin(1)
    act(f'output{r}',lambda:a._show_output(True)); act(f'output-off{r}',lambda:a._show_output(False))
    act(f'home-validator{r}',lambda:a.show('validator')); act(f'home-setup{r}',lambda:a.open_setup('relay')); act(f'setup-home{r}',lambda:a.show('home'))
    act(f'status{r}',lambda:a._watch_status(R['name'],dict(a.node_last[R['name']][1],disk=str(20+r)),{}),r==2)
    act(f'theme{r}',lambda:a.set_theme('light' if r==1 else 'dark'))
a.state('zoomed'); spin(2.5); ImageGrab.grab().save(os.path.join(OUT,TAG+'-zoomed.png'))
print(TAG,'zoomed countdown',a.h_words[0].cget('text'),a.h_words[1].cget('text'))
spin(2.2); print(TAG,'  2 s later',a.h_words[1].cget('text'))
a.state('normal'); a.focus_force(); spin(.3); print(TAG,'focus',a.focus_get()); a.open_node(R['name']); spin(1); ImageGrab.grab().save(os.path.join(OUT,TAG+'-relay.png')); print(TAG,'focus after',a.focus_displayof())
print(TAG,'errors',len(errs),flush=True); os._exit(0)
