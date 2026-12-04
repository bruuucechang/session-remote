"""D6e1：Air 的 MyTerm 一格跑 `ssh -t <別台> …` 開的 Claude（例如借 mani 的記憶體）。

分頁在這台、claude 在別台：分頁上只看得到 ssh；hook 經反向通道帶著這格的 tty 打回來；對話紀錄在別台。
"""

import json
import shlex

import pytest

from app import config
from app.repositories import hosts, procs, transcripts
from app.services import actions, sessions

P = procs.ClaudeProc
HOSTS = {"mani": {"ssh": "mani", "home": "/Users/m/bh", "projects": "/Users/m/bh/Projects"}}


@pytest.fixture(autouse=True)
def isolate(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "_state", {"sessions": {}})
    monkeypatch.setattr(sessions, "_save", lambda: None)
    monkeypatch.setattr(sessions.events, "bump", lambda: None)
    monkeypatch.setattr(sessions.notify, "session_changed", lambda tty: None)
    f = tmp_path / "hosts.json"
    f.write_text(json.dumps(HOSTS))
    monkeypatch.setattr(config, "HOSTS_FILE", f)


# ---------------------------------------------------------------- 認出分頁上的 ssh

SSH_ARGS = ("ssh -t -o ExitOnForwardFailure=yes -R 25012:127.0.0.1:5391 mani "
            "SESSION_REMOTE_TTY=/dev/ttys012 SESSION_REMOTE_HOST=mani SESSION_REMOTE_PORT=25012 "
            "REMOTE_HOME=/Users/m/bh /Users/m/bh/Projects/session-remote/hooks/remote-claude.sh "
            "/Users/m/bh/Projects/animyria --resume abc")


def test_list_claude_sees_remote_ssh_tab(monkeypatch):
    out = {
        ("ps", "-axo", "pid=,tty=,comm="):
            "  10 ttys001  claude\n  20 ttys012  ssh\n  21 ttys013  ssh\n",
        ("ps", "-axwwo", "pid=,args="):
            f"  10 claude\n  20 {SSH_ARGS}\n  21 ssh desk\n",
    }
    monkeypatch.setattr(procs, "_run", lambda args: out.get(tuple(args), ""))
    got = {p.pid: (p.tty, p.host, p.cwd) for p in procs.list_claude()}
    # 一般的 ssh（沒帶 SESSION_REMOTE_HOST）不算
    assert got == {10: ("/dev/ttys001", "", ""), 20: ("/dev/ttys012", "mani", "/Users/m/bh/Projects/animyria")}


def test_run_survives_non_utf8_ps_output():
    # 別的程序參數裡有不合法的 UTF-8：不准整份變空（2026-12-05 實測 ssh 分頁因此看不到）
    out = procs._run(["printf", "1 ok\\n2 bad \\351x\\n"])
    assert out.startswith("1 ok\n2 bad ")


# ---------------------------------------------------------------- hook 與紀錄配對


def test_remote_hook_matches_ssh_tab_by_host_not_pid():
    sessions.apply_hook("UserPromptSubmit", "/dev/ttys012", 4321, "", {"session_id": "s1", "cwd": "/Users/m/bh/Projects/animyria"},
                        host="mani")
    rec = sessions._state["sessions"]["/dev/ttys012"]
    assert rec["host"] == "mani" and rec["status"] == "working"
    tab = P(pid=20, tty="/dev/ttys012", config_dir="", cwd="", host="mani")
    # 分頁上的 pid 是 ssh、紀錄裡的是別台 claude 的：照 host 對
    assert sessions._record_for(tab) is rec
    # 同一個 tty 換成本機的 claude：不准拿別台的紀錄
    assert sessions._record_for(P(pid=4321, tty="/dev/ttys012", config_dir="", cwd="")) == {}


def test_local_hook_record_not_used_for_remote_tab():
    sessions.apply_hook("UserPromptSubmit", "/dev/ttys012", 20, "", {"session_id": "s1"})
    assert sessions._record_for(P(pid=20, tty="/dev/ttys012", config_dir="", cwd="", host="mani")) == {}


def test_remote_stop_does_not_look_at_local_pid(monkeypatch):
    # 別台的 pid 在這台可能是隨便一個程序：不准拿它查背景任務
    called = []
    monkeypatch.setattr(sessions, "_bg_labels", lambda pid, fresh=False: called.append(pid) or ["x"])
    sessions.apply_hook("UserPromptSubmit", "/dev/ttys012", 4321, "", {"session_id": "s1"}, host="mani")
    sessions.apply_hook("Stop", "/dev/ttys012", 4321, "", {"session_id": "s1"}, host="mani")
    assert called == []
    assert sessions._state["sessions"]["/dev/ttys012"]["status"] == "done"
    assert "/dev/ttys012" not in sessions._bg


