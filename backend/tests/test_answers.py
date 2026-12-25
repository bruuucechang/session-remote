"""核對後才送的回覆：畫面、對話紀錄、程序都換成假的，看什麼情況准按、按了什麼。真的 Claude 的實測在 tools/live-answer.py。"""

import time

import pytest

from app.repositories.iterm import CHANGED, ItermError
from app.services import answers, screen
from tests.test_screen import _scr

ONE = {"question": "先吃哪個？", "multiSelect": False, "options": [{"label": "飯"}, {"label": "麵"}]}
COLOR = {"question": "要哪個顏色？", "multiSelect": False, "options": [{"label": "紅"}, {"label": "綠"}]}
FRUIT = {"question": "要哪些水果？", "multiSelect": True, "options": [{"label": x} for x in ("蘋果", "香蕉", "芭樂")]}
RULE = "─" * 40


def box(text=""):
    return f"⏺ 好\n{RULE} demo ─\n❯ {text}\n{RULE}\n  manual mode on"


def say(role, text, uuid="u", **k):
    return {"type": role, "uuid": uuid, "message": {"content": text}, **k}


def tool(name="AskUserQuestion", tid="t1", **inp):
    return {"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def done(tid="t1", **ans):
    return {"type": "user", "uuid": "r", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "ok"}]},
            "toolUseResult": {"answers": ans}}


class World:
    """on(keys, w)：每按一下之後畫面與紀錄怎麼變。"""

    def __init__(self):
        self.screen, self.log, self.sent, self.alive, self.session = "", [], [], True, "S"
        self.on = lambda keys, w: None
        self.before = lambda keys, w: None
        self.fail = None

    def write_if(self, sid, keys, expect):
        assert sid == "TAB"
        self.before(keys, self)
        if self.fail:
            raise self.fail
        if expect not in self.screen:
            raise ItermError(CHANGED)
        self.sent.append(keys)
        self.on(keys, self)


@pytest.fixture
def w(monkeypatch):
    w = World()
    monkeypatch.setattr(answers.sessions, "locate", lambda s: {"id": "TAB", "tty": "/t", "pids": {1}, "path": "p", "real_tty": "/t"} if s == "S" else None)
    monkeypatch.setattr(answers.sessions, "current_session", lambda tty: w.session)
    monkeypatch.setattr(answers.procs, "alive", lambda pid: w.alive)
    monkeypatch.setattr(answers.transcripts, "read", lambda p: list(w.log))
    monkeypatch.setattr(answers.iterm, "contents", lambda sid: w.screen)
    monkeypatch.setattr(answers.iterm, "write_if", w.write_if)
    for k in ("STEP", "DELIVER"):
        monkeypatch.setattr(answers, k, 0.02)
    monkeypatch.setattr(answers, "POLL", 0.001)
    monkeypatch.setattr(answers, "PASTE", 0)
    return w


def go(kind="text", ask_id="a1", **k):
    return answers.answer("S", {"kind": kind, "ask_id": ask_id, "text": "", "picks": [], "label": "", "fingerprint": "", **k})["result"]


def refused(w, match, sent=(), **k):
    with pytest.raises(answers.NotSent, match=match):
        go(**k)
    assert w.sent == list(sent)


def typing(keys, w):
    """像真的輸入框：打字進框、Enter 送出並寫進紀錄。"""
    now = screen.input_box(w.screen)["text"]
    if keys == "\r":
        w.log.append(say("user", now))
        w.screen = box()
    else:
        w.screen = box(now + keys)


def idle(w):
    w.log, w.screen, w.on = [say("assistant", "要哪個？", "a1")], box(), typing


# ---------------------------------------------------------------- 文字


def test_text_delivered(w):
    idle(w)
    assert go(text="用 A") == "delivered"
    assert w.sent == ["用 A", "\r"]


def _gap_before_enter(w, monkeypatch, run):
    """打字與下一個 Enter 之間隔了幾秒。"""
    monkeypatch.setattr(answers, "PASTE", 0.05)
    at = []
    w.before = lambda keys, _: at.append((keys, time.monotonic()))
    assert run() == "delivered"
    i = next(i for i, (k, _) in enumerate(at) if k == "\r")
    return at[i][1] - at[i - 1][1]


