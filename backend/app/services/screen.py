"""從 iTerm2 分頁的畫面文字認出「現在正在問你什麼、有哪些選項」。

選項題（AskUserQuestion）與權限提示在畫面上都長成編號清單：

    ❯ 1. 紅
         選紅色
      2. 綠
      4. Type something.
    Enter to select · ↑/↓ to navigate · Esc to cancel

按數字鍵就會選那一項，所以手機上的按鈕只要送數字。
只在畫面最後一段出現對話框的頁尾時才認，免得把對話內容裡的編號清單當成選項。
"""

import re

_OPT = re.compile(r"^\s*(❯\s*)?(\d{1,2})\.\s+(.+?)\s*$")
# 計畫模式的核准畫面（Yes／Tell Claude what to change）沒有 Esc to cancel，靠「Would you like to proceed?」認
# 頁尾的大小寫換過（v2.1.307「Enter to select」、v2.1.358「enter to select」），一律轉小寫比
_FOOTER = ("enter to select", "esc to cancel", "enter to confirm", "do you want to", "would you like to proceed?")


def _is_footer(line: str) -> bool:
    low = line.lower()
    return any(f in low for f in _FOOTER)


# 按了會變成可以打字的那一項：選項題的 Type something、計畫核准的「Tell Claude what to change」、
# 權限提示的「No, and tell Claude what to do differently」
TYPE_SOMETHING = ("Type something", "Tell Claude what to change", "No, and tell Claude")
TYPE_EXACT = ("Other", "其他")
# 複選題每個選項前面有核取方塊；送出是清單最後一行、沒有編號：
# 只有一題時寫 Submit，一次問好幾題時寫 Next（2026-10-22 實測 v2.1.307）
_CHECK = re.compile(r"^\[([ ✔✓xX×])\]\s*(.*)$")
_SUBMIT = re.compile(r"^\s*(❯\s*)?(Submit|Next)\s*$")
# 一次問好幾題、答完最後一題後的確認頁（「1. Submit answers / 2. Cancel」）沒有頁尾，
# 要靠這一行認（2026-10-22 實測 v2.1.306）
_REVIEW = ("Ready to submit your answers?", "Review your answers")


_REVIEW_ITEM = re.compile(r"^  (\S.*?):  (\S.*)$")


def _review_compact(window: list[str]) -> list[dict] | None:
    """v2.1.358 的確認頁：只剩「  顏色:  綠」這種行，加上 Submit answers／Cancel 兩個選項與頁尾。question 是題目的短標籤。"""
    opts = [i for i, l in enumerate(window) if _OPT.match(l)][-2:]
    if [_OPT.match(window[i]).group(3) for i in opts] != ["Submit answers", "Cancel"] or not any(_is_footer(l) for l in window[opts[1]:]):
        return None
    top = next((i for i in range(opts[0] - 1, -1, -1) if window[i].strip().startswith("─")), None)
    if top is None:
        return None
    items: list[dict] = []
    for l in window[top + 1:opts[0]]:
        m = _REVIEW_ITEM.match(l)
        if m:
            items.append({"question": m.group(1), "answer": m.group(2).strip()})
        elif items:
            items[-1]["answer"] += " " + l.strip()   # 太長被換行
    return items or None


