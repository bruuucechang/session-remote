"""核對後才送的回覆（office 常駐總覽用）。手機那邊的 actions.reply／press 照舊。

呼叫的人說「回答的是哪個 Claude 對話的哪個問題」，這裡每一步都對過才按：
  1. 重掃分頁：這個對話還在某一格、程序還活著
  2. 對話紀錄：那個問題還沒被回答、後面沒有新的訊息
  3. 畫面：開著的就是那一題（文字型則是空的輸入框）
  4. 按鍵跟「畫面還是剛才那樣」在同一次腳本裡核對（iterm.write_if）
送完看對話紀錄有沒有出現這個答案，有才算 delivered。

NotSent＝Claude 確定沒收到這個答案；result "unknown"＝不確定。**不自動重送。**

問題的身分（ask_id）：選項與權限是 tool_use id；文字是主線最後一則 assistant 紀錄的 uuid。
畫面格式照 Claude Code v2.1.358 實測（2026-12-24），認不出來一律當成不合、不送。
"""

import hashlib
import re
import threading
import time

from ..repositories import iterm, procs, transcripts
from . import screen, sessions

STEP = 3.0        # 按一下之後等畫面變成下一步
DELIVER = 10.0    # 送出後等對話紀錄出現
POLL = 0.2
PASTE = 0.35      # 打完字到按 Enter 至少隔這麼久：太快會被當成同一次貼上，Enter 變成換行
MAX_TEXT = 2000   # 再長輸入框會捲動，核對不到全文
ENTER, BACKSPACE, DOWN, UP = "\r", "\x7f", "\x1b[B", "\x1b[A"
SUBMIT, CANCEL = "Submit answers", "Cancel"


class NotSent(Exception):
    pass


class _Unsure(Exception):
    """某一下按鍵不確定有沒有進去。"""


_busy: set[str] = set()
_busy_lock = threading.Lock()


# ---------------------------------------------------------------- 對話紀錄


def _content(e: dict) -> list:
    c = (e.get("message") or {}).get("content")
    return [{"type": "text", "text": c}] if isinstance(c, str) else [b for b in c or [] if isinstance(b, dict)]


def _said(e: dict) -> str:
    return "\n".join(b.get("text", "") for b in _content(e) if b.get("type") == "text").strip()


def _main(entries: list[dict]) -> list[dict]:
    return [e for e in entries if not e.get("isSidechain")]


def _find_tool(entries: list[dict], ask_id: str) -> dict | None:
    for e in reversed(entries):
        if e.get("type") == "assistant":
            for b in _content(e):
                if b.get("type") == "tool_use" and b.get("id") == ask_id:
                    return b
    return None


def _result(entries: list[dict], ask_id: str) -> dict | None:
    """這個工具呼叫的結果那一筆紀錄。"""
    for e in reversed(entries):
        if e.get("type") == "user" and any(b.get("type") == "tool_result" and b.get("tool_use_id") == ask_id for b in _content(e)):
            return e
    return None


def _user_turns_after(entries: list[dict], ask_id: str) -> list[str] | None:
    """文字型：最後一則 assistant 之後的使用者訊息；ask_id 已經不是最後一則（或還在做事）回 None。"""
    last = next((i for i in range(len(entries) - 1, -1, -1) if entries[i].get("type") == "assistant"), None)
    if last is None or entries[last].get("uuid") != ask_id:
        return None
    turns: list[str] = []
    for e in entries[last + 1:]:
        if e.get("subtype") == "local_command":
            if turns and turns[-1].startswith("<command-"):
                turns.pop()   # /model 這類本機指令沒有開始新的一輪
            continue
        if e.get("type") != "user":
            continue
        text = _said(e)
        if text.startswith(("<local-command", "<bash-")):
            if turns and turns[-1].startswith("<command-") and not e.get("isMeta"):
                turns.pop()
            continue
        # 機制塞的提醒不算；Stop hook 退回與別的 session 送來的會讓它接著做，算
        if not text or text.startswith("[Request interrupted") or (
                e.get("isMeta") and not text.startswith(("Stop hook feedback", "Another Claude session sent"))):
            continue
        turns.append(text)
    return turns


