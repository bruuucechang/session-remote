"""「核對後才送」的實機測試：真的 Claude（haiku）、真的 iTerm2 分頁，逐一逼出該送到與不該送的情況。

用法：backend/.venv/bin/python tools/live-answer.py [情境…]     （全部約 2 分鐘；全過結束碼 0）

場地跟 repro-misroute.py 一樣是隱藏的官方 iTerm2（自己開、跑完關），絕不碰 MyTerm；iTerm2 已經在跑就不做。
狀態回報走自己的埠（5399），不進正式服務。場地開著時 skills 的 iterm.mjs 會挑錯 app，所以跑完一定要關。
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
PORT = "5399"
TMP = Path(tempfile.mkdtemp(prefix="sr-answer-"))
os.environ.update(SESSION_REMOTE_DATA=str(TMP), API_PORT=PORT, SESSION_REMOTE_TOKEN="t")
import uvicorn  # noqa: E402

from app.main import app as api  # noqa: E402
from app.repositories import iterm, transcripts  # noqa: E402
from app.services import answers, screen, sessions  # noqa: E402

iterm._app = lambda: iterm._OFFICIAL
BOX = Path.home() / "Projects/.uitest-sandbox/answer-live"
_run = subprocess.run
_write_if = iterm.write_if
results = []


def osa(src, *args, js=False):
    r = _run(["osascript", *(["-l", "JavaScript"] if js else []), "-e", src, *args], capture_output=True, text=True, timeout=15)
    if r.returncode:
        raise RuntimeError(r.stderr.strip())
    return r.stdout.strip()


def tell(body, *args):
    return osa(f'on run a\ntell application "iTerm2"\n{body}\nend tell\nend run', *args)


def until(test, what, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        hit = test()
        if hit:
            return hit
        time.sleep(0.3)
    raise RuntimeError(f"等不到：{what}\n{iterm.contents(C['tab'])[-1500:]}")


C = {}   # 測試格：tab、win、session


def rec():
    tty = tell('repeat with w in windows\nrepeat with t in tabs of w\nrepeat with s in sessions of t\n'
               'if id of s is (item 1 of a) then return tty of s\nend repeat\nend repeat\nend repeat', C["tab"])
    return sessions._state["sessions"].get(tty) or {}


def entries():
    return answers._main(transcripts.read(rec()["transcript_path"]))


def prompt_claude(text):
    """像人一樣直接打進去（不經過要測的程式）。"""
    n = len([e for e in entries() if e.get("type") == "assistant"]) if rec().get("transcript_path") else 0
    iterm.write(C["tab"], text)
    time.sleep(0.4)
    iterm.write_ascii(C["tab"], 13)
    return n


def idle_after(n):
    def ok():
        es = [e for e in entries() if e.get("type") == "assistant"]
        return len(es) > n and es[-1]["message"].get("stop_reason") == "end_turn" and rec().get("status") == "done" and es[-1]["uuid"]
    return until(ok, "回合結束")


def ask(text, tool="AskUserQuestion"):
    n = prompt_claude(text)

    def ok():
        for e in [e for e in entries() if e.get("type") == "assistant"][n:]:
            for b in e["message"]["content"]:
                if b.get("type") == "tool_use" and b["name"] == tool and not answers._result(entries(), b["id"]):
                    return b["id"]
    use = until(ok, tool)
    until(lambda: screen.parse_prompt(iterm.contents(C["tab"])), "選單")
    return use


def send(kind, ask_id, **k):
    body = {"kind": kind, "ask_id": ask_id, "text": "", "picks": [], "label": "", "fingerprint": "", **k}
    t = time.time()
    try:
        r = answers.answer(C["session"], body)["result"]
    except answers.NotSent as e:
        r = f"沒送：{e}"
    return r, round(time.time() - t, 1)


def check(name, ok, detail):
    others = {n: p.read_text() for n, p in C["others"].items()}
    ok = bool(ok) and not any(others.values())   # 別的分頁不准收到任何字
    results.append(ok)
    print(f"{'過' if ok else '紅'}  {name}：{detail}" + (f"｜別格收到 {others}" if any(others.values()) else ""), flush=True)


def between(action, nth=1):
    """第 nth 次「核對後送出」真的執行之前，先發生 action（把縫隙拉到最大）。"""
    count = [0]

    def slow(sid, keys, expect):
        count[0] += 1
        if count[0] == nth:
            action()
        return _write_if(sid, keys, expect)
    iterm.write_if = slow


def said_after(uuid):
    es = entries()
    i = next(i for i, e in enumerate(es) if e.get("uuid") == uuid)
    return [answers._said(e) for e in es[i + 1:] if e.get("type") == "user" and answers._said(e)]


def close_other():
    os.kill(C["pids"].pop("甲"), 9)
    time.sleep(0.5)


# ---------------------------------------------------------------- 情境（照順序跑，共用一個 Claude）


def s_text():
    a = idle_after(prompt_claude("只回一個字：好"))
    r = send("text", a, text="第一行：只回一個字「收」\n第二行，不要做別的")
    check("文字送到", r[0] == "delivered" and said_after(a)[0].startswith("第一行"), r)
    n = len([e for e in entries() if e.get("type") == "assistant"])
    if not rec().get("status") == "done":
        idle_after(n - 1)
    r = send("text", a, text="再送一次")
    check("同一題再送一次", r[0].startswith("沒送"), r)


def s_draft():
    a = idle_after(prompt_claude("只回一個字：好"))
    iterm.write(C["tab"], "我打到一半")
    time.sleep(0.5)
    r = send("text", a, text="不該送出")
    box = screen.input_box(iterm.contents(C["tab"]))["text"]
    check("原本就有草稿", r[0].startswith("沒送") and box == "我打到一半" and not said_after(a), (*r, f"框裡還是「{box}」"))
    for _ in "我打到一半":
        iterm.write_ascii(C["tab"], 127)


def s_text_changed():
    a = idle_after(prompt_claude("只回一個字：好"))
    between(lambda: (prompt_claude("我自己先打了：只回一個字「嗯」"), time.sleep(1.5)))
    r = send("text", a, text="不該送出")
    check("文字送出前一刻，使用者自己先回了", r[0].startswith("沒送") and said_after(a) == ["我自己先打了：只回一個字「嗯」"], r)
    time.sleep(3)


def s_choice():
    q = ask("呼叫 AskUserQuestion 問一題單選：question「先吃哪個？」header「先後」選項 飯、麵。答完只回 OK。")
    r = send("choice", q, picks=[{"labels": ["麵"], "other": ""}])
    check("單選送到", r[0] == "delivered", (*r, answers._result(entries(), q)["toolUseResult"]["answers"]))
    time.sleep(3)
    q = ask("呼叫一次 AskUserQuestion 問三題：第一題 question「要哪個顏色？」header「顏色」單選 選項 紅、綠；第二題 question「要哪些水果？」"
            "header「水果」multiSelect true 選項 蘋果、香蕉、芭樂；第三題 question「幾點？」header「時間」單選 選項 早上、晚上。答完只回 OK。")
    r = send("choice", q, picks=[{"labels": ["綠"], "other": ""}, {"labels": ["蘋果", "芭樂"], "other": "鳳梨 pineapple"},
                                 {"labels": [], "other": "半夜"}])
    done = answers._result(entries(), q)
    check("三題（單選、複選＋自訂、自訂）送到", r[0] == "delivered", (*r, done and done["toolUseResult"]["answers"]))
    time.sleep(3)


def s_choice_changed():
    q = ask("呼叫 AskUserQuestion 問一題單選：question「搭什麼？」header「交通」選項 火車、公車。使用者答完之後，馬上再呼叫一次 AskUserQuestion "
            "問另一題單選：question「真的要刪除嗎？」header「刪除」選項 刪除、保留。最後只回 OK。")

    def someone_answers():
        iterm.write(C["tab"], "2")
        until(lambda: "真的要刪除嗎" in (screen.menu_block(iterm.contents(C["tab"])) or ""), "下一題")
    between(someone_answers)
    r = send("choice", q, picks=[{"labels": ["火車"], "other": ""}])
    iterm.write_if = _write_if
    block = screen.menu_block(iterm.contents(C["tab"])) or ""
    check("按下去前一刻，問題換成別題", r[0].startswith("沒送") and "真的要刪除嗎" in block, (*r, "刪除那題還開著沒被按到"))
    r = send("choice", q, picks=[{"labels": ["火車"], "other": ""}])
    check("拿舊問題的答案再送", r[0].startswith("沒送") and "真的要刪除嗎" in screen.menu_block(iterm.contents(C["tab"])), r)
    iterm.write(C["tab"], "2")
    time.sleep(4)


def s_permission():
    q = ask("用 Bash 執行 touch a-ok.txt ，然後只回 OK。", "Bash")
    seen = answers.look(C["session"])
    r = send("permission", q, label="Yes", fingerprint="0" * 16)
    check("權限提示：指紋不對", r[0].startswith("沒送"), r)
    r = send("permission", q, label="Yes", fingerprint=seen["fingerprint"])
    until(lambda: (BOX / "a-ok.txt").exists(), "a-ok.txt", 10)
    check("權限提示：同意", r[0] == "delivered" and "touch a-ok.txt" in seen["text"], (*r, seen["options"]))
    time.sleep(3)


def s_order():
    a = idle_after(prompt_claude("只回一個字：好"))
    between(lambda: (tell(f"select window id {C['win2']}"), close_other()))
    r = send("text", a, text="只回一個字：到")
    check("送出前一刻，視窗換順序、左邊的分頁關掉", r[0] == "delivered" and said_after(a) == ["只回一個字：到"], r)
    time.sleep(4)


def s_gone():
    a = idle_after(prompt_claude("只回一個字：好"))
    pid = rec()["pid"]

    def kill():
        os.kill(pid, 9)
        time.sleep(1)
    between(kill, nth=2)   # 字已經打進去，按 Enter 前 Claude 死掉，分頁變回 shell
    r = send("text", a, text="touch should-not-exist.txt")
    time.sleep(1)
    check("按 Enter 前一刻 Claude 結束、變回 shell", r[0].startswith("沒送") and not (BOX / "should-not-exist.txt").exists(), r)
    r = send("text", a, text="touch should-not-exist.txt")
    time.sleep(0.5)
    check("Claude 已經不在", r[0].startswith("沒送") and not (BOX / "should-not-exist.txt").exists(), r)


ALL = {k[2:]: v for k, v in list(globals().items()) if k.startswith("s_")}


def setup():
    (BOX / ".claude").mkdir(parents=True, exist_ok=True)
    for f in ("a-ok.txt", "should-not-exist.txt"):
        (BOX / f).unlink(missing_ok=True)
    hook = lambda ev: [{"hooks": [{"type": "command", "command": f"SESSION_REMOTE_PORT={PORT} node {ROOT}/hooks/report.mjs {ev}"}]}]
    (BOX / ".claude/settings.json").write_text(json.dumps({
        "permissions": {"defaultMode": "default", "ask": ["Bash(touch:*)"]},
        "hooks": {ev: hook(ev) for ev in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Notification", "Stop", "SessionEnd")}}))
    C["others"], C["pids"] = {}, {}

    def cat(name, win=None):
        f = TMP / name
        cmd = f"/bin/sh -c 'echo $$ > {f}.pid; exec cat > {f}'"
        if win is None:
            win = tell('set w to (create window with default profile command (item 1 of a))\nreturn id of w as text', cmd)
        else:
            tell(f'tell window id {win} to create tab with default profile command (item 1 of a)', cmd)
        time.sleep(0.4)
        C["others"][name], C["pids"][name] = f, int(Path(f"{f}.pid").read_text())
        return win
    C["win"] = cat("甲")
    C["tab"] = tell(f'tell window id {C["win"]} to set t to (create tab with default profile command "/bin/zsh -f")\nreturn id of current session of t')
    cat("乙", C["win"])
    C["win2"] = cat("丙")
    time.sleep(0.5)
    iterm.write(C["tab"], f"cd {BOX} && env -u CLAUDECODE -u CLAUDE_CONFIG_DIR claude --model haiku --setting-sources project,local\n")

    def ready():
        text = iterm.contents(C["tab"])
        if "Yes, I trust this folder" in text:
            iterm.write_seq(C["tab"], "[B")
            time.sleep(0.3)
            iterm.write_ascii(C["tab"], 13)
            time.sleep(1)
        return (screen.input_box(text) or {}).get("mode") == "❯" and "Claude Code" in text and rec().get("session_id")
    C["session"] = until(ready, "Claude 開好", 40)


def servers():
    """官方 iTerm2 的背景程序（MyTerm 的在別的資料夾，比對不到）。主程式關掉它也不會跟著走。"""
    out = _run(["pgrep", "-f", f"^{Path.home()}/Library/Application Support/iTerm2/iTermServer-"], capture_output=True, text=True).stdout
    return {int(p) for p in out.split()}


def reap(pid):
    """先收底下的分頁再收它自己。"""
    for kid in _run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split():
        reap(int(kid))
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        pass


def main():
    if _run(["pgrep", "-ax", "iTerm2"], capture_output=True).returncode == 0:
        sys.exit("iTerm2 已經在跑（可能是使用者開的），不做")
    before = servers()
    server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", port=int(PORT), log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    app = subprocess.Popen([str(iterm.BGRUN), iterm._OFFICIAL.exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        time.sleep(3)
        osa(f'ObjC.import("AppKit"); $.NSRunningApplication.runningApplicationWithProcessIdentifier({app.pid}).hide', js=True)
        setup()
        for name in sys.argv[1:] or ALL:
            iterm.write_if = _write_if
            try:
                ALL[name]()
            except Exception as e:   # 一個情境壞了照樣收場地
                check(name, False, f"{type(e).__name__}：{e}")
    finally:
        app.kill()
        app.wait()
        for p in C.get("pids", {}).values():
            try:
                os.kill(p, 9)
            except ProcessLookupError:
                pass
        for p in servers() - before:   # 只收這次開出來的
            reap(p)
    print(f"{sum(results)} 過、{len(results) - sum(results)} 紅")
    sys.exit(0 if results and all(results) else 1)


main()