def _review(window: list[str]) -> list[dict] | None:
    """確認頁上列出的「● 題目／→ 答案」；不是確認頁就回 None。

    要三個條件都成立才算：有「Review your answers」、它後面有「Ready to submit your answers?」
    而且在最後幾行、那一行之後全是編號選項——免得對話裡貼出來的範例被當成確認頁。
    """
    r = next((i for i in range(len(window) - 1, -1, -1) if window[i].strip() == _REVIEW[0]), None)
    # 選項底下可能還有一條 session 名稱的分隔線（「──── 專案｜摘要 ─」）
    after = [l for l in window[r + 1:] if not l.strip().startswith("─")] if r is not None else []
    if r is None or r < len(window) - 8 or not after or not all(_OPT.match(l) for l in after):
        return None
    h = next((i for i in range(r - 1, -1, -1) if window[i].strip() == _REVIEW[1]), None)
    if h is None:
        return None
    items: list[dict] = []
    in_answer = False
    for l in window[h + 1:r]:
        t = l.strip()
        if t.startswith("● "):
            items.append({"question": t[2:].strip(), "answer": ""})
            in_answer = False
        elif t.startswith("→ ") and items:
            items[-1]["answer"] = t[2:].strip()
            in_answer = True
        elif items and t:
            # 太長被換行：接回上一段（英數字之間補空白）
            field = "answer" if in_answer else "question"
            prev = items[-1][field]
            sep = " " if prev[-1:].isascii() and prev[-1:].isalnum() and t[:1].isascii() and t[:1].isalnum() else ""
            items[-1][field] = prev + sep + t
    return items


def tail(text: str, n: int = 18) -> list[str]:
    lines = [l.rstrip() for l in text.splitlines()]
    lines = [l for l in lines if l.strip()]
    return lines[-n:]


def _unnumbered(window: list[str]) -> tuple[list[dict], str | None]:
    """沒有編號的清單（例如「信任這個資料夾嗎」）：頁尾正上方那幾行，❯ 標的是目前選中的。

    這種只能用方向鍵移過去再按 Enter，所以 key 寫成 pick:<第幾項>，由 actions 換算成按鍵。
    """
    end = next((i for i in range(len(window) - 1, -1, -1) if _is_footer(window[i])), None)
    if end is None:
        return [], None
    block = []
    for l in reversed(window[:end]):
        m = re.match(r"^\s*(❯)?\s+(\S.*)$", l) if l.startswith((" ", "❯")) else None
        if not m or not (l.lstrip().startswith("❯") or l.startswith("   ")):
            break
        block.append((bool(m.group(1)), m.group(2).strip()))
    block.reverse()
    if not any(sel for sel, _ in block):
        return [], None
    opts = [{"key": f"pick:{i + 1}", "label": label} for i, (_, label) in enumerate(block)]
    selected = next(f"pick:{i + 1}" for i, (sel, _) in enumerate(block) if sel)
    return opts, selected


def parse_prompt(text: str) -> dict | None:
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    window = lines[-30:]
    review = _review(window) or _review_compact(window)
    # 數最後幾行之前先拿掉分隔線（session 名稱那條、計畫內文的框線），選項多一兩個時頁尾才不會被擠出去
    bottom = [l for l in window if not l.strip().startswith(("─", "╌", "▔"))][-10:]
    if review is None and not any(_is_footer(l) for l in bottom):
        return None
    options = []
    selected = None
    submit_after = None
    for l in window:
        # 編號清單之後又出現輸入框（「❯」或「❯ 打過的字」；bash 模式是「!」）：前面那串是對話裡的清單，不是選單，丟掉
        t = l.strip()
        if (t in ("❯", "!") or t.startswith(("❯ ", "! "))) and not _OPT.match(l) and not _SUBMIT.match(l):
            options, selected, submit_after = [], None, None
            continue
        sm = _SUBMIT.match(l)
        if sm and options:
            submit_after = options[-1]["key"]
            if sm.group(1):
                selected = "submit"
            continue
        m = _OPT.match(l)
        if not m:
            continue
        num = int(m.group(2))
        # 新的一組從 1 開始：只留最後一組
        if num == 1:
            options = []
            submit_after = None
        opt = {"key": str(num), "label": m.group(3)}
        c = _CHECK.match(opt["label"])
        if c:
            opt = {"key": opt["key"], "label": c.group(2), "checked": c.group(1) != " "}
        options.append(opt)
        if m.group(1):
            selected = str(num)
    if not options:
        options, selected = _unnumbered(window)
        if not options:
            return None
    other = next((o["key"] for o in options
                  if o["label"].startswith(TYPE_SOMETHING) or o["label"].rstrip(".") in TYPE_EXACT), None)
    if other is None and submit_after:
        # 複選題的 Type something 打過字之後標籤就變成那段字，但它一定是 Submit／Next 正上方那一行
        other = submit_after
    out = {"options": options, "selected": selected, "type_key": other}
    if review is not None:
        out["review"] = review
    if submit_after:
        # 複選題：數字鍵只會勾／取消，送出要移到 Submit 那一行按 Enter（actions.press("submit")）
        out["submit_key"] = "submit"
        out["submit_after"] = submit_after
    return out


