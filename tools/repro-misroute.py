"""送錯分頁的重現與回歸：找到目標分頁之後、送字之前，別的分頁關掉／目標自己關掉／視窗換前後順序。

用法：backend/.venv/bin/python tools/repro-misroute.py [backend 目錄]     （約 20 秒；三種都「沒送錯」結束碼 0）
      給舊版的 backend 目錄可以看它紅（2026-12-24 修之前三種都送到別格，而且回報成功）。

場地是官方 iTerm2（自己開、藏起來、跑完關掉），絕不碰 MyTerm；iTerm2 已經在跑就不做，免得動到使用者的分頁。
場地開著的這段時間，從 MyTerm 裡跑的 skills tools/iterm.mjs 會挑錯 app（它的 pgrep 看不到自己的祖先），所以跑完一定要關。
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "backend").resolve()))
TMP = tempfile.mkdtemp(prefix="sr-misroute-")
os.environ["SESSION_REMOTE_DATA"] = TMP
from app.repositories import iterm  # noqa: E402

iterm._app = lambda: iterm._OFFICIAL
GAP = 1.5   # 把「找到」與「送字」之間拉長到這麼久，其他原封不動
_run = subprocess.run


def osa(src, *args, js=False):
    r = _run(["osascript", *(["-l", "JavaScript"] if js else []), "-e", src, *args], capture_output=True, text=True, timeout=15)
    if r.returncode:
        raise RuntimeError(r.stderr.strip())
    return r.stdout.strip()


def tell(body, *args):
    return osa(f'on run a\ntell application "iTerm2"\n{body}\nend tell\nend run', *args)


def hide(pid):
    osa(f'ObjC.import("AppKit"); $.NSRunningApplication.runningApplicationWithProcessIdentifier({pid}).hide', js=True)


def scenario(mode):
    pids, ids, rx = {}, {}, {}

    def tab(name, win=None):
        rx[name] = Path(TMP) / f"{mode}.{name}"
        cmd = f"/bin/sh -c 'echo $$ > {rx[name]}.pid; exec cat > {rx[name]}'"
        if win is None:
            win, ids[name] = tell('set w to (create window with default profile command (item 1 of a))\n'
                                  'return (id of w as text) & " " & (id of current session of w)', cmd).split()
        else:
            ids[name] = tell(f'tell window id {win} to set t to (create tab with default profile command (item 1 of a))\n'
                             'return id of current session of t', cmd)
        return win

    w = tab("A"); tab("B", w); tab("C", w)
    if mode == "order":
        tab("D")
    time.sleep(0.5)
    for n in ids:
        pids[n] = int(Path(f"{rx[n]}.pid").read_text())
    target = "D" if mode == "order" else "B"

    def disturb():
        time.sleep(GAP / 2)
        if mode == "order":
            tell(f"select window id {w}")
        else:
            os.kill(pids["A" if mode == "close" else "B"], 9)   # 程式結束，分頁自己關

    def slow(args, **k):
        if args[0] == "osascript" and "tell s to write" in args[2]:
            args = [*args[:2], args[2].replace("tell s to write", f"delay {GAP}\ntell s to write"), *args[3:]]
        return _run(args, **k)

    th = threading.Thread(target=disturb)
    iterm.subprocess.run = slow
    try:
        th.start()
        iterm.write(ids[target], f"to-{target}\n")
        res = "回報成功"
    except iterm.ItermError as e:
        res = f"錯誤：{str(e)[-70:]}"
    finally:
        iterm.subprocess.run = _run
        th.join()
    time.sleep(0.4)
    got = {n: rx[n].read_text() for n in ids}
    for p in pids.values():
        try:
            os.kill(p, 9)
        except ProcessLookupError:
            pass
    # gone：目標關掉了，誰都不該收到、而且要報錯；其他兩種目標還在，一定要送到
    want = {n: f"to-{n}\n" if n == target and mode != "gone" else "" for n in ids}
    ok = got == want and (res == "回報成功") == (mode != "gone")
    print(f"{'過' if ok else '紅'}  {mode}：目標 {target}，{res}，各格收到 {got}")
    return ok


if _run(["pgrep", "-ax", "iTerm2"], capture_output=True).returncode == 0:
    sys.exit("iTerm2 已經在跑（可能是使用者開的），不做")
app = subprocess.Popen([str(iterm.BGRUN), iterm._OFFICIAL.exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
try:
    time.sleep(3)
    hide(app.pid)
    results = [scenario(m) for m in ("close", "gone", "order")]
finally:
    app.kill()
    app.wait()
sys.exit(0 if all(results) else 1)
