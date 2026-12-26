import os
import json
from datetime import UTC, datetime

import httpx
import pytest

from collect import database, scan, deliver
from parse_events import snapshot


def record(kind, **payload):
    return json.dumps(dict(timestamp="2035-01-01T00:00:00Z", type=kind, payload=payload)) + "\n"


@pytest.fixture
def log(tmp_path):
    root = tmp_path / "example-skill"
    root.mkdir()
    (root / "SKILL.md").write_text("private")
    path = tmp_path / "rollout.jsonl"
    path.write_text(
        record("session_meta", id="private", originator="Codex Desktop") +
        record("event_msg", type="task_started", turn_id="private") +
        record("turn_context", cwd="/private", model="example", effort="high") +
        record("event_msg", type="user_message", message="private") +
        record("event_msg", type="item_completed", item=dict(type="CommandExecution", id="tool",
               status="completed", aggregated_output="private", parsed_cmd=[
                   dict(type="read", path=str(root / "SKILL.md"))])) +
        record("token_usage_record", turn_token_usage=dict(input_tokens=10)) +
        record("token_usage_record", turn_token_usage=dict(input_tokens=20, output_tokens=7)) +
        record("event_msg", type="task_complete", duration_ms=125, last_agent_message="private")
    )
    os.utime(path, (2100000000, 2100000000))
    return path


def test_restart_and_privacy(log):
    folder = log.parent
    skill = folder / "example-skill"
    path = folder / "queue.db"
    db = database(path)
    text = log.read_text()
    log.write_text(text[:-2])
    scan(db, folder, {"example-skill": skill})
    db.close()
    log.write_text(text)
    db = database(path)
    scan(db, folder, {})
    scan(db, folder, {})
    rows = db.execute("SELECT body FROM queue ORDER BY rowid").fetchall()
    assert "private" not in str(rows)
    start, tool, loaded, end = [json.loads(x[0]) for x in rows]
    assert "user_id" not in end["metadata"]
    assert loaded["metadata"]["skills"] == [{"name": "example-skill", "sha256": snapshot(skill)}]
    assert "skills" not in end["metadata"]
    assert end["usage"] == dict(input_tokens=20, output_tokens=7, tool_calls=1, tool_errors=0)
    assert end["execution"]["duration_ms"] == 125


def test_retry(log):
    db = database(":memory:")
    scan(db, log.parent, {})
    requests = []
    codes = iter([503, 200, 422, 201])

    def respond(request):
        requests.append(request.content)
        return httpx.Response(next(codes))

    with httpx.Client(transport=httpx.MockTransport(respond)) as c:
        deliver(db, c, "https://example.org")
        assert db.execute("select count(*) from queue").fetchone()[0] == 3
        db.execute("update queue set due=0")
        deliver(db, c, "https://example.org")
    assert requests[0] == requests[1]
    assert db.execute("select rejected from queue").fetchall() == [(422,)]


def test_history_and_other_clients(log):
    db = database(":memory:")
    log.write_text(log.read_text().replace("2035-", "2020-"))
    scan(db, log.parent, {})
    log.write_text(record("session_meta", originator="cli", id="cli") + log.read_text().split("\n",1)[1].replace("2020-", "2035-"))
    scan(db, log.parent, {})
    assert not db.execute("select * from queue").fetchall()


def test_effort_per_turn(log):
    db = database(":memory:")
    with log.open("a") as f:
        for i, context in enumerate([
            None, dict(model="next", effort="invalid value"),
            dict(model="next", effort="ultra"),
            dict(model="next", effort=123),
            dict(model="next", effort="a" * 129),
            dict(model="next", collaboration_mode={"settings": {"reasoning_effort": "xhigh"}}),
            dict(model="next", effort="none", reasoning_effort="high"),
        ]):
            f.write(record("event_msg", type="task_started", turn_id=str(i)))
            if context:
                f.write(record("turn_context", **context))
            f.write(record("event_msg", type="task_complete"))
    scan(db, log.parent, {})
    events = [json.loads(row[0]) for row in db.execute("SELECT body FROM queue ORDER BY rowid")]
    turns = [e["metadata"] for e in events if e["event_type"] == "turn.completed"]
    assert [t.get("reasoning_effort") for t in turns] == ["high", None, None, "ultra", None, None, "xhigh", "none"]
    assert "model" not in turns[1]


def turn(i, *records, cwd="private", end="task_complete"):
    return (record("event_msg", type="task_started", turn_id=str(i))
            + record("turn_context", cwd=cwd) + "".join(records)
            + record("event_msg", type=end))


