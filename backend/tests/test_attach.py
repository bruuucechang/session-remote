"""`claude attach <編號>` 的分頁要對到背景 session 真正的 claude（2026-12-02：手機顯示 7 個等你、實際 2 個）。"""

import json

import pytest

from app.repositories import procs
from app.services import sessions

P = procs.ClaudeProc


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr(sessions, "_state", {"sessions": {}})


def write_job(tmp_path, job, **state):
    d = tmp_path / "jobs" / job
    d.mkdir(parents=True)
    (d / "state.json").write_text(json.dumps(state), encoding="utf-8")


def test_job_session_ids_reads_all_three_fields(tmp_path):
    write_job(tmp_path, "abc123", sessionId="s-orig", resumeSessionId="s-resume",
              linkScanPath="/x/projects/p/s-now.jsonl")
    assert procs.job_session_ids("abc123", str(tmp_path)) == {"s-orig", "s-resume", "s-now"}
    assert procs.job_session_ids("missing", str(tmp_path)) == set()


def test_attach_tab_maps_to_background_session(tmp_path):
    write_job(tmp_path, "abc123", sessionId="s-orig", resumeSessionId="s-now")
    sessions._state["sessions"]["/dev/ttys013"] = {"tty": "/dev/ttys013", "pid": 900, "session_id": "s-now",
                                                    "status": "waiting", "updated": "2026-12-02T00:00:00"}
    tab = P(pid=10, tty="/dev/ttys001", config_dir=str(tmp_path), cwd="", job="abc123")
    real = P(pid=900, tty="/dev/ttys013", config_dir="", cwd="/w")
    by_tty = {tab.tty: tab, real.tty: real}
    assert sessions._attached(tab, by_tty) is real
    assert sessions._record_for(sessions._attached(tab, by_tty))["status"] == "waiting"


def test_attach_without_record_or_dead_pid_stays_on_tab(tmp_path):
    write_job(tmp_path, "abc123", sessionId="s-now")
    tab = P(pid=10, tty="/dev/ttys001", config_dir=str(tmp_path), cwd="", job="abc123")
    real = P(pid=901, tty="/dev/ttys013", config_dir="", cwd="")
    by_tty = {tab.tty: tab, real.tty: real}
    # 背景 session 還沒回報過 hook
    assert sessions._attached(tab, by_tty) is tab
    # 紀錄的 pid 跟那個 tty 上現在的 claude 不一樣（舊紀錄）：不准冒認
    sessions._state["sessions"]["/dev/ttys013"] = {"tty": "/dev/ttys013", "pid": 900, "session_id": "s-now"}
    assert sessions._attached(tab, by_tty) is tab


def test_plain_tab_untouched():
    tab = P(pid=10, tty="/dev/ttys001", config_dir="", cwd="")
    assert sessions._attached(tab, {tab.tty: tab}) is tab


def test_list_claude_sees_renamed_and_attach(monkeypatch):
    out = {
        ("ps", "-axo", "pid=,tty=,comm="):
            "  10 ttys001  claude\n 900 ttys013  claude bg-spare\n  11 ttys002  /usr/local/bin/claude\n"
            "  12 ttys003  claudette\n  13 ??       claude\n",
        ("ps", "-axwwo", "pid=,args="):
            "  10 claude attach abc123\n 900 claude bg-spare --bg-spare /tmp/x.sock\n  11 claude --resume s1\n",
    }
    monkeypatch.setattr(procs, "_run", lambda args: out.get(tuple(args), ""))
    got = {p.pid: (p.tty, p.job) for p in procs.list_claude()}
    assert got == {10: ("/dev/ttys001", "abc123"), 900: ("/dev/ttys013", ""), 11: ("/dev/ttys002", "")}
