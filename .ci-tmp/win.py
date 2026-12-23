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
_t=time.perf_counter(); a=m.App(); a.update(); print(os.environ["TAG"],"window up after",round(1000*(time.perf_counter()-_t)),"ms",flush=True); a.geometry(os.environ.get('GEO','1240x880')+'+0+0')
def spin(s):
    a.after(int(s*1000),a.quit); a.mainloop()


from PIL import ImageGrab
OUT,TAG=os.environ['OUT'],os.environ['TAG']; MODES=os.environ['MODES'].split(',')
P=subprocess.Popen([sys.executable,os.path.join(os.environ['CI'],'rec.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True); P.stdout.readline()
def say(x): P.stdin.write(x+'\n'); P.stdin.flush(); return P.stdout.readline().strip()
def act(name,f,pic=False):
    x,y,w,h=a.winfo_rootx(),a.winfo_rooty(),a.winfo_width(),a.winfo_height()
    say(f'start {x} {y} {w} {h}'); spin(.05); t0=time.perf_counter(); f(); t1=time.perf_counter(); spin(.6)
    print(f"{TAG}/{ns_mode:6} {name:15} code {1000*(t1-t0):4.0f} ms | "+say(f'stop {t0} {name}'+(' '+os.path.join(OUT,f'{TAG}-{ns_mode}-{name}.jpg') if pic else '')),flush=True)
spin(8); print(TAG,'snap error',a.feed.snap.get('error'),'size',a.winfo_width(),a.winfo_height(),flush=True)

import re as _re
def many(name,pre,f,k=7):
    L=[];part=0;tm=[]
    for _ in range(k):
        pre(); spin(.35); x,y,w,h=a.winfo_rootx(),a.winfo_rooty(),a.winfo_width(),a.winfo_height()
        say(f'start {x} {y} {w} {h}'); spin(.03); t0=time.perf_counter(); f(); spin(.18); r=say(f'stop {t0} {name}')
        q=eval(_re.search(r'%\) (\[.*\]) ',r).group(1)); L+=[round(z[2],1) for z in q if z[2]>=.4]; tm.append(q[-1][0] if q else 0)
    print(f'{TAG}/{ns_mode:5} {name:14} half-drawn pictures seen {len(L):2} in {k} | parts missing % {sorted(L)[::-1][:8]} | done after ms {sorted(tm)}',flush=True)
home=lambda:a.show('home'); val=lambda:a.show('validator'); fo=lambda:a.open_node(Fo['name']); re_=lambda:a.open_node(R['name'])
fo(); spin(1); re_(); spin(1)
for ns_mode in MODES:
    if TAG=='new':
        cu=a.curtain; ups=[]; o=type(cu).up
        def up():
            if ns_mode=='always': cu.slow=0
            r=o(cu); ups.append(round(1000*cu.took) if r else None); return r
        cu.up=up; cu.slow=9 if ns_mode=='off' else 0
    many('home>forger',home,fo); many('forger>relay',fo,re_); many('forger>home',fo,home); many('home>validator',home,val); many('validator>home',val,home)
    if TAG=='new': print(TAG,ns_mode,'picture taken in ms',ups)
a.show('home'); spin(.3)
act('setup-forger',lambda:a.open_setup('forger'),True); act('back',lambda:a.show('home'),True); act('conn',lambda:(a.open_node(R['name']),a._show_conn(True)),True); act('output',lambda:a._show_output(True),True)
spin(1); ImageGrab.grab().resize((960,540)).save(os.path.join(OUT,TAG+'-end.jpg'),quality=60)
a.geometry('1100x760'); spin(.5); a.show('home'); spin(1); ImageGrab.grab().resize((960,540)).save(os.path.join(OUT,TAG+'-end2.jpg'),quality=60)
print(TAG,'errors',len(errs),flush=True); P.kill(); os._exit(0)