def test_text_waits_before_enter(w, monkeypatch):
    idle(w)
    assert _gap_before_enter(w, monkeypatch, lambda: go(text="用 A")) >= 0.05


def test_text_strips_control_keys(w):
    idle(w)
    assert go(text="用\x1b A\x03") == "delivered"
    assert w.sent[0] == "用 A"


@pytest.mark.parametrize("text", ["/clear", "!rm x", "  ", pytest.param("長" * 2001, id="long")])
def test_text_refuses_commands_empty_and_too_long(w, text):
    idle(w)
    refused(w, None, text=text)


@pytest.mark.parametrize("later", [say("user", "我先回了"), say("assistant", "又說了別的", "a2"),
                                   say("user", "<task-notification>背景好了", "n"),
                                   say("user", "Stop hook feedback:\n再查", "h", isMeta=True),
                                   say("user", "<command-name>/ship</command-name>", "c")])
def test_text_question_moved_on(w, later):
    idle(w)
    w.log.append(later)
    refused(w, "問題已經換了|已經有人回了", text="用 A")


@pytest.mark.parametrize("later", [
    [say("user", "[Request interrupted by user]")],
    [say("user", "提醒", isMeta=True)],
    [say("user", "<command-name>/model</command-name>"), say("user", "<local-command-stdout>ok</local-command-stdout>")],
    [say("user", "<command-name>/model</command-name>"), {"type": "system", "subtype": "local_command"}],
    [say("user", "子代理的", isSidechain=True)]])
def test_text_things_that_are_not_an_answer(w, later):
    idle(w)
    w.log += later
    assert go(text="用 A") == "delivered"


def test_text_answered_between_typing_and_enter(w):
    idle(w)

    def on(keys, w):
        typing(keys, w)
        w.log.append(say("user", "我先回了"))
    w.on = on
    refused(w, "已經有人回了", ["用 A"], text="用 A")


def test_text_draft_is_kept(w):
    idle(w)
    w.screen = box("我打到一半")

    def on(keys, w):   # 空格加在草稿後面、倒退收回：草稿不動
        pass
    w.on = on
    refused(w, "打到一半", [" ", "\x7f"], text="用 A")


def test_text_ghost_suggestion_is_not_a_draft(w):
    idle(w)
    ghost = 'Try "fix lint errors"'
    w.screen = box(ghost)

    def on(keys, w):
        if keys == " ":
            w.screen = box()
        elif keys == "\x7f":
            w.screen = box(ghost)
        elif keys == "用 A":
            w.screen = box("用 A")
        else:
            typing(keys, w)
    w.on = on
    assert go(text="用 A") == "delivered"


@pytest.mark.parametrize("shown,why", [("menu", "選單"), ("busy", "做事"), ("shell", "認不出")])
def test_text_wrong_screen(w, shown, why):
    idle(w)
    w.screen = {"menu": _scr("v358_perm"), "busy": _scr("v358_working"), "shell": "% ls\n"}[shown]
    refused(w, why, text="用 A")


def test_dead_or_replaced_session(w):
    idle(w)
    w.alive = False
    refused(w, "已經結束", text="用 A")
    w.alive, w.session = True, "OTHER"
    refused(w, "別的對話", text="用 A")
    with pytest.raises(answers.NotSent, match="找不到"):
        answers.answer("GONE", {"kind": "text", "ask_id": "a1", "text": "x"})


def test_dies_before_enter(w):
    idle(w)

    def on(keys, w):
        typing(keys, w)
        w.alive = False
    w.on = on
    refused(w, "已經結束", ["用 A"], text="用 A")


def test_screen_changes_right_before_send(w):
    idle(w)
    w.before = lambda keys, w: setattr(w, "screen", _scr("v358_perm"))
    refused(w, "剛剛換了", text="用 A")


def test_timeout_is_unknown_not_refused(w):
    idle(w)
    w.fail = ItermError("沒回應", maybe=True)
    assert go(text="用 A") == "unknown"


def test_enter_swallowed(w):
    idle(w)
    w.on = lambda keys, w: typing(keys, w) if keys != "\r" else None
    refused(w, "沒有送出去", ["用 A", "\r"], text="用 A")


def test_no_trace_after_enter_is_unknown(w):
    idle(w)
    w.on = lambda keys, w: typing(keys, w) if keys != "\r" else setattr(w, "screen", box())
    assert go(text="用 A") == "unknown"