# ---------------------------------------------------------------- 一格


class _Pane:
    def __init__(self, claude_session: str):
        try:
            hit = sessions.locate(claude_session)
        except iterm.ItermError as e:
            raise NotSent(f"問不到終端機，沒有送出：{e}") from e
        if not hit:
            raise NotSent("找不到這個工作的分頁（關掉了，或已經換成別的對話）")
        if not hit["path"]:
            raise NotSent("這一格還沒有對話紀錄，核對不了")
        self.session, self.id, self.pids, self.path, self.tty = claude_session, hit["id"], hit["pids"], hit["path"], hit["real_tty"]
        self.submitted = False   # 最後那一鍵按出去了：之後讀不到畫面不能再說「沒有送出」

    def entries(self) -> list[dict]:
        return _main(transcripts.read(self.path))

    def contents(self) -> str:
        try:
            return iterm.contents(self.id)
        except iterm.ItermError as e:
            if self.submitted:
                raise _Unsure(str(e)) from e
            raise NotSent(f"讀不到那一格的畫面：{e}") from e

    def check_alive(self) -> None:
        if not all(procs.alive(p) for p in self.pids):
            raise NotSent("那一格的 Claude 已經結束了")
        if sessions.current_session(self.tty) != self.session:
            raise NotSent("那一格已經換成別的對話了")

    def send(self, keys: str, expect: str, final: bool = False) -> None:
        self.check_alive()
        try:
            iterm.write_if(self.id, keys, expect)
        except iterm.ItermError as e:
            if e.maybe:
                raise _Unsure(str(e)) from e
            raise NotSent("畫面剛剛換了，沒有送出" if iterm.CHANGED in str(e) else f"送不進那一格：{e}") from e
        self.submitted = final

    def wait(self, test, seconds: float):
        """重讀畫面直到 test(畫面) 有東西；等不到回 None。"""
        end = time.monotonic() + seconds
        while True:
            hit = test(self.contents())
            if hit or time.monotonic() >= end:
                return hit
            time.sleep(POLL)


def _wait_entries(pane: _Pane, test, seconds: float):
    end = time.monotonic() + seconds
    while True:
        hit = test(pane.entries())
        if hit or time.monotonic() >= end:
            return hit
        time.sleep(POLL)


# ---------------------------------------------------------------- 文字


def _empty_box(pane: _Pane) -> dict:
    """確認輸入框是空的，回那個框。框裡有字時按一個空格試：灰色建議字會消失，真的草稿不會。空格一定收回來。"""
    text = pane.contents()
    if screen.parse_prompt(text):
        raise NotSent("那一格正開著選單，不是在等你打字")
    if screen.is_busy(text):
        raise NotSent("它又開始做事了，沒有送出")
    box = screen.input_box(text)
    if not box or box["mode"] != "❯":
        raise NotSent("認不出那一格的輸入框，請到分頁裡回")
    if not box["text"]:
        return box
    pane.send(" ", box["raw"])
    gone = pane.wait(lambda t: (b := screen.input_box(t)) and not b["text"] and b, 0.8)
    now = gone or screen.input_box(pane.contents())
    if now:
        pane.send(BACKSPACE, now["raw"])
    if not gone:
        raise NotSent("那一格的輸入框裡有打到一半的字，沒有送出")
    # 收回空格之後灰字可能又出來，拿穩定下來的樣子當核對基準
    time.sleep(POLL)
    after = screen.input_box(pane.contents())
    if not after or after["text"] not in ("", box["text"]):
        raise NotSent("那一格的輸入框剛剛有人在打字，沒有送出")
    return after


def _still_open(pane: _Pane, ask_id: str) -> None:
    turns = _user_turns_after(pane.entries(), ask_id)
    if turns is None:
        raise NotSent("它後來又說了別的，問題已經換了")
    if turns:
        raise NotSent("這個問題已經有人回了")


