#!/bin/bash
# remote-claude.sh <工作目錄> [claude 參數...]——別台上 claude 的開場，由 Air 的 ssh-claude.sh 經 ssh 叫起來（D6e1）。
# REMOTE_HOME：借用的帳號環境（例如 mani 上的 ~/bruce-home）；那裡有 .claude-token 就用它登入。
dir=$1
shift
[ -n "${REMOTE_HOME:-}" ] && export HOME=$REMOTE_HOME
export PATH="$HOME/.local/bin:$HOME/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
[ -f "$HOME/.claude-token" ] && export CLAUDE_CODE_OAUTH_TOKEN=$(cat "$HOME/.claude-token")
cd "$dir" || { echo "沒有這個資料夾：$dir"; exit 1; }
exec claude "$@"
