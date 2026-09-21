#!/bin/bash
# 局域网共用函数（终端友好：强制 UTF-8，避免特殊符号乱码）
set -euo pipefail

# .command 双击启动时 Terminal 常无中文 locale，必须先设
export LANG="${LANG:-zh_CN.UTF-8}"
export LC_ALL="${LC_ALL:-zh_CN.UTF-8}"
export PYTHONIOENCODING=utf-8

lan_project_root() {
  local here
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  echo "$here"
}

lan_say() {
  echo ""
  echo "--------------------------------"
  echo " $*"
  echo "--------------------------------"
}

lan_ok() { echo "  [OK] $*"; }
lan_warn() { echo "  [!] $*"; }
lan_err() { echo "  [X] $*" >&2; }

lan_default_ip() {
  ipconfig getifaddr en0 2>/dev/null \
    || ipconfig getifaddr en1 2>/dev/null \
    || echo "127.0.0.1"
}

lan_have() { command -v "$1" >/dev/null 2>&1; }

# .command 双击时 PATH 通常只有 /usr/bin，需手动挂上 Homebrew
lan_bootstrap_path() {
  # 若被错误覆盖（例如旧脚本把 MYSQL 用户名写进 USER），恢复成真实登录名
  local real
  real="$(id -un 2>/dev/null || true)"
  if [ -n "$real" ] && [ "${USER:-}" != "$real" ]; then
    export USER="$real"
  fi
  export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/local/sbin:$PATH"
  # 常见 mysql 客户端路径（Homebrew / 官方包）
  for d in \
    /opt/homebrew/opt/mysql-client/bin \
    /opt/homebrew/opt/mysql/bin \
    /opt/homebrew/opt/mysql@8.4/bin \
    /opt/homebrew/opt/mysql@8.0/bin \
    /usr/local/opt/mysql-client/bin \
    /usr/local/mysql/bin
  do
    [ -d "$d" ] && export PATH="$d:$PATH"
  done
  if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv 2>/dev/null)" || true
  elif [ -x /usr/local/bin/brew ]; then
    eval "$(/usr/local/bin/brew shellenv 2>/dev/null)" || true
  fi
}

# 把字符串安全写入 AppleScript（UTF-8 临时文件，避免环境变量中文乱码）
_lan_as_escape() {
  # stdin -> stdout escaped for AppleScript double-quoted string
  python3 -c 'import sys; s=sys.stdin.read(); print(s.replace("\\","\\\\").replace("\"","\\\"").replace("\n","\\n"), end="")'
}

lan_ask() {
  local title="$1" prompt="$2" def="${3:-}"
  local tmp out
  tmp="$(mktemp /tmp/evadance_ask.XXXXXX)"
  {
    printf 'set theAnswer to text returned of (display dialog "%s" default answer "%s" with title "%s" buttons {"取消", "确定"} default button "确定" cancel button "取消")\n' \
      "$(printf '%s' "$prompt" | _lan_as_escape)" \
      "$(printf '%s' "$def" | _lan_as_escape)" \
      "$(printf '%s' "$title" | _lan_as_escape)"
    printf 'return theAnswer\n'
  } >"$tmp"
  out="$(osascript "$tmp" 2>/dev/null || true)"
  rm -f "$tmp"
  printf '%s' "$out"
}

lan_msg() {
  local title="$1" msg="$2"
  local tmp
  tmp="$(mktemp /tmp/evadance_msg.XXXXXX)"
  printf 'display dialog "%s" with title "%s" buttons {"好"} default button "好"\n' \
    "$(printf '%s' "$msg" | _lan_as_escape)" \
    "$(printf '%s' "$title" | _lan_as_escape)" >"$tmp"
  osascript "$tmp" >/dev/null 2>&1 || true
  rm -f "$tmp"
}

lan_confirm() {
  local title="$1" msg="$2"
  local tmp
  tmp="$(mktemp /tmp/evadance_cfm.XXXXXX)"
  printf 'display dialog "%s" with title "%s" buttons {"取消", "继续"} default button "继续" cancel button "取消"\n' \
    "$(printf '%s' "$msg" | _lan_as_escape)" \
    "$(printf '%s' "$title" | _lan_as_escape)" >"$tmp"
  if osascript "$tmp" >/dev/null 2>&1; then
    rm -f "$tmp"
    return 0
  fi
  rm -f "$tmp"
  return 1
}

lan_ensure_brew() {
  lan_bootstrap_path
  if lan_have brew || [ -x /opt/homebrew/bin/brew ] || [ -x /usr/local/bin/brew ]; then
    lan_bootstrap_path
    lan_ok "已安装 Homebrew ($(command -v brew 2>/dev/null || echo 已找到))"
    return 0
  fi

  echo ""
  lan_warn "未检测到 Homebrew，开始安装。"
  echo "  接下来终端可能要求输入「本机开机密码」（输入时屏幕不显示字符，输完回车即可）。"
  echo "  当前 Mac 用户: $(id -un) — 该账号需要是「管理员」。"
  echo ""

  # 不用 NONINTERACTIVE：双击 .command 打开的终端需要能弹出 sudo 密码提示
  if ! /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"; then
    lan_err "Homebrew 安装命令未成功完成。"
  fi

  lan_bootstrap_path
  if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
    grep -q 'brew shellenv' "$HOME/.zprofile" 2>/dev/null || \
      echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> "$HOME/.zprofile"
  elif [ -x /usr/local/bin/brew ]; then
    eval "$(/usr/local/bin/brew shellenv)"
  fi

  if ! lan_have brew; then
    lan_err "Homebrew 未装上。"
    echo "  请用 Safari 打开 https://brew.sh ，按官网命令在「终端」里手动安装后再重试。"
    echo "  常见原因：账号不是管理员、输错开机密码、或网络访问 GitHub 失败。"
    lan_msg "EvaDance" "Homebrew 安装失败。

请确认：
1) 当前 Mac 账号是「管理员」
2) 在终端里能输入开机密码
3) 或打开 https://brew.sh 手动安装后再运行本脚本"
    return 1
  fi
  lan_ok "Homebrew 安装完成"
}

lan_brew_install() {
  # macOS /bin/bash 3.2：变量紧贴中文括号会把 UTF-8 算进变量名，触发 set -u 报错（如 pkg?: unbound）
  local pkg="${1-}"
  if [ -z "$pkg" ]; then
    lan_err "lan_brew_install: 缺少包名"
    return 1
  fi
  if brew list --versions "$pkg" >/dev/null 2>&1; then
    lan_ok "已有 ${pkg}"
    return 0
  fi
  echo "  ... 正在安装 ${pkg} (首次可能较久)"
  brew install "$pkg"
  lan_ok "已安装 ${pkg}"
}

lan_load_env_file() {
  local f="$1"
  [ -f "$f" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    [[ -z "${line// }" ]] && continue
    if [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      local k="${BASH_REMATCH[1]}"
      local v="${BASH_REMATCH[2]}"
      v="${v%\"}"
      v="${v#\"}"
      v="${v%\'}"
      v="${v#\'}"
      export "$k=$v"
    fi
  done < "$f"
}