def _holds(box: dict | None, want: str) -> bool:
    if not box:
        return False
    got = screen.squash(box["text"])
    return got == want or (box["clipped"] and len(got) > 50 and want.endswith(got))


def _text(pane: _Pane, ask_id: str, text: str) -> str:
    text = _clean(text)
    if text[0] in "/!":
        raise NotSent("開頭是 / 或 ! 會變成執行指令，請在前面加個字")
    _still_open(pane, ask_id)
    pane.send(text, _empty_box(pane)["raw"])
    time.sleep(PASTE)
    want = screen.squash(text)
    box = pane.wait(lambda t: (b := screen.input_box(t)) and _holds(b, want) and b, STEP)
    if not box:
        raise NotSent("字打進去後跟畫面對不上，沒有按送出；字可能還留在那一格的輸入框裡")
    _still_open(pane, ask_id)
    pane.send(ENTER, box["raw"], final=True)

    def arrived(entries):
        i = next((i for i, e in enumerate(entries) if e.get("uuid") == ask_id), None)
        return i is not None and any(e.get("type") == "user" and screen.squash(_said(e)) == want for e in entries[i + 1:])
    if _wait_entries(pane, arrived, DELIVER):
        return "delivered"
    if _holds(screen.input_box(pane.contents()), want):
        raise NotSent("按了送出但字還留在那一格的輸入框裡，沒有送出去")
    return "unknown"


def _clean(text: str) -> str:
    # 控制字元會被當成按鍵（Esc、Ctrl-C），一律拿掉；Tab 換成空格
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = "".join(c for c in text if c == "\n" or (c.isprintable() or ord(c) > 0x9F)).strip()
    if not text:
        raise NotSent("沒有內容")
    if len(text) > MAX_TEXT:
        raise NotSent(f"太長了（上限 {MAX_TEXT} 字），請到分頁裡回")
    return text


# ---------------------------------------------------------------- 選項題


# v2.1.358 的選單把題目畫成引言，每一行開頭有「│ 」。題目短時它在最前面、不礙事；題目長到換行，
# 它就夾在字中間，整段比不到（2026-12-26 mini 兩格 24×118 的長題目都因此送不出去）。比題目前先拿掉每行開頭那一個
_GUTTER = re.compile(r"^(\s*)│ ?", re.M)


def _match(text: str, q: dict) -> dict | None:
    """畫面上開著的是不是 q 這一題。是就回 {prompt, block}。"""
    prompt, block = screen.parse_prompt(text), screen.menu_block(text)
    if not prompt or not block or prompt.get("review") is not None:
        return None
    want = [screen.squash(o.get("label", "")) for o in q.get("options") or []]
    opts = prompt["options"]
    # 標籤太長會換行，畫面上那一行只是開頭；後面一定緊接著「Type something」那一項
    if len(opts) <= len(want) or bool(q.get("multiSelect")) != bool(prompt.get("submit_key")):
        return None
    if [o["key"] for o in opts[:len(want)]] != [str(i + 1) for i in range(len(want))] or prompt["type_key"] != str(len(want) + 1):
        return None
    if not all(o["label"] and w.startswith(screen.squash(o["label"])) for o, w in zip(opts, want)):
        return None
    plain = lambda s: "".join(c for c in screen.squash(s) if c not in "*_`")
    if plain(q.get("question", "")) not in plain(_GUTTER.sub(r"\1", block)):
        return None
    return {"prompt": prompt, "block": block}


def _check_picks(questions: list[dict], picks: list[dict]) -> None:
    if not questions or len(picks) != len(questions):
        raise NotSent("每一題都要選")
    for q, p in zip(questions, picks):
        labels = [o.get("label") for o in q.get("options") or []]
        if len(labels) > 8 or len(set(labels)) != len(labels):
            raise NotSent("這一題的選項認不準，請到分頁裡回")
        if any(l not in labels for l in p["labels"]) or len(set(p["labels"])) != len(p["labels"]):
            raise NotSent("沒有這個選項，重新整理再選一次")
        n = len(p["labels"]) + bool(p["other"])
        if n == 0 or (n > 1 and not q.get("multiSelect")):
            raise NotSent("每一題都要選" if n == 0 else "這一題只能選一個")