# ---------------------------------------------------------------- 核對用：畫面上「那一塊」的原文

_RULE = re.compile(r"^\s*─{10,}")            # 橫線；右邊可以帶 session 名稱
_PLAIN_RULE = re.compile(r"^\s*─{10,}\s*$")


def squash(text: str) -> str:
    """拿掉所有空白：畫面會照寬度換行、補空格，比對只看字。"""
    return re.sub(r"\s+", "", text)


def menu_block(text: str) -> str | None:
    """正在問的那一塊（從上面那條橫線到頁尾）的原文，是 text 裡連續的一段；沒有開著選單回 None。"""
    if not parse_prompt(text):
        return None
    lines = text.split("\n")
    opts = [i for i, l in enumerate(lines) if _OPT.match(l.rstrip()) or l.lstrip().startswith("❯")]
    if not opts:
        return None
    last = opts[-1]
    # 選項後面到頁尾：遇到下一條橫線就停（底下是 session 名稱、狀態列，會一直變）
    end = next((i for i in range(last + 1, len(lines)) if _RULE.match(lines[i])), len(lines))
    while end > last + 1 and not lines[end - 1].strip():
        end -= 1
    top = next((i for i in range(last, -1, -1) if _RULE.match(lines[i])), None)
    # 舊版單選題在「Chat about this」上面還有一條橫線：那條底下不是從 1 開始，再往上找
    while top is not None and not any((m := _OPT.match(l.rstrip())) and m.group(2) == "1" or l.lstrip().startswith("❯")
                                      and not m for l in lines[top + 1:last + 1]):
        top = next((i for i in range(top - 1, -1, -1) if _RULE.match(lines[i])), None)
    return "\n".join(lines[0 if top is None else top:end])


def input_box(text: str) -> dict | None:
    """Claude 的輸入框：{"raw": 框的原文（含上下橫線）, "text": 框裡的字, "mode": "❯" 或 "!", "clipped": 開頭捲掉了}。

    灰色的建議字（Try "…"）在純文字裡跟真的草稿長得一樣，這裡分不出來，由 answers 用空格試。
    """
    lines = text.split("\n")
    bottom = next((i for i in range(len(lines) - 1, -1, -1) if _PLAIN_RULE.match(lines[i])), None)
    if bottom is None:
        return None
    top = next((i for i in range(bottom - 1, -1, -1) if _RULE.match(lines[i])), None)
    if top is None or bottom == top + 1:
        return None
    body = lines[top + 1:bottom]
    m = re.match(r"^\s?([❯!])(?:\s(.*))?$", body[0].rstrip())
    if not m and not all(not l.strip() or l.startswith("  ") for l in body):
        return None   # 兩條橫線中間是別的東西
    inner = [m.group(2) or "", *body[1:]] if m else body
    return {"raw": "\n".join(lines[top:bottom + 1]), "text": "\n".join(l.strip() for l in inner).strip(),
            "mode": m.group(1) if m else "❯", "clipped": not m}


def is_busy(text: str) -> bool:
    """Claude 正在做事：輸入框底下的狀態列寫著 esc to interrupt。"""
    return any("esc to interrupt" in l.lower() for l in tail(text, 6))
