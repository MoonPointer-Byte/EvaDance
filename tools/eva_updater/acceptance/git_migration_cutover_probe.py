"""Real signal/port handoff through MigrationServices, synthetic Git/ASGI only."""
import os,shlex,signal,socket,subprocess,sys,time
from pathlib import Path
from ..common import UpdateError,write_json,sha256,object_hash
from ..git_migration import MigrationServices,code_snapshot,files_digest
from ..services import listeners,process_identity,same_process

def run(work):
 if work.exists():raise UpdateError('Use fresh TEST directory')
 for port in (13490,13491,13492):
  with socket.socket() as sock:sock.bind(('127.0.0.1',port))
 work.mkdir(parents=True);source=work/'TEST-original';new=work/'TEST-client';foreign=work/'TEST-foreign'
 children=[];backend=None;newproc=None
 result=dict(real_signals=True,synthetic_processes_only=True,production_signals=False,checks={})
 try:
  for root in (source,new,foreign):
   (root/'backend').mkdir(parents=True);(root/'backend/__init__.py').touch();(root/'backend/main.py').write_text('from fastapi import FastAPI\napp=FastAPI()\n')
  scripts=source/'scripts';scripts.mkdir();watch=scripts/'backend-watchdog.sh'
  watch.write_text('#!/bin/bash\ntrap '+shlex.quote('touch '+shlex.quote(str(source/'unsafe-marker')))+' INT TERM EXIT\n'+shlex.quote(sys.executable)+' -B -m uvicorn backend.main:app --host 127.0.0.1 --port 13490 &\necho "$!" > '+shlex.quote(str(source/'child.pid'))+'\nwait "$!"\n')
  env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
  f=subprocess.Popen([sys.executable,'-B','-m','uvicorn','backend.main:app','--host','127.0.0.1','--port','13492'],cwd=foreign,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);children.append(f)
  supervisor=subprocess.Popen(['/bin/bash',str(watch)],cwd=source,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);children.append(supervisor)
  until=time.monotonic()+15
  while time.monotonic()<until:
   if listeners(13490) and listeners(13492):break
   time.sleep(.1)
  else:raise UpdateError('TEST startup failed')
  backend=process_identity(int((source/'child.pid').read_text()))
  for args in (('init',),('config','user.email','test@example.invalid'),('config','user.name','TEST'),('add','.'),('commit','-m','TEST source')):
   subprocess.run(['git','-C',str(source),*args],check=True,capture_output=True)
  before=files_digest(source)
  p=dict(source=str(source),source_code_fingerprint=object_hash(code_snapshot(source)),preserved=[])
  control=work/'TEST-control';control.mkdir()
  svc=MigrationServices(new,source,p,control);svc.backend_port=svc.old.backend_port=13490;svc.frontend_port=svc.old.frontend_port=13491
  svc.precheck();svc.stop()
  result['checks']['old_backend_and_supervisor_drained_before_new']=not listeners(13490) and not same_process(backend) and supervisor.poll() is not None
  result['checks']['git_repository_and_worktree_unchanged']=files_digest(source)==before
  result['checks']['unsafe_trap_not_executed']=not (source/'unsafe-marker').exists()
  newproc=subprocess.Popen([sys.executable,'-B','-m','uvicorn','backend.main:app','--host','127.0.0.1','--port','13490'],cwd=new,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);children.append(newproc)
  until=time.monotonic()+10
  while time.monotonic()<until:
   if newproc.pid in listeners(13490):break
   time.sleep(.1)
  else:raise UpdateError('TEST new binding failed')
  result['checks']['new_only_listener_same_port']=listeners(13490)==[newproc.pid]
  svc.stop()
  result['checks']['new_can_stop_without_restart_or_signals_to_old']=not listeners(13490) and files_digest(source)==before
  result['checks']['foreign_service_untouched']=f.poll() is None and f.pid in listeners(13492)
  result['passed']=all(result['checks'].values())
  if not result['passed']:raise UpdateError('TEST migration handoff failed')
 finally:
  for proc in reversed(children):
   if proc.poll() is None:
    # Only processes created here. Freeze supervisor and avoid its synthetic trap.
    if 'supervisor' in locals() and proc is supervisor:os.kill(proc.pid,signal.SIGSTOP);os.kill(proc.pid,signal.SIGKILL)
    else:proc.terminate()
    proc.wait(timeout=10)
  if backend and same_process(backend):os.kill(backend['pid'],signal.SIGTERM)
  result['test_children_stopped']=all(p.poll() is not None for p in children);write_json(work/'cutover.json',result)
 return result

if __name__=='__main__':
 import argparse
 parser=argparse.ArgumentParser();parser.add_argument('--work',type=Path,required=True);args=parser.parse_args();print(run(args.work.resolve()))