def _type_other(pane: _Pane, hit: dict | None, q: dict, other: str) -> dict:
    """在 Type something 那一行打字；回打完之後的畫面。hit：游標已經在那一行的畫面，沒移到是 None。"""
    if not hit:
        raise NotSent("游標沒有移到可以打字的那一行")
    key = hit["prompt"]["type_key"]
    on_row = lambda t, label: (h := _shape(t, q)) and h["prompt"]["selected"] == key and label(_typed(h)) and h
    if not screen.squash(_typed(hit)).startswith(screen.squash(screen.TYPE_SOMETHING[0])):
        raise NotSent("那一題的自訂答案已經有字了，請到分頁裡回")
    pane.send(other, hit["block"])
    time.sleep(PASTE)
    want = screen.squash(other)
    now = pane.wait(lambda t: on_row(t, lambda l: screen.squash(l) == want), STEP)
    if not now:
        raise NotSent("自訂答案打進去後跟畫面對不上，沒有交出去")
    return now


def _shape(text: str, q: dict) -> dict | None:
    """打過字之後「Type something」變成那段字；複選靠 Submit 上面那一行、單選靠第幾項認。"""
    n = len(q["options"])
    prompt, block = screen.parse_prompt(text), screen.menu_block(text)
    if not prompt or not block or len(prompt["options"]) <= n:
        return None
    prompt = {**prompt, "type_key": str(n + 1)}
    return {"prompt": prompt, "block": block}


def _typed(hit: dict) -> str:
    return next(o["label"] for o in hit["prompt"]["options"] if o["key"] == hit["prompt"]["type_key"])


def _one(pane: _Pane, q: dict, pick: dict, nth: str) -> None:
    hit = pane.wait(lambda t: _match(t, q), STEP)
    if not hit:
        raise NotSent(f"畫面上不是{nth}題，沒有交出去，請到分頁裡看")
    labels = [o["label"] for o in q["options"]]
    other = _clean(pick["other"]).replace("\n", " ") if pick["other"] else ""
    if not q.get("multiSelect"):
        if not other:
            pane.send(str(labels.index(pick["labels"][0]) + 1), hit["block"])
            return
        key = hit["prompt"]["type_key"]
        if hit["prompt"]["selected"] != key:
            pane.send(key, hit["block"])
            hit = pane.wait(lambda t: (h := _match(t, q)) and h["prompt"]["selected"] == key and h, STEP)
        now = _type_other(pane, hit, q, other)
        pane.send(ENTER, now["block"])
        return
    # 複選：數字鍵只切換勾選、游標不動
    want = {str(labels.index(l) + 1) for l in pick["labels"]}
    keys = [str(i + 1) for i in range(len(labels))]
    ticked = lambda h: {o["key"] for o in h["prompt"]["options"] if o.get("checked") and o["key"] in keys}
    for k in keys:
        if (k in ticked(hit)) == (k in want):
            continue
        after = ticked(hit) ^ {k}
        pane.send(k, hit["block"])
        hit = pane.wait(lambda t: (h := _match(t, q)) and ticked(h) == after and h, STEP)
        if not hit:
            raise NotSent(f"{nth}題勾選後跟畫面對不上，沒有交出去")
    rows = [*keys, hit["prompt"]["type_key"], "submit"]

    def move(h: dict, to: str) -> dict:
        while h["prompt"]["selected"] != to:
            sel = h["prompt"]["selected"]
            if sel not in rows:
                raise NotSent("認不出游標在哪一行，沒有交出去")
            step = 1 if rows.index(to) > rows.index(sel) else -1
            nxt = rows[rows.index(sel) + step]
            pane.send(DOWN if step > 0 else UP, h["block"])
            h = pane.wait(lambda t: (s := _shape(t, q)) and s["prompt"]["selected"] == nxt and s, STEP)
            if not h:
                raise NotSent("游標沒有移到該去的那一行，沒有交出去")
        return h
    if other:
        hit = _type_other(pane, move(hit, rows[-2]), q, other)
    elif any(o["key"] == rows[-2] and o.get("checked") for o in hit["prompt"]["options"]):
        raise NotSent("那一題的自訂答案已經勾著，請到分頁裡回")
    hit = move(hit, "submit")
    if ticked(hit) != want:
        raise NotSent(f"{nth}題勾選後跟畫面對不上，沒有交出去")
    pane.send(ENTER, hit["block"])


