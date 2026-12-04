#!/bin/bash
# ssh-claude.sh <ssh 別名> <機器名> <那台的 HOME> <那台的工作目錄> [claude 參數...]
#
# 在這台（Air）的 MyTerm 分頁裡跑：claude 跑在別台、吃那台的記憶體，分頁留在這台（D6e1）。
# - 這格的 tty 帶過去（SESSION_REMOTE_TTY）：那台的 hook 用它回報，session-remote 才對得到這格分頁。
# - 反向通道：那台的 127.0.0.1:<埠> 接回這台的 session-remote（tailnet 直連 5391 不通，2026-12-05 實測逾時）。
#   埠＝25000＋這格的 tty 編號：這台同時開著的分頁不會撞。
# session-remote 的 procs.py 靠 ps 看到的這串 ssh 參數（SESSION_REMOTE_HOST、remote-claude.sh 後的目錄）認出這格。
set -euo pipefail
ssh_alias=$1 name=$2 home=$3 dir=$4
shift 4
tty=$(tty)
n=${tty##*ttys}
port=$((25000 + 10#$n))
local_port=${SESSION_REMOTE_PORT:-5391}
[[ $name =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "機器名只收英數與 _.-：$name"; exit 2; }
# 遠端指令由那台的 shell 解析：每個值都 %q；沒給 home 時才留 "$HOME" 讓那台展開
if [ -n "$home" ]; then
  launcher="$(printf %q "$home/Projects/session-remote/hooks/remote-claude.sh")"
else
  launcher='"$HOME"/Projects/session-remote/hooks/remote-claude.sh'
fi
remote="SESSION_REMOTE_TTY=$(printf %q "$tty") SESSION_REMOTE_HOST=$name SESSION_REMOTE_PORT=$port REMOTE_HOME=$(printf %q "$home") $launcher $(printf '%q ' "$dir" "$@")"
exec ssh -t -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=4 \
  -R "$port:127.0.0.1:$local_port" "$ssh_alias" "$remote"