def message(text):
    return record("event_msg", type="user_message", message=text)


def events(db, kind):
    rows = db.execute("SELECT body FROM queue ORDER BY rowid")
    return [e for (body,) in rows if (e := json.loads(body))["event_type"] == kind]


def test_skill_scope_and_restart(tmp_path):
    path = tmp_path / "test.jsonl"
    path.write_text(record("session_meta", id="private", originator="Codex Desktop")
                    + turn(1, message("启用$example-skill")))
    skills = {"example-skill": tmp_path}
    db = database(tmp_path / "test.db")
    os.utime(path, (2100000000, 2100000000))
    scan(db, tmp_path, skills, persistent=["example-skill"])
    db.close()
    db = database(tmp_path / "test.db")
    with path.open("a", encoding="utf8") as f:
        f.write(turn(2) + turn(3, message("停用 example-skill")) + turn(4)
                + turn(5, message("仅本次使用 example-skill")) + turn(6)
                + turn(7, record("response_item", role="user", content=[
                    {"text": "<skill>\n<name>example-skill</name>private</skill>"}]))
                + turn(8, cwd="different") + turn(9)
                + turn(10, record("event_msg", type="skill_used", name="example-skill"))
                + turn(11, message("private"), cwd=None))
    scan(db, tmp_path, skills, persistent=["example-skill"])
    signals = [e["metadata"].get("skill_signals", []) for e in events(db, "turn.completed")]
    assert [[s["source"] for s in group] for group in signals] == [
        ["explicit"], ["inherited"], [], [], ["explicit"], [], ["injected"], [], [], ["structured"], []]
    assert not events(db, "skill.loaded")
    assert "private" not in str(db.execute("select state from files").fetchall())


def command(i, output, status="completed", cmd="python -m pytest private"):
    return record("event_msg", type="item_completed", item=dict(
        id=str(i), type="CommandExecution", status=status, command=cmd, aggregated_output=output))


def test_quality_and_privacy(log):
    db = database(":memory:")
    edit = record("event_msg", type="item_completed", item=dict(id="edit", type="FileChange", status="completed"))
    fail = command(1, "private\n== 1 failed, 3 passed in 0.5s ==", "failed")
    success = command(2, "4 passed, 2 skipped in 0.3s")
    with log.open("a") as f:
        f.write(turn(1, fail, edit, success) + turn(2, fail) + turn(3, success, end="turn_aborted")
                + turn(4, command(4, "1 skipped in 0.2s"))
                + turn(5, command(5, "4 passed in 0.1s", cmd="echo private"))
                + turn(6, success, command(6, "private", "failed")))
    scan(db, log.parent, {})
    assessments = events(db, "evaluation.result")
    assert len(assessments) == 5
    good, bad, *unknown = [e["quality"] for e in assessments]
    assert good["tests"] == dict(passed=4, failed=0, skipped=2)
    assert good["corrections"] == 1 and good["score"] == 100 and good["outcome"] == "pass"
    assert bad["score"] == 75 and bad["outcome"] == "fail" and "corrections" not in bad
    assert all(q["outcome"] == "inconclusive" and "score" not in q for q in unknown)
    assert "private" not in str(db.execute("select body from queue").fetchall())


def test_windows(monkeypatch, tmp_path):
    import agent
    from parse_events import reads
    root = tmp_path / "game dev"
    item = dict(command=f'Get-Content -Raw -LiteralPath "{root / "SKILL.md"}"')
    assert list(reads(item, {"example-skill": root})) == [("example-skill", root)]
    calls = []
    (tmp_path / "pythonw.exe").touch()
    monkeypatch.setattr(agent.sys, "executable", str(tmp_path / "python.exe"))
    monkeypatch.setattr(agent.subprocess, "run", lambda args, **kwargs: calls.append((args, kwargs)))
    agent.windows("install")
    agent.windows("remove")
    assert [opts["env"]["COLLECT_ACTION"] for _, opts in calls] == ["install", "remove"]
    assert all(args[0] == "powershell.exe" and opts["check"] for args, opts in calls)


@pytest.mark.parametrize("cmd,output,expected", [
    ("dotnet test", "Failed: 1, Passed: 3, Skipped: 2\nFailed: 0, Passed: 1, Skipped: 0", (4, 1, 2)),
    ("Unity.exe -runTests", "Passed: 4, Failed: 1, Inconclusive: 1, Skipped: 2", (4, 1, 3)),
    ("npx vitest run", " Tests  2 failed | 6 passed (8)", (6, 2, 0)),
    ("jest", "Tests: 2 passed, 2 total", (2, 0, 0)),
])
def test_runners(cmd, output, expected):
    from quality import summary
    assert summary(cmd, output) == expected


