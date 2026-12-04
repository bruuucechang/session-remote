#!/bin/bash
# install_remote.sh <機器名>——把 hook 與開場腳本放到別台（hosts.json 裡的那台，D6e1）。
# 放在 <home>/Projects/session-remote/hooks/：那台 settings.json 掛的 report.mjs 就是這個路徑（skills 共用設定）。
# 只放這三個檔，不 clone 整個 repo。改了 hooks/ 底下這幾支要重跑。
set -euo pipefail
cd "$(dirname "$0")/.."
name=$1
hosts=${SESSION_REMOTE_HOSTS:-backend/data/hosts.json}
read -r ssh_alias home < <(python3 -c 'import json,sys; h=json.load(open(sys.argv[1]))[sys.argv[2]]; print(h["ssh"], h.get("home") or "")' "$hosts" "$name")
dest="${home:-\$HOME}/Projects/session-remote/hooks"
ssh "$ssh_alias" "mkdir -p $dest"
scp -q hooks/report.mjs hooks/remote-claude.sh "$ssh_alias:$dest/"
ssh "$ssh_alias" "chmod +x $dest/remote-claude.sh && ls -l $dest"
