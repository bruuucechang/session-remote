"""Claude Code 的對話紀錄檔（<設定目錄>/projects/<編碼過的 cwd>/<session_id>.jsonl）。

這裡只負責讀出原始紀錄；要怎麼排成聊天畫面是 services/transcript.py 的事。
紀錄檔可以長到好幾 MB，所以按 (路徑) 快取、只讀新增的部分。
"""

import json
import shlex
import threading
import time
from pathlib import Path

from . import hosts

KEEP = {"user", "assistant", "custom-title"}

_cache: dict[str, dict] = {}
_lock = threading.Lock()


def _append(c: dict, data: bytes, size: int) -> None:
    c["offset"] = size
    lines = (c["partial"] + data).split(b"\n")
    c["partial"] = lines.pop()   # 最後一行可能還沒寫完
    for line in lines:
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("type") in KEEP or d.get("subtype") == "local_command":
            c["entries"].append(d)


def _fresh(key: str) -> dict:
    c = {"offset": 0, "entries": [], "partial": b"", "checked": 0.0}
    _cache[key] = c
    return c


def read(path: str) -> list[dict]:
    p = Path(path)
    try:
        size = p.stat().st_size
    except FileNotFoundError:
        return []
    with _lock:
        c = _cache.get(path)
        if c is None or size < c["offset"]:
            c = _fresh(path)
        if size > c["offset"]:
            with p.open("rb") as f:
                f.seek(c["offset"])
                data = f.read(size - c["offset"])
            _append(c, data, size)
        return list(c["entries"])


# 別台的紀錄檔（D6e1）：一次 ssh 拿「目前大小＋上次之後新增的部分」。列表每秒可能叫好幾次，
# 同一個檔 REMOTE_TTL 秒內只問一次（推算，未驗證：手機兩秒內看到新訊息就夠）
REMOTE_TTL = 2.0


def _ssh(ssh: str, cmd: str) -> bytes | None:
    return hosts.run(ssh, cmd)


def read_remote(ssh: str, path: str) -> list[dict]:
    """ssh 連不上時回上次讀到的（沒讀過就是空的），不丟例外：列表不能因為一台斷線整個壞掉。"""
    key = f"{ssh}:{path}"
    with _lock:
        c = _cache.get(key) or _fresh(key)
        if time.time() - c["checked"] < REMOTE_TTL:
            return list(c["entries"])
        c["checked"] = time.time()
        offset = c["offset"]
    q = shlex.quote(path)
    out = _ssh(ssh, f"wc -c < {q} && tail -c +{offset + 1} {q}")
    with _lock:
        c = _cache.get(key) or _fresh(key)
        if not out:
            return list(c["entries"])
        head, _, data = out.partition(b"\n")
        try:
            size = int(head.strip())
        except ValueError:
            return list(c["entries"])
        if size < offset:   # 檔案變短（被換掉）：從頭讀
            _fresh(key)   # checked＝0：下一次就從頭讀
            return []
        if c["offset"] == offset and size > offset:
            _append(c, data[:size - offset], size)
        return list(c["entries"])
