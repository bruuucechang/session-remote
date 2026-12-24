"""iTerm2 的腳本介面（AppleScript）。

為什麼是 iTerm2 不是 Terminal.app：iTerm2 的 `write text` 能把字送進**背景**的分頁，
不會把視窗拉到前面（2026-10-16 實測，前景 app 全程不變）。Terminal.app 只能模擬鍵盤，
一定會搶畫面。

字串一律走 argv 傳進 AppleScript，不拼進腳本原文——拼的話引號與反斜線要自己跳脫，
漏一個就是把使用者的字變成 AppleScript 語法錯誤。
"""

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .. import config

TIMEOUT = 10
# 啟動會開視窗的程式又不搶畫面（見 skills 的 tools/bgrun 檔頭）
BGRUN = Path.home() / ".claude/skills/home/claude/tools/bgrun"


class ItermError(RuntimeError):
    """maybe：動作可能已經送到了（逾時、原因不明）；False＝確定沒做（分頁不見了、參照失效）。"""

    def __init__(self, msg: str, maybe: bool = False):
        super().__init__(msg)
        self.maybe = maybe


# 2026-11-29 起平常用自編版 MyTerm（~/Projects/iterm2-ime），官方 iTerm2 並存當備用；兩個的程式名、
# AppleScript 名、bundle id 都不同。挑法跟 skills 的 tools/iterm.mjs 一樣：裝了 MyTerm 就對它，
# 只有官方版在跑、MyTerm 沒在跑時才對官方版。每次呼叫重挑（使用者可能中途換 app）。
MYTERM = Path("/Applications/MyTerm.app")


@dataclass(frozen=True)
class _App:
    name: str     # 程序名與 AppleScript 的 tell application
    exe: str
    bundle: str


_MY = _App("MyTerm", str(MYTERM / "Contents/MacOS/MyTerm"), "com.bruuucemac.myterm")
_OFFICIAL = _App("iTerm2", "/Applications/iTerm.app/Contents/MacOS/iTerm2", "com.googlecode.iterm2")