def test_one_at_a_time(w):
    idle(w)
    seen = []

    def on(keys, w):
        typing(keys, w)
        if not seen:
            seen.append(1)
            with pytest.raises(answers.NotSent, match="另一則"):
                go(text="同時")
    w.on = on
    assert go(text="用 A") == "delivered"
    assert w.sent == ["用 A", "\r"]


# ---------------------------------------------------------------- 選項


def test_choice_single(w):
    w.log, w.screen = [tool(questions=[ONE])], _scr("v358_ask")
    w.on = lambda keys, w: w.log.append(done(**{"先吃哪個？": "麵"}))
    assert go("choice", "t1", picks=[{"labels": ["麵"], "other": ""}]) == "delivered"
    assert w.sent == ["2"]


def test_choice_someone_else_answered_differently(w):
    w.log, w.screen = [tool(questions=[ONE])], _scr("v358_ask")
    w.on = lambda keys, w: w.log.append(done(**{"先吃哪個？": "飯"}))
    assert go("choice", "t1", picks=[{"labels": ["麵"], "other": ""}]) == "unknown"


def test_choice_already_answered(w):
    w.log, w.screen = [tool(questions=[ONE]), done()], _scr("v358_ask")
    refused(w, "已經有人回了", kind="choice", ask_id="t1", picks=[{"labels": ["麵"], "other": ""}])


@pytest.mark.parametrize("q", [
    {**ONE, "question": "真的要刪除嗎？"},                              # 選項一樣、題目不同
    {**ONE, "options": [{"label": "麵"}, {"label": "飯"}]},              # 順序不同
    {**ONE, "options": [{"label": "飯"}, {"label": "麵"}, {"label": "粥"}]},
    {**ONE, "multiSelect": True}])
def test_choice_screen_shows_another_question(w, q):
    w.log, w.screen = [tool(questions=[q])], _scr("v358_ask")
    refused(w, "畫面上不是", kind="choice", ask_id="t1", picks=[{"labels": ["麵"], "other": ""}])


@pytest.mark.parametrize("pick", [{"labels": [], "other": ""}, {"labels": ["粥"], "other": ""}, {"labels": ["飯", "麵"], "other": ""},
                                  {"labels": ["飯"], "other": "都要"}])
def test_choice_bad_picks(w, pick):
    w.log, w.screen = [tool(questions=[ONE])], _scr("v358_ask")
    refused(w, None, kind="choice", ask_id="t1", picks=[pick])


def multi(w, review="  水果:  蘋果, 芭樂"):
    """兩題：顏色已經按完、水果用真的畫面推著走。"""
    st = {"on": set(), "row": 0}
    names = ["蘋果", "香蕉", "芭樂", "Type something else"]
    first = _scr("v358_ask").replace("先吃哪個？", "要哪個顏色？").replace("1. 飯", "1. 紅").replace("2. 麵", "2. 綠")

    def draw():
        rows = [f"  {'❯' if st['row'] == i else ' '} {i + 1}. [{'✔' if i in st['on'] else ' '}] {n}" for i, n in enumerate(names)]
        rows.append(f"  {'❯' if st['row'] == 4 else ' '}    Next")
        return "\n".join([RULE, "  Ask  顏色 ✔   水果   Submit", "  要哪些水果？", *rows, "  ↑/↓ to navigate · esc to cancel", RULE + " demo ─"])

    def on(keys, w):
        if "Submit answers" in w.screen:
            w.log.append(done(**{"要哪個顏色？": "綠", "要哪些水果？": "蘋果, 芭樂"}))
        elif w.screen == first:
            w.screen = draw()
        elif keys == "\r":
            w.screen = "\n".join([RULE, "  Ask  顏色 ✔   水果 ✔   Submit", "  顏色:  綠", review, "  ❯ 1. Submit answers", "    2. Cancel",
                                  "  enter to select · esc to cancel", RULE + " demo ─"])
        else:
            if keys.isdigit():
                st["on"] ^= {int(keys) - 1}
            else:
                st["row"] += 1 if keys == "\x1b[B" else -1
            w.screen = draw()
    w.log, w.screen, w.on = [tool(questions=[COLOR, FRUIT])], first, on


TWO = [{"labels": ["綠"], "other": ""}, {"labels": ["芭樂", "蘋果"], "other": ""}]


