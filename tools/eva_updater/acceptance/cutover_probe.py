"""Real POSIX stop probe using synthetic ASGI/watchdog processes, never real EVA."""
from __future__ import annotations
import argparse
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from ..common import UpdateError,write_json
from ..services import Services,listeners,process_identity,same_process


def run(work,authorized=False):
    if not authorized or work.exists():raise UpdateError('Explicit new isolated cutover test directory required')
    for port in (13390,13391,13392):
        with socket.socket() as s:s.bind(('127.0.0.1',port))
    work.mkdir(parents=True,mode=0o700);root=work/'managed';foreign=work/'foreign';children=[]
    report={'real_process_signals':True,'synthetic_processes_only':True,'production_processes_modified':False,'checks':{}}
    try:
        for p in (root,foreign):
            (p/'backend').mkdir(parents=True);(p/'backend/__init__.py').touch()
            (p/'backend/main.py').write_text('from fastapi import FastAPI\napp=FastAPI()\n@app.get("/api/health")\ndef health():return {"TEST":True}\n')
        env={k:os.environ[k] for k in ('PATH','HOME','LANG') if k in os.environ};env['PYTHONDONTWRITEBYTECODE']='1'
        foreign_process=subprocess.Popen([sys.executable,'-m','uvicorn','backend.main:app','--host','127.0.0.1','--port','13392'],cwd=foreign,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);children.append(foreign_process)
        scripts=root/'scripts';scripts.mkdir();watchdog=scripts/'backend-watchdog.sh'
        # EXIT trap marker models old broad cleanup without executing any broad kill.
        # Use shlex for shell arguments, never expose or interpolate production secrets.
        import shlex
        watchdog.write_text('#!/bin/bash\ntrap '+shlex.quote('echo TEST-UNSAFE-TRAP >> '+shlex.quote(str(root/'unsafe-trap-marker')))+' EXIT INT TERM\n'+
            shlex.quote(sys.executable)+' -m uvicorn backend.main:app --host 127.0.0.1 --port 13390 &\n'+
            'echo "$!" > '+shlex.quote(str(root/'child.pid'))+'\nwait "$!"\n')
        supervisor=subprocess.Popen(['/bin/bash',str(watchdog)],cwd=root,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);children.append(supervisor)
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            if listeners(13390) and listeners(13392):break
            time.sleep(.15)
        else:raise UpdateError('Synthetic service startup timed out')
        backend_pid=int((root/'child.pid').read_text());backend_identity=process_identity(backend_pid)
        service=Services(root,backend_port=13390,frontend_port=13391)
        before=service.precheck();report['checks']['only_target_processes_identified']=set(p['pid'] for p in before)=={supervisor.pid,backend_pid}
        service.stop()
        report['checks']['target_backend_and_supervisor_stopped']=not same_process(backend_identity) and supervisor.poll() is not None and not listeners(13390)
        report['checks']['foreign_process_untouched']=foreign_process.poll() is None and foreign_process.pid in listeners(13392)
        report['checks']['unsafe_legacy_exit_trap_not_invoked']=not (root/'unsafe-trap-marker').exists()
        report['passed']=all(report['checks'].values())
        if not report['passed']:raise UpdateError('Cutover signal/ownership check failed')
    finally:
        # Only handles created here. The managed backend is already drained by Services.stop.
        for child in reversed(children):
            if child.poll() is None:child.terminate();child.wait(timeout=10)
        if 'backend_identity' in locals() and same_process(backend_identity):os.kill(backend_identity['pid'],15)
        report['probe_children_stopped']=all(child.poll() is not None for child in children)
        write_json(work/'cutover-probe.json',report,0o644)
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--work',type=Path,required=True);p.add_argument('--authorized-synthetic-processes',action='store_true');a=p.parse_args()
    print(run(a.work.resolve(),a.authorized_synthetic_processes))