def test_view_reads_remote_transcript_and_labels_host(monkeypatch):
    sessions.apply_hook("Stop", "/dev/ttys012", 4321, "",
                        {"session_id": "s1", "transcript_path": "/Users/m/bh/.claude/projects/x/s1.jsonl",
                         "cwd": "/Users/m/bh/Projects/animyria"}, host="mani")
    seen = []

    def fake_remote(ssh, path):
        seen.append((ssh, path))
        return [{"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "text", "text": "好了"}]}}]
    monkeypatch.setattr(sessions.transcripts, "read_remote", fake_remote)
    monkeypatch.setattr(sessions.transcripts, "read", lambda p: pytest.fail("不准讀本機檔"))
    monkeypatch.setattr(sessions.contexts, "pct", lambda sid: pytest.fail("context 數字在別台"))
    monkeypatch.setattr(sessions.store, "load", lambda name: {})

    class S:
        id, tty, name = "tab1", "/dev/ttys012", "ssh"
    v = sessions._view(S(), P(pid=20, tty="/dev/ttys012", config_dir="", cwd="", host="mani"))
    assert seen == [("mani", "/Users/m/bh/.claude/projects/x/s1.jsonl")]
    assert v["host"] == "mani" and v["account"]["label"] == "mani"
    assert v["last_text"] == "好了" and v["name"] == "animyria" and v["context_pct"] is None


def test_local_view_host_is_local(monkeypatch):
    monkeypatch.setattr(sessions.store, "load", lambda name: {})
    monkeypatch.setattr(sessions, "_bg_labels", lambda pid, fresh=False: [])

    class S:
        id, tty, name = "tab1", "/dev/ttys001", "zsh"
    v = sessions._view(S(), P(pid=10, tty="/dev/ttys001", config_dir="", cwd="/w/proj"))
    assert v["host"] == "local"


# ---------------------------------------------------------------- 讀別台的紀錄檔


def test_read_remote_incremental(monkeypatch):
    calls = []
    files = {"v": b'{"type":"user","uuid":"u1","message":{"content":"hi"}}\n{"type":"assistant","uuid":"a1",'}

    def fake_ssh(ssh, cmd):
        calls.append(cmd)
        off = int(cmd.split("tail -c +")[1].split()[0]) - 1
        data = files["v"]
        return f"{len(data)}\n".encode() + data[off:]
    monkeypatch.setattr(transcripts, "_ssh", fake_ssh)
    monkeypatch.setattr(transcripts, "REMOTE_TTL", 0)
    p = "/r/s.jsonl"
    assert [e["uuid"] for e in transcripts.read_remote("mani", p)] == ["u1"]
    first = len(files["v"])
    files["v"] += b'"message":{"content":[]}}\n'
    assert [e["uuid"] for e in transcripts.read_remote("mani", p)] == ["u1", "a1"]
    # 第二次只要新增的那段（沒寫完的那行留在手上接起來）
    assert f"tail -c +{first + 1} " in calls[1]
    assert shlex.quote(p) in calls[0]


def test_read_remote_ssh_failure_keeps_old(monkeypatch):
    monkeypatch.setattr(transcripts, "_ssh", lambda ssh, cmd: None)
    monkeypatch.setattr(transcripts, "REMOTE_TTL", 0)
    assert transcripts.read_remote("mani", "/r/none.jsonl") == []


# ---------------------------------------------------------------- 開分頁


@pytest.fixture
def opened(monkeypatch):
    cmds = []
    monkeypatch.setattr(actions.iterm, "new_tab", lambda c: cmds.append(c) or "tab9")
    monkeypatch.setattr(actions.sessions, "remember_dir", lambda d: None)
    monkeypatch.setattr(actions.hosts, "remote_isdir", lambda h, d: d.endswith("animyria"))
    return cmds


def test_new_session_on_host_runs_ssh_launcher(opened):
    sid = actions.new_session("/Users/m/bh/Projects/animyria", "", "第一句", "abc-123-def", host="mani")
    assert sid == "tab9"
    argv = shlex.split(opened[0])
    assert argv[:2] == ["env", f"SESSION_REMOTE_PORT={actions.config.API_PORT}"]
    argv = argv[2:]
    assert argv[0].endswith("hooks/ssh-claude.sh")
    assert argv[1:5] == ["mani", "mani", "/Users/m/bh", "/Users/m/bh/Projects/animyria"]
    assert argv[5:] == ["--resume", "abc-123-def", "--", "第一句"]


def test_new_session_on_host_rejects_outside_and_unknown(opened):
    with pytest.raises(actions.BadRequest):
        actions.new_session("/Users/m/bh/Projects/../secret/animyria", "", host="mani")
    with pytest.raises(actions.BadRequest):
        actions.new_session("/Users/m/bh/Projects/other", "", host="mani")   # 那台沒有這個資料夾
    with pytest.raises(actions.BadRequest):
        actions.new_session("/Users/m/bh/Projects/animyria", "", host="desk")
    assert opened == []


def test_local_host_names_mean_local(opened, monkeypatch, tmp_path):
    monkeypatch.setattr(actions.config, "PROJECTS_ROOT", tmp_path)
    (tmp_path / "p").mkdir()
    monkeypatch.setattr(actions.accounts_repo, "load", lambda: [{"id": "default", "config_dir": "~/.claude"}])
    actions.new_session(str(tmp_path / "p"), "default", host="local")
    assert "ssh-claude.sh" not in opened[0] and "claude" in opened[0]


def test_host_list():
    assert hosts.names() == ["mani"]


# ---------------------------------------------------------------- 審查補的（PR #38 Codex）


def test_new_ssh_on_same_tty_does_not_reuse_old_record(monkeypatch):
    # 舊 ssh 斷線、SessionEnd 沒送到，同一格又開一條到同一台：新的還沒回報前不准套舊的對話
    sessions.apply_hook("Stop", "/dev/ttys012", 4321, "", {"session_id": "s1"}, host="mani")
    monkeypatch.setattr(sessions, "_scan_cache", (sessions.time.time() + 1, []))
    old = P(pid=20, tty="/dev/ttys012", config_dir="", cwd="", host="mani")
    rec = sessions._record_for(old)
    assert rec and rec["session_id"] == "s1"
    assert sessions._record_for(P(pid=99, tty="/dev/ttys012", config_dir="", cwd="", host="mani")) == {}
    # 新的那條回報了：整筆重來、綁到新的 ssh
    sessions.apply_hook("SessionStart", "/dev/ttys012", 5555, "", {"session_id": "s2"}, host="mani")
    monkeypatch.setattr(sessions, "_scan_cache", (sessions.time.time() + 1, []))
    assert sessions._record_for(P(pid=99, tty="/dev/ttys012", config_dir="", cwd="", host="mani"))["session_id"] == "s2"


def test_run_skips_host_after_connection_failure(monkeypatch):
    import subprocess
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
    monkeypatch.setattr(hosts.subprocess, "run", fake_run)
    monkeypatch.setattr(hosts, "_down", {})
    assert hosts.run("mani", "true") is None
    assert hosts.run("mani", "true") is None
    # 一台斷線不能讓列表的每一格都等滿逾時
    assert len(calls) == 1


def test_run_nonzero_exit_is_not_down(monkeypatch):
    import subprocess
    calls = []
    monkeypatch.setattr(hosts.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 1, b"", b""))
    monkeypatch.setattr(hosts, "_down", {})
    assert hosts.run("mani", "test -d /x") is None
    assert hosts.run("mani", "test -d /x") is None
    assert len(calls) == 2


def test_hosts_rejects_unsafe_names(tmp_path, monkeypatch):
    f = tmp_path / "h.json"
    f.write_text(json.dumps({"mani; printf X; #": HOSTS["mani"], "local": HOSTS["mani"], "ok-1": HOSTS["mani"]}))
    monkeypatch.setattr(config, "HOSTS_FILE", f)
    assert hosts.names() == ["ok-1"]


def test_ssh_launcher_quotes_remote_command(tmp_path):
    import os
    import subprocess
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    out = tmp_path / "argv"
    (bin_ / "tty").write_text("#!/bin/bash\necho /dev/ttys012\n")
    (bin_ / "ssh").write_text(f"#!/bin/bash\nprintf '%s\\n' \"${{@: -1}}\" > {out}\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
    home = "/Users/m/b h"
    subprocess.run([str(config.SSH_LAUNCHER), "mani", "mani", home, "/Users/m/b h/Projects/a b", "--", "x; echo HACK"],
                   env=env, check=True)
    remote = out.read_text().rstrip("\n")
    # 那台的 shell 拆開來：每個值都是一整個字、沒有多跑指令
    words = shlex.split(remote)
    assert words[:4] == ["SESSION_REMOTE_TTY=/dev/ttys012", "SESSION_REMOTE_HOST=mani", "SESSION_REMOTE_PORT=25012",
                         f"REMOTE_HOME={home}"]
    assert words[4:] == [f"{home}/Projects/session-remote/hooks/remote-claude.sh", "/Users/m/b h/Projects/a b",
                         "--", "x; echo HACK"]
    bad = subprocess.run([str(config.SSH_LAUNCHER), "mani", "mani; printf INJECTED; #", home, "/d"], env=env,
                         capture_output=True, text=True)
    assert bad.returncode == 2


def test_stale_scan_does_not_bind_new_record_to_old_ssh(monkeypatch):
    # 同格重開 ssh、新的 SessionStart 已到，但程序清單快取還是舊的那條：不准把新紀錄綁到舊 ssh
    monkeypatch.setattr(sessions, "_scan_cache", (0.0, []))
    sessions.apply_hook("SessionStart", "/dev/ttys012", 5555, "", {"session_id": "s2"}, host="mani")
    old = P(pid=20, tty="/dev/ttys012", config_dir="", cwd="", host="mani")
    assert sessions._record_for(old)["session_id"] == "s2"   # 先照舊給，但不綁
    monkeypatch.setattr(sessions, "_scan_cache", (sessions.time.time() + 1, []))
    new = P(pid=99, tty="/dev/ttys012", config_dir="", cwd="", host="mani")
    assert sessions._record_for(new)["session_id"] == "s2"
    assert sessions._record_for(old) == {}


def test_install_remote_quotes_home(tmp_path):
    import os
    import subprocess
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "cmds"
    (bin_ / "ssh").write_text(f"#!/bin/bash\ncat > /dev/null\nprintf '%s\\n' \"${{@: -1}}\" >> {log}\n")
    (bin_ / "ssh").chmod(0o755)
    hf = tmp_path / "h.json"
    home = "/Users/m/b h/$(printf EXECUTED)"
    hf.write_text(json.dumps({"mani": {"ssh": "mani", "home": home, "projects": "/p"}}))
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "SESSION_REMOTE_HOSTS": str(hf)}
    root = config.SSH_LAUNCHER.parents[1]
    subprocess.run(["bash", "tools/install_remote.sh", "mani"], cwd=root, env=env, check=True, capture_output=True)
    dest = f"{home}/Projects/session-remote/hooks"
    cmds = log.read_text().splitlines()
    assert shlex.split(cmds[0]) == ["mkdir", "-p", dest]
    assert shlex.split(cmds[1]) == ["cat", ">", f"{dest}/report.mjs"]
    for c in cmds:
        assert "$(" not in c.replace("\\$(", "")


def test_unbound_record_older_than_ssh_is_not_used(monkeypatch):
    # 舊 session 還沒被讀過就斷線（沒綁 ssh pid）、SessionEnd 沒到，同格又開一條：紀錄比新 ssh 早，不准套
    sessions.apply_hook("Stop", "/dev/ttys012", 4321, "", {"session_id": "old"}, host="mani")
    monkeypatch.setattr(sessions, "_scan_cache", (sessions.time.time() + 100, []))
    new = P(pid=99, tty="/dev/ttys012", config_dir="", cwd="", host="mani", started=sessions.time.time() + 60)
    assert sessions._record_for(new) == {}
    # ssh 比紀錄早開（正常情況）：照用
    same = P(pid=99, tty="/dev/ttys012", config_dir="", cwd="", host="mani", started=sessions.time.time() - 5)
    assert sessions._record_for(same)["session_id"] == "old"


def test_etime_parse():
    assert procs._etime_s("05:07") == 307
    assert procs._etime_s(" 1:02:03\n") == 3723
    assert procs._etime_s("2-01:00:00") == 2 * 86400 + 3600
    assert procs._etime_s("") is None


def test_upload_for_remote_session_goes_to_that_host(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    tab = P(pid=20, tty="/dev/ttys012", config_dir="", cwd="", host="mani")
    monkeypatch.setattr(actions, "_require", lambda sid: (None, tab))
    sent = []

    def fake_run(ssh, cmd, timeout=4, input=None):
        sent.append((ssh, cmd, input))
        return b"/Users/m/bh/.session-remote/uploads/x.png"
    monkeypatch.setattr(hosts, "run", fake_run)
    got = actions.upload("tab1", b"PNG", "png")
    assert got == "/Users/m/bh/.session-remote/uploads/x.png"
    assert sent[0][0] == "mani" and sent[0][2] == b"PNG" and "/Users/m/bh/.session-remote/uploads" in sent[0][1]
    # 連不上：不准回這台的路徑假裝成功
    monkeypatch.setattr(hosts, "run", lambda *a, **k: None)
    with pytest.raises(actions.BadRequest):
        actions.upload("tab1", b"PNG", "png")


def test_remote_dir_with_space_is_unescaped():
    args = ("ssh -t mani SESSION_REMOTE_TTY=/dev/ttys012 SESSION_REMOTE_HOST=mani "
            "/Users/m/bh/Projects/session-remote/hooks/remote-claude.sh /Users/m/bh/Projects/my\\ project -- hi")
    assert procs._remote(args) == ("mani", "/Users/m/bh/Projects/my project")