def _answer_of(pick: dict, q: dict) -> set[str]:
    out = {screen.squash(l) for l in pick["labels"]}
    if pick["other"]:
        out.add(screen.squash(_clean(pick["other"]).replace("\n", " ")))
    return out


def _same_answer(given: str, want: set[str]) -> bool:
    """「蘋果, 芭樂」剛好就是選的那幾項，順序不拘：一項一項整個吃掉，不能用包含判斷（「A」也包含在「AB」裡）。"""
    def eat(rest: str, left: frozenset) -> bool:
        return any(rest == w if len(left) == 1 else rest.startswith(w + ",") and eat(rest[len(w) + 1:], left - {w}) for w in left)
    return eat(screen.squash(given), frozenset(want))


def _choice(pane: _Pane, ask_id: str, picks: list[dict]) -> str:
    entries = pane.entries()
    use = _find_tool(entries, ask_id)
    if not use or use.get("name") != "AskUserQuestion":
        raise NotSent("找不到這個問題，重新整理再看")
    if _result(entries, ask_id):
        raise NotSent("這個問題已經有人回了")
    questions = (use.get("input") or {}).get("questions") or []
    _check_picks(questions, picks)
    for i, (q, p) in enumerate(zip(questions, picks)):
        _one(pane, q, p, f"第 {i + 1} ")
    if len(questions) > 1:
        hit = pane.wait(lambda t: (p := screen.parse_prompt(t)) and p.get("review") is not None
                        and [o["label"] for o in p["options"]] == [SUBMIT, CANCEL]
                        and {"prompt": p, "block": screen.menu_block(t)}, STEP)
        if not hit or not hit["block"]:
            raise NotSent("沒有看到最後的確認頁，沒有交出去，請到分頁裡看")
        review = hit["prompt"]["review"]
        if len(review) != len(questions) or not all(
                _same_answer(r["answer"], _answer_of(p, q)) for r, p, q in zip(review, picks, questions)):
            raise NotSent("確認頁上的答案跟你選的不一樣，沒有交出去，請到分頁裡看")
        pane.send("1", hit["block"], final=True)
    done = _wait_entries(pane, lambda es: _result(es, ask_id), DELIVER)
    if not done:
        return "unknown"
    given = (done.get("toolUseResult") if isinstance(done.get("toolUseResult"), dict) else {}).get("answers") or {}
    ok = all(_same_answer(str(given.get(q.get("question"), "")), _answer_of(p, q)) for q, p in zip(questions, picks))
    return "delivered" if ok else "unknown"


# ---------------------------------------------------------------- 權限提示、計畫核准


def _fingerprint(block: str) -> str:
    return hashlib.sha256(screen.squash(block.replace("❯", "")).encode()).hexdigest()[:16]


def _open_menu(pane: _Pane) -> dict | None:
    text = pane.contents()
    prompt, block = screen.parse_prompt(text), screen.menu_block(text)
    return {"prompt": prompt, "block": block, "fingerprint": _fingerprint(block)} if prompt and block else None


def _identity(use: dict) -> str | None:
    """這個工具呼叫在權限提示上一定看得到的字：指令、檔名、網址。"""
    inp = use.get("input") or {}
    for k in ("command", "url", "query", "pattern"):
        if inp.get(k):
            return screen.squash(str(inp[k]))
    path = inp.get("file_path") or inp.get("notebook_path") or inp.get("path")
    return screen.squash(str(path).rstrip("/").rsplit("/", 1)[-1]) if path else None


