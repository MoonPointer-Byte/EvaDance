#!/bin/bash
# Shared process identity and lifecycle helpers. This file does not start services.

service_pid_start_time() { ps -p "$1" -o lstart= 2>/dev/null | sed 's/^[[:space:]]*//;s/[[:space:]]*$//'; }
service_pid_command() { ps -p "$1" -o command= 2>/dev/null || true; }
service_pid_cwd() { lsof -a -p "$1" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -n 1; }
service_pid_ppid() { ps -p "$1" -o ppid= 2>/dev/null | tr -d ' '; }
service_pid_pgid() { ps -p "$1" -o pgid= 2>/dev/null | tr -d ' '; }

service_write_identity() {
  local meta_file="$1" pid="$2" service="$3" root="$4" source="$5"
  local temp="${meta_file}.$$"
  {
    echo "pid=$pid"
    echo "service=$service"
    echo "root=$root"
    echo "start_time=$(service_pid_start_time "$pid")"
    echo "command=$(service_pid_command "$pid")"
    echo "startup_source=$source"
  } > "$temp"
  mv "$temp" "$meta_file"
}

service_meta_value() {
  local meta_file="$1" name="$2"
  [ -f "$meta_file" ] || return 1
  sed -n "s/^${name}=//p" "$meta_file" | head -n 1
}

service_pid_matches() {
  local pid="$1" expected_command="$2" expected_root="$3" meta_file="${4:-}"
  [ -n "$pid" ] && [ "$pid" -gt 1 ] 2>/dev/null || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  local command
  command="$(service_pid_command "$pid")"
  # macOS python -m workers/uvicorn use a module name, not a script path.
  # The command identifies the service and the kernel-reported cwd
  # identifies the checkout; never guess identity from PID or argv alone.
  case "$command" in *"$expected_command"*) ;; *) return 1 ;; esac
  [ "$(service_pid_cwd "$pid")" = "$expected_root" ] || return 1
  if [ -n "$meta_file" ]; then
    [ -f "$meta_file" ] || return 1
    [ "$(service_meta_value "$meta_file" pid || true)" = "$pid" ] || return 1
    [ "$(service_meta_value "$meta_file" root || true)" = "$expected_root" ] || return 1
    [ "$(service_meta_value "$meta_file" start_time || true)" = "$(service_pid_start_time "$pid")" ] || return 1
  fi
  return 0
}

service_wait_exit() {
  local pid="$1" timeout_seconds="$2" ticks i
  ticks=$((timeout_seconds * 4)); i=0
  while [ "$i" -lt "$ticks" ]; do
    kill -0 "$pid" 2>/dev/null || return 0
    sleep 0.25; i=$((i + 1))
  done
  ! kill -0 "$pid" 2>/dev/null
}

service_log() {
  local service="$1" event="$2"; shift 2
  echo "timestamp=$(date '+%Y-%m-%dT%H:%M:%S%z') service=$service event=$event $*" >&2
}