def test_choice_two_questions(w):
    multi(w)
    assert go("choice", "t1", picks=TWO) == "delivered"
    assert w.sent == ["2", "1", "3", *["\x1b[B"] * 4, "\r", "1"]


@pytest.mark.parametrize("review", ["  水果:  蘋果, 香蕉, 芭樂", "  水果:  蘋果"])
def test_choice_review_differs(w, review):
    multi(w, review)
    refused(w, "確認頁", ["2", "1", "3", *["\x1b[B"] * 4, "\r"], kind="choice", ask_id="t1", picks=TWO)


# ---------------------------------------------------------------- 題目長到換行（2026-12-26 Office 送不出去）
# v2.1.358 把題目畫成引言，每行開頭有「│ 」；題目一換行，這個符號就夾在字中間，舊的比對認不出是同一題。
# 畫面是 24 行 × 118 欄的虛擬終端機裡真的 Claude 畫的（跟 mini 上出事的兩格一樣大）。

LONG = {"question": "測試題：這次的重審還剩 3 條我判定不修（一條是刻意改的、另兩條實測或讀程式後判定是誤報），排進佇列這一步被擋下。要怎麼處理？",
        "multiSelect": False, "options": [{"label": "重審一次再排 (Recommended)"}, {"label": "照現狀排"}, {"label": "先不推，你自己看"}]}
LONG_A = {"question": "測試題：核對頁最上面一節已更新。陰影的驗收要看哪個鏡頭高度？（人眼高度 1.7 公尺時，前方小坡擋住了那片草；越肩鏡頭 3.2 公尺看得到一大片）",
          "multiSelect": False, "options": [{"label": "看越肩高度 (Recommended)"}, {"label": "人眼高度也要看得到"}]}
LONG_B = {"question": "測試題：這次（遠處藍白空氣、一團團有明暗的雲、幀數已省回上一節的水準）可以推上去嗎？",
          "multiSelect": False, "options": [{"label": "可以，推上去 (Recommended)"}, {"label": "還要改"}]}


def test_choice_single_wrapped_question(w):
    w.log, w.screen = [tool(questions=[LONG])], _scr("v358_ask_wrapped")
    w.on = lambda keys, w: w.log.append(done(**{LONG["question"]: "照現狀排"}))
    assert go("choice", "t1", picks=[{"labels": ["照現狀排"], "other": ""}]) == "delivered"
    assert w.sent == ["2"]


def test_choice_two_wrapped_questions(w):
    pages = iter([_scr("v358_multi_wrapped_2"), _scr("v358_multi_wrapped_review")])

    def on(keys, w):
        if "Submit answers" in w.screen:
            w.log.append(done(**{LONG_A["question"]: "看越肩高度 (Recommended)", LONG_B["question"]: "可以，推上去 (Recommended)"}))
        else:
            w.screen = next(pages)
    w.log, w.screen, w.on = [tool(questions=[LONG_A, LONG_B])], _scr("v358_multi_wrapped_1"), on
    picks = [{"labels": ["看越肩高度 (Recommended)"], "other": ""}, {"labels": ["可以，推上去 (Recommended)"], "other": ""}]
    assert go("choice", "t1", picks=picks) == "delivered"
    assert w.sent == ["1", "1", "1"]


@pytest.mark.parametrize("q", [
    {**LONG, "question": LONG["question"].replace("3 條", "4 條")},         # 換行前後差一個字
    {**LONG, "question": LONG["question"] + "還是先等等？"},                   # 畫面上的只是開頭
    {**LONG, "question": "│" + LONG["question"]}])
def test_choice_wrapped_question_still_checked(w, q):
    w.log, w.screen = [tool(questions=[q])], _scr("v358_ask_wrapped")
    refused(w, "畫面上不是第 1 題", kind="choice", ask_id="t1", picks=[{"labels": ["照現狀排"], "other": ""}])


# ---------------------------------------------------------------- 權限提示


def permission(w):
    w.log, w.screen = [tool("Bash", command="touch v4b-ok.txt")], _scr("v358_perm")
    return answers.look("S")


