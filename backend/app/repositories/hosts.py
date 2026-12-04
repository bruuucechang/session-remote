"""別台機器的清單（D6e1）：Air 的 MyTerm 一格跑 `ssh -t <別台>`，claude 跑在那台、吃那台的記憶體。

設定檔 `config.HOSTS_FILE`（JSON）：

    {"<名字>": {"ssh": "<ssh 別名>", "home": "<那台的帳號家目錄>", "projects": "<那台的專案根目錄>"}}

home 是 claude 跑起來時的 HOME（同一台機器上借另一個帳號的環境時不是登入帳號的家目錄）；
那台要先跑 `tools/install_remote.sh <名字>` 放好 hook 與開場腳本。
"""

import json
import shlex
import subprocess

from .. import config

LOCAL = "local"


def load() -> dict[str, dict]:
    try:
        data = json.loads(config.HOSTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("ssh") and v.get("projects")}


def names() -> list[str]:
    return sorted(load())


def get(name: str) -> dict | None:
    return load().get(name)


def ssh_opts() -> list[str]:
    """共用一條連線（ControlMaster）：列表每次都要讀別台的紀錄檔，每次重新握手要 0.3 秒。"""
    return ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/sr-ssh-%C", "-o", "ControlPersist=600",
            "-o", "ConnectTimeout=5", "-o", "BatchMode=yes"]


def run(ssh: str, cmd: str, timeout: float = 8) -> bytes | None:
    """在別台跑一行指令，回傳 stdout；連不上、逾時、結束碼不是 0 都回 None。"""
    try:
        r = subprocess.run(["ssh", *ssh_opts(), ssh, cmd], capture_output=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return r.stdout if r.returncode == 0 else None


def remote_isdir(host: dict, path: str) -> bool:
    return run(host["ssh"], f"test -d {shlex.quote(path)} && echo y") == b"y\n"