def _asking(entries: list[dict], block: str) -> str | None:
    """畫面上這個權限提示是哪個工具呼叫的。只有一個還沒結果就是它；好幾個就看畫面上有誰的指令，分不出來回 None。"""
    uses = [b for e in entries if e.get("type") == "assistant" for b in _content(e) if b.get("type") == "tool_use"]
    got = {b.get("tool_use_id") for e in entries if e.get("type") == "user" for b in _content(e) if b.get("type") == "tool_result"}
    uses = [u for u in uses if u.get("id") not in got]
    if len(uses) <= 1:
        return uses[0]["id"] if uses else None
    names = [(_identity(u), u["id"]) for u in uses]
    if not all(n for n, _ in names):
        return None
    shown = screen.squash(block)
    hits = sorted(((len(n), i) for n, i in names if n in shown), reverse=True)
    # 一個是另一個的開頭時兩個都對得上，畫面上的是長的那個；一樣長就分不出來
    return hits[0][1] if hits and (len(hits) == 1 or hits[0][0] > hits[1][0]) else None


def look(claude_session: str) -> dict:
    """權限提示的選項只有畫面上有：把那一塊原文、選項與指紋交給前端，回答時要帶回同一個指紋。

    ask_id 是畫面上這一題的工具呼叫；None＝同時有好幾個在等、認不出是哪個，要到分頁裡回。
    """
    try:
        pane = _Pane(claude_session)
        hit = _open_menu(pane)
    except NotSent as e:
        return {"open": False, "why": str(e)}
    if not hit:
        return {"open": False, "why": "畫面上沒有開著的選單"}
    lines = [l.rstrip() for l in hit["block"].split("\n")]
    return {"open": True, "ask_id": _asking(pane.entries(), hit["block"]), "fingerprint": hit["fingerprint"],
            "text": "\n".join(l for l in lines if l.strip() and not l.strip().startswith(("─", "╌"))),
            # 要打字的那一項（計畫核准的「Tell Claude what to change」）不給按
            "options": [o["label"] for o in hit["prompt"]["options"]
                        if o["key"].isdigit() and o["key"] != hit["prompt"]["type_key"]]}


def _permission(pane: _Pane, ask_id: str, label: str, fingerprint: str) -> str:
    entries = pane.entries()
    if not _find_tool(entries, ask_id):
        raise NotSent("找不到這個問題，重新整理再看")
    if _result(entries, ask_id):
        raise NotSent("這個問題已經有人回了")
    hit = _open_menu(pane)
    if not hit or not fingerprint or hit["fingerprint"] != fingerprint:
        raise NotSent("畫面上問的已經不是剛才那件事，重新整理再看")
    now = _asking(entries, hit["block"])
    if now != ask_id:
        raise NotSent("畫面上問的不是這個問題，重新整理再看" if now else "同時有好幾件事在等，認不出畫面上問的是哪一件，請到分頁裡回")
    keys = [o["key"] for o in hit["prompt"]["options"]
            if o["label"] == label and o["key"].isdigit() and o["key"] != hit["prompt"]["type_key"]]
    if len(keys) != 1:
        raise NotSent("沒有這個選項，重新整理再選一次")
    pane.send(keys[0], hit["block"], final=True)
    # 按了同意之後工具可能跑很久，等不到結果；選單不見了就是收到了
    gone = pane.wait(lambda t: (b := screen.menu_block(t)) is None or _fingerprint(b) != fingerprint, STEP)
    return "delivered" if gone else "unknown"


# ---------------------------------------------------------------- 入口


def answer(claude_session: str, body: dict) -> dict:
    with _busy_lock:
        if claude_session in _busy:
            raise NotSent("這一格正在送另一則回覆")
        _busy.add(claude_session)
    try:
        pane = _Pane(claude_session)
        try:
            if body["kind"] == "text":
                result = _text(pane, body["ask_id"], body["text"])
            elif body["kind"] == "choice":
                result = _choice(pane, body["ask_id"], body["picks"])
            else:
                result = _permission(pane, body["ask_id"], body["label"], body["fingerprint"])
        except _Unsure:
            result = "unknown"
        return {"result": result, "tab": pane.id}
    finally:
        with _busy_lock:
            _busy.discard(claude_session)
