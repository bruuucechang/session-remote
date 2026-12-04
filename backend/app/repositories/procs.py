"""這台機器上正在跑的 claude 程序：在哪個 tty、哪個設定目錄（帳號）、工作目錄。"""

import json
import re
import shlex
import time
import os
import subprocess
from dataclasses import dataclass

from .. import config


@dataclass
class ClaudeProc:
    pid: int
    tty: str          # /dev/ttys003
    config_dir: str   # 空字串＝預設 ~/.claude
    cwd: str
    job: str = ""     # `claude attach <工作編號>`：這個分頁只是接上背景 session 的畫面，真的 claude 在別的 tty
    host: str = ""    # 不是空的＝分頁上是 ssh、claude 跑在那台（D6e1）；pid 是 ssh 的
    started: float = 0.0   # 別台的：這條 ssh 開始的時間（epoch 秒，精度 1 秒）；0＝不知道


def _run(args: list[str]) -> str:
    try:
        # errors="replace"：別的程序的參數可能不是合法 UTF-8（例如 printf %q 拆開的中文），整份解碼失敗會變成空字串，
        # 等於所有程序都看不到（2026-12-05 實測：ssh 分頁與 claude attach 一起消失）
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=5).stdout
    except Exception:
        return ""


def _cwd(pid: int) -> str:
    out = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:]
    return ""


def _config_dir(pid: int) -> str:
    # ps eww 只看得到自己這個使用者的程序環境變數；claude 都是自己開的，夠用
    m = re.search(r"\bCLAUDE_CONFIG_DIR=(\S+)", _run(["ps", "eww", "-o", "command=", "-p", str(pid)]))
    return m.group(1) if m else ""


_ATTACH = re.compile(r"(?:^|/)claude\s+attach\s+([0-9A-Za-z_-]+)")


# hooks/ssh-claude.sh 開的 ssh：遠端指令裡帶著 SESSION_REMOTE_HOST 與開場腳本後面的工作目錄
_REMOTE_HOST = re.compile(r"\bSESSION_REMOTE_HOST=(\S+)")
_REMOTE_DIR = re.compile(r"/remote-claude\.sh\s+(.*)")


def _all_args() -> dict[int, str]:
    args = {}
    for line in _run(["ps", "-axwwo", "pid=,args="]).splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            args[int(parts[0])] = parts[1]
    return args


def _attach_job(args: str) -> str:
    """`claude attach <編號>`（背景 session 接到看得見的分頁上）的工作編號。"""
    m = _ATTACH.search(args.split(" --", 1)[0])
    return m.group(1) if m else ""


def _etime_s(text: str) -> int | None:
    """ps 的 etime（[[dd-]hh:]mm:ss）換成秒；看不懂回 None。不用 lstart：它照語系印月份名。"""
    m = re.fullmatch(r"(?:(\d+)-)?(?:(\d+):)?(\d+):(\d+)", text.strip())
    if not m:
        return None
    d, h, mi, sec = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + sec


def _started(pid: int) -> float:
    e = _etime_s(_run(["ps", "-o", "etime=", "-p", str(pid)]))
    return time.time() - e if e is not None else 0.0


def _remote(args: str) -> tuple[str, str] | None:
    """(機器名, 那台的工作目錄)；不是 ssh-claude.sh 開的 ssh 回 None。"""
    m = _REMOTE_HOST.search(args)
    if not m:
        return None
    d = _REMOTE_DIR.search(args)
    cwd = ""
    if d:
        # ssh-claude.sh 用 printf %q 編過（空白變成「\ 」）：照 shell 的規則拆回第一個字
        try:
            cwd = (shlex.split(d.group(1)) or [""])[0]
        except ValueError:
            cwd = d.group(1).split()[0]
    return m.group(1), cwd


def job_session_ids(job: str, config_dir: str) -> set[str]:
    """背景工作 <設定目錄>/jobs/<編號>/state.json 記的 session id（/clear 之後會換，三個欄位都收）。讀不到回空集合。"""
    base = config_dir or os.path.join(os.path.expanduser("~"), ".claude")
    try:
        with open(os.path.join(base, "jobs", job, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return set()
    ids = {st.get("sessionId"), st.get("resumeSessionId")}
    if st.get("linkScanPath"):
        ids.add(os.path.splitext(os.path.basename(st["linkScanPath"]))[0])
    return {i for i in ids if isinstance(i, str) and i}


def list_claude() -> list[ClaudeProc]:
    out = _run(["ps", "-axo", "pid=,tty=,comm="])
    args = _all_args()
    procs = []
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or parts[1] in ("??", "-"):
            continue
        # 背景 session 會把程序名改成「claude bg-spare」之類：看第一個字
        comm = parts[2].strip().split(" ", 1)[0]
        pid = int(parts[0])
        tty = "/dev/" + parts[1]
        if comm in ("ssh", "/usr/bin/ssh"):
            remote = _remote(args.get(pid, ""))
            if remote:
                procs.append(ClaudeProc(pid=pid, tty=tty, config_dir="", cwd=remote[1], host=remote[0],
                                        started=_started(pid)))
            continue
        if comm != "claude" and not comm.endswith("/claude"):
            continue
        procs.append(ClaudeProc(pid=pid, tty=tty, config_dir=_config_dir(pid), cwd=_cwd(pid),
                                job=_attach_job(args.get(pid, ""))))
    return procs


def background_shells() -> dict[int, list[str]] | None:
    """每個程序底下的子程序指令（按父程序 pid）。一次 ps 全拿，判斷哪些算背景任務是 services 的事。
    ps 失敗（逾時）回 None：正常的 ps 至少列得出自己，空的一定是失敗，不能當成「沒有子程序」。"""
    out = _run(["ps", "-ww", "-axo", "ppid=,command="])
    if not out.strip():
        return None
    kids: dict[int, list[str]] = {}
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            kids.setdefault(int(parts[0]), []).append(parts[1])
    return kids


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


# 假資料模式：整組換成替身（UI 測試用，不碰真的 iTerm2／程序）
if config.FAKE:
    from . import fake as _fake
    list_claude = _fake.list_claude  # noqa: F811
    alive = _fake.alive  # noqa: F811
    background_shells = _fake.background_shells  # noqa: F811