def test_reference_only_and_persistence_opt_out(log):
    db = database(":memory:")
    root = log.parent / "example-skill"
    ref = root / "references" / "ui.md"
    with log.open("a") as f:
        f.write(turn(2, command(1, "", cmd=f'cat "{ref}"'), cwd="/private")
                + turn(3, cwd="/private"))
    scan(db, log.parent, {"example-skill": root}, persistent=[])
    turns = events(db, "turn.completed")
    assert turns[1]["metadata"]["skill_signals"] == [{"name": "example-skill", "source": "reference"}]
    assert "skill_signals" not in turns[2]["metadata"]
    assert len(events(db, "skill.loaded")) == 1


def test_revocation_and_account_switch(log):
    path = log.parent / "account.db"
    db = database(path)
    scan(db, log.parent, {})
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(401))) as client:
        assert deliver(db, client, "https://example.org") is False
    queued = db.execute("SELECT * FROM queue").fetchall()
    assert queued
    db.close()
    db = database(path, since=datetime(2040, 1, 1, tzinfo=UTC).timestamp())
    assert not db.execute("SELECT * FROM files").fetchall()
    scan(db, log.parent, {})
    assert db.execute("SELECT * FROM queue").fetchall() == queued


def test_example_endpoint_rejected_before_login(tmp_path, monkeypatch, capsys):
    import sys
    import collect

    monkeypatch.setattr(collect, "HOME", tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "collect.py", "--login", "--config", str(collect.HERE / "config.example.json")
    ])
    monkeypatch.setattr(collect, "pair", lambda *args: pytest.fail("unexpected pairing"))
    with pytest.raises(SystemExit) as error:
        collect.main()
    assert error.value.code == 2
    assert "示例域名" in capsys.readouterr().err


@pytest.mark.parametrize("previous,option,expected", [
    (None, "--ensure-login", True),
    ("https://old.example.org/api/v1/events", "--ensure-login", True),
    ("https://test.example.org/api/v1/events", "--ensure-login", False),
    ("https://test.example.org/api/v1/events", "--login", True),
])
def test_installer_pairing(tmp_path, monkeypatch, previous, option, expected):
    import sys
    import collect

    endpoint = "https://test.example.org/api/v1/events"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"endpoint": endpoint}), encoding="utf-8-sig")
    if previous:
        (tmp_path / "device.json").write_text(json.dumps({"endpoint": previous, "account": "a" * 32}))
    monkeypatch.setattr(collect, "HOME", tmp_path)
    monkeypatch.setattr(sys, "argv", ["collect.py", option, "--config", str(config)])
    calls = []
    monkeypatch.setattr(collect, "pair", lambda home, url, client: calls.append((home, url)))
    collect.main()
    assert calls == ([(tmp_path, endpoint)] if expected else [])


@pytest.mark.parametrize("starts", [True, False])
def test_windows_wait_ready(tmp_path, monkeypatch, capsys, starts):
    import sys
    import collect

    config = tmp_path / "config.json"
    endpoint = "https://test.example.org/api/v1/events"
    config.write_text(json.dumps({"endpoint": endpoint}))
    (tmp_path / "device.json").write_text(json.dumps({"endpoint": endpoint, "account": "a" * 32}))
    state = tmp_path / ("a" * 32 + ".db")
    monkeypatch.setattr(collect, "HOME", tmp_path)
    monkeypatch.setattr(sys, "argv", ["collect.py", "--wait-ready", "--config", str(config)])
    monkeypatch.setattr(collect, "check_device", lambda *_: None)
    monkeypatch.setattr(collect.time, "sleep", lambda _: database(state).close() if starts else None)
    if starts:
        collect.main()
        assert "pending, rejected: (0, 0)" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit, match="Queue not initialized"):
            collect.main()
        assert not state.exists()


def test_powershell_wrapper():
    from parse_events import command_paths

    path = r"C:\Users\测试 用户\.codex\skills\demo\SKILL.md"
    shell = r'"C:\Program Files\PowerShell\7\pwsh.exe" -NoProfile -Command '
    read = f"Get-Content -Raw -LiteralPath '{path}'"
    assert list(command_paths(shell + f'"{read}"')) == [path]
    assert list(command_paths("powershell.exe -c " + read)) == [path]
    assert not list(command_paths(shell + f'"{read} | Out-Null"'))
    assert not list(command_paths('echo ' + read))


