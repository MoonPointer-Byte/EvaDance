"""One rolling material-API quota per credential origin on this broker host."""
import fcntl,hashlib,json,os,time
from pathlib import Path

def reserve(base,client_id,min_interval):
    from backend.plugins.tools_xmp_creative.broker_policy import data_root
    root=data_root()/'api-quota';root.mkdir(parents=True,exist_ok=True);root.chmod(0o700)
    path=root/(hashlib.sha256((base+'\0'+client_id).encode()).hexdigest()+'.json')
    with path.open('a+') as f:
        os.chmod(path,0o600);fcntl.flock(f,fcntl.LOCK_EX)
        f.seek(0)
        try:times=json.load(f)
        except ValueError:times=[]
        now=time.time();times=[t for t in times if isinstance(t,(float,int)) and now-60<t<=now+60]
        wait=max(0,(times[-1]+max(1.6,min_interval)-now) if times else 0,(times[-40]+60-now) if len(times)>=40 else 0)
        if wait:time.sleep(wait)
        now=time.time();times=[t for t in times if now-t<60]+[now]
        f.seek(0);f.truncate();json.dump(times,f);f.flush();os.fsync(f.fileno())
