"""別台機器的清單（D6e1）：Air 的 MyTerm 一格跑 `ssh -t <別台>`，claude 跑在那台、吃那台的記憶體。

設定檔 `config.HOSTS_FILE`（JSON）：

    {"<名字>": {"ssh": "<ssh 別名>", "home": "<那台的帳號家目錄>", "projects": "<那台的專案根目錄>"}}

home 是 claude 跑起來時的 HOME（同一台機器上借另一個帳號的環境時不是登入帳號的家目錄）；
那台要先跑 `tools/install_remote.sh <名字>` 放好 hook 與開場腳本。
"""

import json
import re
import shlex
import subprocess
import threading
import time

from .. import config

LOCAL = "local"
# 機器名會放進 ssh 的遠端指令、也是 ps 參數裡認格子的字：只收簡單的字元
NAME_RE = re.compile(r"[A-Za-z0-9_.-]+")
# 連不上（逾時、ssh 255）之後這段時間內不再試、直接回 None：列表拿著 sessions 的鎖逐格讀紀錄，
# 一台斷線不能讓每一格都等滿逾時（推算，未驗證）
DOWN_S = 30.0
_down: dict[str, float] = {}
_down_lock = threading.Lock()


def load() -> dict[str, dict]:
    try:
        data = json.loads(config.HOSTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items()
            if NAME_RE.fullmatch(k) and k != LOCAL and isinstance(v, dict) and v.get("ssh") and v.get("projects")}


def names() -> list[str]:
    return sorted(load())


def get(name: str) -> dict | None:
    return load().get(name)


def ssh_opts() -> list[str]:
    """共用一條連線（ControlMaster）：列表每次都要讀別台的紀錄檔，每次重新握手要 0.3 秒。"""
    return ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/sr-ssh-%C", "-o", "ControlPersist=600",
            "-o", "ConnectTimeout=5", "-o", "BatchMode=yes"]


def run(ssh: str, cmd: str, timeout: float = 4, input: bytes | None = None) -> bytes | None:
    """在別台跑一行指令，回傳 stdout；連不上、逾時、結束碼不是 0 都回 None。
    連不上（逾時、ssh 自己的 255）記下來，DOWN_S 秒內同一台直接回 None。"""
    with _down_lock:
        if time.time() < _down.get(ssh, 0):
            return None
    try:
        r = subprocess.run(["ssh", *ssh_opts(), ssh, cmd], capture_output=True, timeout=timeout,
                           input=input if input is not None else b"")
    except (subprocess.TimeoutExpired, OSError):
        r = None
    if r is None or r.returncode == 255:
        with _down_lock:
            _down[ssh] = time.time() + DOWN_S
        return None
    with _down_lock:
        _down.pop(ssh, None)
    return r.stdout if r.returncode == 0 else None


def remote_isdir(host: dict, path: str) -> bool:
    return run(host["ssh"], f"test -d {shlex.quote(path)} && echo y") == b"y\n"


def put_upload(host: dict, name: str, data: bytes) -> str | None:
    """手機傳的照片放到那台（claude 在那台，讀不到這台的檔）；回傳那台的絕對路徑，失敗回 None。"""
    home = host.get("home")
    base = shlex.quote(home) if home else '"$HOME"'
    cmd = (f'd={base}/.session-remote/uploads && mkdir -p "$d" && cat > "$d"/{shlex.quote(name)} '
           f'&& printf %s "$d"/{shlex.quote(name)}')
    out = run(host["ssh"], cmd, timeout=30, input=data)
    return out.decode("utf-8", "replace") if out else None
