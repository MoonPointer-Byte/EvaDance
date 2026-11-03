"""macOS daemon process identity requires command AND real cwd, with PID metadata."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(shell):
    proc = subprocess.run(["/bin/bash", "-c", "source scripts/service-common.sh\n" + shell],
                          cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=7)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)


def test_python_module_worker_in_correct_checkout_is_recognized():
    _run('''
kill(){ return 0; }
service_pid_command(){ echo "/opt/homebrew/python -m web.backend.worker --supervise"; }
service_pid_cwd(){ echo "/Volumes/TEST/IntegratedEVA"; }
service_pid_start_time(){ echo "Sun Nov  3 11:01:00 2026"; }
service_pid_matches 123 "web.backend.worker --supervise" "/Volumes/TEST/IntegratedEVA"
''')


def test_python_module_backend_in_correct_checkout_is_recognized():
    _run('''
kill(){ return 0; }
service_pid_command(){ echo "/opt/homebrew/python -m uvicorn backend.main:app --port 8000"; }
service_pid_cwd(){ echo "/Volumes/TEST/IntegratedEVA"; }
service_pid_matches 123 "uvicorn backend.main:app" "/Volumes/TEST/IntegratedEVA"
''')


def test_wrong_checkout_is_never_recognized():
    _run('''
kill(){ return 0; }
service_pid_command(){ echo "/opt/homebrew/python -m web.backend.worker --supervise"; }
service_pid_cwd(){ echo "/Volumes/TEST/OLD-EVA"; }
if service_pid_matches 123 "web.backend.worker --supervise" "/Volumes/TEST/IntegratedEVA";then exit 41;fi
''')


def test_other_python_command_is_never_recognized():
    _run('''
kill(){ return 0; }
service_pid_command(){ echo "/opt/homebrew/python -m uvicorn backend.main:app"; }
service_pid_cwd(){ echo "/Volumes/TEST/IntegratedEVA"; }
if service_pid_matches 123 "web.backend.worker --supervise" "/Volumes/TEST/IntegratedEVA";then exit 42;fi
''')


def test_metadata_guard_detects_reused_pid(tmp_path):
    # A correct process with a stale start time remains rejected.
    meta = tmp_path / "process.meta"
    meta.write_text("pid=123\nroot=/Volumes/TEST/IntegratedEVA\nstart_time=OLD-START-TIME\n")
    _run(f'''
kill(){{ return 0; }}
service_pid_command(){{ echo "/opt/homebrew/python -m uvicorn backend.main:app"; }}
service_pid_cwd(){{ echo "/Volumes/TEST/IntegratedEVA"; }}
service_pid_start_time(){{ echo "NEW-START-TIME"; }}
if service_pid_matches 123 "uvicorn backend.main:app" "/Volumes/TEST/IntegratedEVA" "{meta}";then exit 43;fi
''')
