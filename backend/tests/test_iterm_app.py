"""終端機 app 的挑法：2026-11-29 換成自編版 MyTerm 後，寫死 iTerm2 讓手機列表整個變空。"""

import subprocess

from app.repositories import iterm


def _fake(monkeypatch, tmp_path, *, installed, running):
    app = tmp_path / "MyTerm.app"
    if installed:
        app.mkdir()
    monkeypatch.setattr(iterm, "MYTERM", app)
    monkeypatch.setattr(iterm, "_pgrep", lambda name: name in running)


def test_myterm_running_wins(monkeypatch, tmp_path):
    _fake(monkeypatch, tmp_path, installed=True, running={"MyTerm", "iTerm2"})
    assert iterm._app().name == "MyTerm"
    assert iterm.is_running()


def test_only_official_running_uses_official(monkeypatch, tmp_path):
    _fake(monkeypatch, tmp_path, installed=True, running={"iTerm2"})
    assert iterm._app().name == "iTerm2"


def test_not_installed_uses_official(monkeypatch, tmp_path):
    _fake(monkeypatch, tmp_path, installed=False, running=set())
    assert iterm._app().name == "iTerm2"
    assert not iterm.is_running()


def test_applescript_targets_chosen_app(monkeypatch, tmp_path):
    _fake(monkeypatch, tmp_path, installed=True, running={"MyTerm"})
    seen = []

    def run(args, **kw):
        seen.append(args[2])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(iterm.subprocess, "run", run)
    iterm._osa(iterm._LIST)
    assert 'tell application "MyTerm"' in seen[0]
    assert 'tell application "iTerm2"' not in seen[0]


def test_list_does_not_reselect_between_check_and_script(monkeypatch, tmp_path):
    # 審查抓到的競態：確認官方版在跑之後它剛好退出，_osa 重挑會改叫沒開的 MyTerm、把它啟動
    app = tmp_path / "MyTerm.app"
    app.mkdir()
    monkeypatch.setattr(iterm, "MYTERM", app)
    answers = iter([False, True, True, False, False, False, False])   # 第一次挑：MyTerm 沒開、官方版在跑；之後官方版退出
    monkeypatch.setattr(iterm, "_pgrep", lambda name: next(answers))
    seen = []
    monkeypatch.setattr(iterm.subprocess, "run",
                        lambda args, **kw: (seen.append(args[2]), subprocess.CompletedProcess(args, 0, "", ""))[1])
    iterm.list_sessions()
    assert seen and 'tell application "iTerm2"' in seen[0]