def test_permission(w):
    seen = permission(w)
    assert seen["open"] and seen["options"] == ["Yes", "No"] and "touch v4b-ok.txt" in seen["text"]
    w.on = lambda keys, w: setattr(w, "screen", _scr("v358_working"))
    assert go("permission", "t1", label="Yes", fingerprint=seen["fingerprint"]) == "delivered"
    assert w.sent == ["1"]


def test_permission_changed_to_another_command(w):
    seen = permission(w)
    w.screen = w.screen.replace("touch v4b-ok.txt", "rm -rf build")
    refused(w, "不是剛才那件事", kind="permission", ask_id="t1", label="Yes", fingerprint=seen["fingerprint"])


def test_permission_changes_right_before_press(w):
    seen = permission(w)
    w.before = lambda keys, w: setattr(w, "screen", w.screen.replace("touch v4b-ok.txt", "rm -rf build"))
    refused(w, "剛剛換了", kind="permission", ask_id="t1", label="Yes", fingerprint=seen["fingerprint"])


def test_look_without_menu(w):
    w.screen = box()
    assert answers.look("S")["open"] is False


# ---------------------------------------------------------------- 最後一鍵之後讀不到畫面：已經送了，不能說沒送


def blind_after(w, monkeypatch, last):
    """按過 last 之後就讀不到畫面。"""
    def contents(sid):
        if last in w.sent:
            raise ItermError("沒回應")
        return w.screen
    monkeypatch.setattr(answers.iterm, "contents", contents)


def test_text_unreadable_after_enter_is_unknown(w, monkeypatch):
    idle(w)
    w.on = lambda keys, w: typing(keys, w) if keys != "\r" else None
    blind_after(w, monkeypatch, "\r")
    assert go(text="用 A") == "unknown"


def test_permission_unreadable_after_press_is_unknown(w, monkeypatch):
    seen = permission(w)
    blind_after(w, monkeypatch, "1")
    assert go("permission", "t1", label="Yes", fingerprint=seen["fingerprint"]) == "unknown"


def test_other_waits_after_typing(w, monkeypatch):
    slept = []
    monkeypatch.setattr(answers, "PASTE", 0.05)
    monkeypatch.setattr(answers.time, "sleep", lambda n: slept.append((n, list(w.sent))))
    hit = {"prompt": {"type_key": "3", "options": [{"key": "3", "label": screen.TYPE_SOMETHING[0]}]}, "block": ""}
    with pytest.raises(answers.NotSent, match="對不上"):   # 假畫面不會變，這裡只看打完字有先等
        answers._type_other(answers._Pane("S"), hit, ONE, "粥")
    assert (0.05, ["粥"]) in slept


def test_choice_other_cursor_never_moves(w):
    w.log, w.screen = [tool(questions=[ONE])], _scr("v358_ask")
    refused(w, "游標沒有移到", ["3"], kind="choice", ask_id="t1", picks=[{"labels": [], "other": "粥"}])


# ---------------------------------------------------------------- 同時有好幾個工具在等：畫面上問的是哪一個


@pytest.mark.parametrize("other,ask_id", [
    (tool("Bash", "t2", command="touch other.txt"), "t1"),
    (tool("Bash", "t2", command="touch v4b"), "t1"),                 # 指令剛好是另一個的開頭：認長的
    (tool("Bash", "t2", command="touch v4b-ok.txt"), None),          # 一模一樣，分不出來
    (tool("mcp__x__y", "t2", n=1), None)])                           # 沒有能對的東西
def test_permission_among_parallel_tools(w, other, ask_id):
    permission(w)
    w.log.append(other)
    seen = answers.look("S")
    assert seen["ask_id"] == ask_id
    press = dict(kind="permission", label="Yes", fingerprint=seen["fingerprint"])
    refused(w, "不是這個問題|認不出", ask_id="t2", **press)
    if ask_id:
        w.on = lambda keys, w: setattr(w, "screen", _scr("v358_working"))
        assert go(ask_id=ask_id, **press) == "delivered"


@pytest.mark.parametrize("given,want,same", [
    ("AB, C", {"A", "AB"}, False), ("AB, A", {"A", "AB"}, True), ("A, AB", {"A", "AB"}, True), ("A, A", {"A"}, False),
    ("a, b, c", {"a, b", "c"}, True), ("a, b", {"a", "b", "c"}, False), ("", {"A"}, False)])
def test_same_answer(given, want, same):
    assert answers._same_answer(given, {screen.squash(x) for x in want}) is same