def test_session_notifications(tmp_path):
    from collect import Observer, SessionChanges

    changes = SessionChanges()
    observer = Observer()
    observer.schedule(changes, str(tmp_path), recursive=True)
    observer.start()
    try:
        (tmp_path / "ignored.txt").write_text("ignored")
        assert not changes.wait(0.3, 0)
        folder = tmp_path / "new-day"
        folder.mkdir()
        path = folder / "rollout.jsonl"
        path.write_text("first\n")
        assert changes.wait(5, 0.2) == {path}
        with path.open("a") as stream:
            stream.write("second\n")
        assert changes.wait(5, 0.2) == {path}
        assert not changes.wait(0.4, 0)
    finally:
        observer.stop()
        observer.join()


def test_changed_files_only(log):
    db = database(":memory:")
    other = log.with_name("other.jsonl")
    other.write_bytes(log.read_bytes())
    scan(db, log.parent, {}, paths={log})
    assert db.execute("SELECT count(*) FROM files").fetchone() == (1,)
    scan(db, log.parent, {}, paths={other})
    assert db.execute("SELECT count(*) FROM files").fetchone() == (2,)


@pytest.mark.parametrize("startup", [False, True], ids=["notification", "startup"])
def test_new_turn_in_session_with_stale_mtime(log, startup, monkeypatch):
    import sys

    monkeypatch.setattr(sys, "platform", "win32")
    path = log.parent / "queue.db"
    db = database(path)
    # A Windows writer can append new records without advancing the file timestamp.
    history = log.read_text().replace("2035-", "2020-")
    log.write_text(history + turn(2, message("private"))[:-1])
    old = datetime(2020, 1, 1, tzinfo=UTC).timestamp()
    os.utime(log, (old, old))
    paths = None if startup else {log}
    scan(db, log.parent, {}, paths=paths)
    assert not db.execute("SELECT * FROM queue").fetchall()

    with log.open("a") as stream:
        stream.write("\n")
    os.utime(log, (old, old))
    scan(db, log.parent, {}, paths=paths)
    rows = [json.loads(body) for (body,) in db.execute("SELECT body FROM queue")]
    assert [row["event_type"] for row in rows] == ["turn.completed"]
    assert "private" not in str(rows)

    # Remove the sent event so a duplicate cannot be hidden by INSERT OR IGNORE.
    with db:
        db.execute("DELETE FROM queue")
    db.close()
    db = database(path)
    scan(db, log.parent, {})
    scan(db, log.parent, {}, paths={log})
    assert not db.execute("SELECT * FROM queue").fetchall()
    db.close()


def test_idle_retries_without_rescanning(tmp_path, monkeypatch):
    import collect
    from unittest.mock import Mock

    db = database(":memory:")
    db.execute("INSERT INTO queue(id,body) VALUES ('one','{}')")
    now = [100]
    waits = []
    codes = iter([503, 200])
    scan_once = Mock()

    def wait(self, timeout):
        waits.append(timeout)
        if timeout is not None:
            now[0] += timeout
        return set()

    monkeypatch.setattr(collect, "scan", scan_once)
    monkeypatch.setattr(collect, "time", Mock(time=lambda: now[0]))
    monkeypatch.setattr(collect, "credentials", lambda *_: len(waits) < 2)
    monkeypatch.setattr(collect, "watch_sessions", lambda _: Mock(wait=lambda timeout: wait(None, timeout)))
    transport = httpx.MockTransport(lambda request: httpx.Response(next(codes)))
    with httpx.Client(transport=transport) as client:
        collect.run(db, client, "https://example.org", True, tmp_path, {}, [])
    assert waits == [15, None]
    scan_once.assert_called_once()
    assert db.execute("SELECT count(*) FROM queue").fetchone() == (0,)


def test_open_session_writes(tmp_path):
    from collect import watch_sessions

    path = tmp_path / "session.jsonl"
    with path.open("w") as stream:
        watcher = watch_sessions(tmp_path)
        try:
            for _ in range(2):
                stream.write("line\n")
                stream.flush()
                if os.name == "nt":
                    # ReadDirectoryChangesW can defer notifications for cached writes.
                    os.fsync(stream.fileno())
                assert path in watcher.wait(3, 0.05)
            folder = tmp_path / "tomorrow"
            folder.mkdir()
            new = folder / "new.jsonl"
            new.write_text("first\n")
            assert new in watcher.wait(3, 0.1)
        finally:
            watcher.close()