def _pgrep(name: str) -> bool:
    # 用 call 不用 run：測試會換掉 subprocess.run 來數 osascript 的呼叫次數
    # -a：連自己的祖先也算。從 MyTerm 的分頁裡跑時 MyTerm 就是祖先，預設不列、會誤判成沒在跑（2026-12-24 實測）
    return subprocess.call(["pgrep", "-ax", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def _app() -> _App:
    if MYTERM.exists() and (_pgrep(_MY.name) or not _pgrep(_OFFICIAL.name)):
        return _MY
    return _OFFICIAL


@dataclass
class ItermSession:
    id: str
    tty: str
    name: str


def _osa(script: str, *args: str, retry: bool = True, app: "_App | None" = None) -> str:
    # 「Invalid index (-1719)」「Can’t get (-1728)」：找分頁時剛好有別的分頁開、關或換位置，參照失效（2026-10-26 真機實測：
    # 按信任資料夾、關分頁各撞到一次）。參照解不開＝動作沒有做，重找一次是安全的。只有「先找、找到才動作、動作完就 return」的腳本（_FIND、_LIST）可以重試；
    # 開新分頁（_NEW）可能已經開了分頁或送了指令才出錯，重試會多開一個、指令再跑一次，所以 retry=False
    # 呼叫端已經挑過（例如剛確認它在跑）就沿用，不重挑：中間換了 app 會去叫一個沒開的、把它啟動起來
    script = script.replace('tell application "iTerm2"', f'tell application "{(app or _app()).name}"')
    for attempt in range(3):
        try:
            r = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired as e:
            # 最常見的成因：iTerm2 卡在一個對話框上（第一次啟動的語系提示就是這樣）
            raise ItermError("iTerm2 沒回應（可能卡在對話框）", maybe=True) from e
        if r.returncode == 0:
            return r.stdout.rstrip("\n")
        stale = "(-1719)" in r.stderr or "(-1728)" in r.stderr
        if not stale or attempt == 2 or not retry:
            raise ItermError(r.stderr.strip() or "osascript 失敗", maybe=not (stale or NO_TAB in r.stderr or CHANGED in r.stderr))
        time.sleep(0.2)


def is_running() -> bool:
    return _pgrep(_app().name)


# 為什麼先 `get` 一份快照：`repeat with s in sessions of t` 的 s 是「第 i 個視窗的第 j 個分頁的第 k 格」，每次用都重新照順序定位。
# 比對完 id 到送字之間，別的分頁關掉、目標自己關掉、或視窗換了前後順序，字就送進別格，而且回報成功（2026-12-24 三種都重現，
# tools/repro-misroute.py）。`get` 出來的是「session id X of tab n of window id W」：位置變了就解不開、報 -1728，不會送錯。
# 取出參照要用 `item k of t`：`contents of r` 在這裡是「那格的畫面文字」。
# 注意：在 tell iTerm2 裡面 `tab` 是 iTerm2 的「分頁」類別，不是 tab 字元，所以先在外面存起來
_LIST = '''
set out to ""
set sep to (ASCII character 9)
tell application "iTerm2"
  repeat with w in (get sessions of tabs of windows)
    repeat with t in w
      repeat with k from 1 to count of t
        set s to item k of t
        set out to out & (id of s) & sep & (tty of s) & sep & (name of s) & linefeed
      end repeat
    end repeat
  end repeat
end tell
return out
'''


def list_sessions() -> list[ItermSession]:
    # iTerm2 沒開時不要叫它——AppleScript 會把它啟動起來
    app = _app()
    if not _pgrep(app.name):
        return []
    out = _osa(_LIST, app=app)
    sessions = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1].startswith("/dev/"):
            sessions.append(ItermSession(id=parts[0], tty=parts[1], name="\t".join(parts[2:])))
    return sessions


NO_TAB = "找不到 iTerm2 分頁"
_FIND = '''
on run argv
  set sid to item 1 of argv
  tell application "iTerm2"
    repeat with w in (get sessions of tabs of windows)
      repeat with t in w
        repeat with k from 1 to count of t
          set s to item k of t
          if id of s is sid then
            %s
          end if
        end repeat
      end repeat
    end repeat
  end tell
  error "找不到 iTerm2 分頁 " & sid
end run
'''


def write(session_id: str, text: str) -> None:
    """原樣送字，不加換行。"""
    _osa(_FIND % 'tell s to write text (item 2 of argv) newline NO\n            return ""', session_id, text)


CHANGED = "畫面已經換了"


def write_if(session_id: str, text: str, expect: str) -> None:
    """畫面上還有 expect 這一段才送 text：核對與送出在同一次腳本裡，中間只差幾毫秒。沒有就丟 ItermError(CHANGED)，確定沒送。

    expect 是 contents() 拿到的原文的一段（換行是 LF，2026-12-24 實測）。
    """
    body = f'''set seen to contents of s
            considering case
              if seen does not contain (item 3 of argv) then error "{CHANGED}"
            end considering
            tell s to write text (item 2 of argv) newline NO
            return ""'''
    _osa(_FIND % body, session_id, text, expect)


def write_ascii(session_id: str, code: int) -> None:
    _osa(_FIND % f'tell s to write text (ASCII character {code}) newline NO\n            return ""', session_id)


def write_seq(session_id: str, seq: str) -> None:
    """ESC 開頭的控制序列（方向鍵等）：ESC 與後半段要放在同一次 write，分開送會被當成單獨的 Esc。"""
    _osa(_FIND % 'tell s to write text ((ASCII character 27) & (item 2 of argv)) newline NO\n            return ""', session_id, seq)


def close(session_id: str) -> None:
    """關掉這個分頁（裡面只剩 shell 時用；還有程式在跑的話 iTerm2 可能跳確認框）。"""
    _osa(_FIND % 'close s\n            return ""', session_id)


def contents(session_id: str) -> str:
    return _osa(_FIND % "return contents of s", session_id)


_NEW = '''
on run argv
  tell application "iTerm2"
    -- iTerm2 被隱藏或不在前面時 current window 是 missing value，所以用 first window
    if (count of windows) is 0 then
      set s to current session of (create window with default profile)
    else
      tell first window to set t to (create tab with default profile)
      set s to current session of t
    end if
    delay 0.5
    tell s to write text (item 1 of argv)
    return (id of s)
  end tell
end run
'''


def new_tab(command: str) -> str:
    """開一個新分頁跑指令，回傳分頁 id。iTerm2 沒開的話先在背景開。"""
    if not is_running():
        subprocess.Popen(
            [str(BGRUN), _app().exe],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        for _ in range(30):
            time.sleep(0.5)
            if is_running():
                break
        time.sleep(2)
    prev = _frontmost()
    sid = _osa(_NEW, command, retry=False)
    # iTerm2 開新視窗／分頁會把自己拉到最前面（2026-10-16 實測，前一刻 iTerm2 被隱藏時才不會）。
    # 原本在前面的不是 iTerm2 的話就切回去——跟 skills 的 tools/bgrun 同一招（Apple Event activate）。
    if prev and prev != _app().bundle:
        time.sleep(0.3)
        _restore(prev)
    return sid


def _frontmost() -> str:
    try:
        return subprocess.run(
            ["osascript", "-l", "JavaScript", "-e",
             'ObjC.import("AppKit"); $.NSWorkspace.sharedWorkspace.frontmostApplication.bundleIdentifier.js'],
            capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def _restore(bundle_id: str) -> None:
    try:
        subprocess.run(["osascript", "-l", "JavaScript", "-e", f"Application({bundle_id!r}).activate()"],
                       capture_output=True, timeout=5)
    except Exception:
        pass


# 假資料模式：整組換成替身（UI 測試用，不碰真的 iTerm2／程序）
if config.FAKE:
    from . import fake as _fake
    is_running = _fake.is_running  # noqa: F811
    list_sessions = _fake.list_sessions  # noqa: F811
    write = _fake.write  # noqa: F811
    write_if = _fake.write_if  # noqa: F811
    write_ascii = _fake.write_ascii  # noqa: F811
    write_seq = _fake.write_seq  # noqa: F811
    close = _fake.close  # noqa: F811
    contents = _fake.contents  # noqa: F811
    new_tab = _fake.new_tab  # noqa: F811
