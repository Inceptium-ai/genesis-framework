"""ClaudeDriver: stream-json parsing against a fake `claude` on PATH —
final-result extraction, assistant-text callback, oversized lines, env
hygiene (ANTHROPIC_API_KEY never reaches the child)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import textwrap
from pathlib import Path

import pytest
from genesis_cli.runner.claude_driver import ClaudeDriver, check_cli

BIG = 300_000  # > asyncio's default 64 KB line cap


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch):
    def install(body: str) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        script = bin_dir / "claude"
        script.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(body))
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    return install


STREAMING_BODY = f"""
import json, os, sys
args = sys.argv[1:]
if args == ["--version"]:
    print("1.2.3 (fake)")
    sys.exit(0)
# Record what the driver passed and what env the child saw.
open("argv.json", "w").write(json.dumps(args))
open("env.json", "w").write(json.dumps(
    {{"has_api_key": "ANTHROPIC_API_KEY" in os.environ}}))
print(json.dumps({{"type": "system", "session_id": "sess-fake"}}))
print(json.dumps({{"type": "assistant", "session_id": "sess-fake",
                   "message": {{"content": [{{"type": "text", "text": "hello "}},
                                            {{"type": "text", "text": "world"}}]}}}}))
# An oversized single line must not kill the stream.
print(json.dumps({{"type": "tool_result", "data": "x" * {BIG}}}))
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                   "session_id": "sess-fake", "total_cost_usd": None,
                   "usage": {{"input_tokens": 123, "output_tokens": 45}}}}))
"""


async def test_driver_parses_stream_and_scrubs_env(tmp_path, fake_claude, monkeypatch):
    fake_claude(STREAMING_BODY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    ok, detail = check_cli()
    assert ok and "1.2.3" in detail

    ws = tmp_path / "ws"
    ws.mkdir()
    texts: list[str] = []
    result = await ClaudeDriver().run(
        "build it", workdir=ws, resume_session="old-sess",
        on_text=texts.append)

    assert result["status"] == "completed"
    assert result["session_id"] == "sess-fake"
    assert result["usage"]["input_tokens"] == 123
    assert result["usage"]["output_tokens"] == 45
    assert result["usage"]["cost_usd"] is None  # subscription: no dollar cost
    assert result["usage"]["duration_s"] is not None
    assert result["error"] is None
    assert texts == ["hello world"]

    argv = json.loads((ws / "argv.json").read_text())
    assert argv[:2] == ["-p", "build it"]
    for flag in ("--output-format", "--verbose", "--add-dir",
                 "--permission-mode", "--resume"):
        assert flag in argv
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert argv[argv.index("--resume") + 1] == "old-sess"
    assert argv[argv.index("--add-dir") + 1] == str(ws)
    # The subscription rule: the child never sees an API key.
    assert json.loads((ws / "env.json").read_text()) == {"has_api_key": False}


FAILING_BODY = """
import json, sys
if sys.argv[1:] == ["--version"]:
    print("1.2.3 (fake)"); sys.exit(0)
print(json.dumps({"type": "result", "subtype": "error", "is_error": True,
                  "session_id": "s2", "result": "budget exhausted",
                  "usage": {"input_tokens": 1, "output_tokens": 0}}))
sys.exit(1)
"""


async def test_driver_reports_cli_error(tmp_path, fake_claude):
    fake_claude(FAILING_BODY)
    ws = tmp_path / "ws"
    ws.mkdir()
    result = await ClaudeDriver().run("x", workdir=ws)
    assert result["status"] == "failed"
    assert "budget exhausted" in (result["error"] or "")


HANGING_BODY = """
import sys, time
if sys.argv[1:] == ["--version"]:
    print("1.2.3 (fake)"); sys.exit(0)
sys.stdout.write('{"type": "system", "session_id": "s3"}\\n')
sys.stdout.flush()
time.sleep(60)
"""


async def test_kill_marks_interrupted(tmp_path, fake_claude):
    fake_claude(HANGING_BODY)
    ws = tmp_path / "ws"
    ws.mkdir()
    driver = ClaudeDriver()
    task = asyncio.create_task(driver.run("x", workdir=ws))
    await asyncio.sleep(0.5)
    driver.kill()
    result = await asyncio.wait_for(task, timeout=10)
    assert result["status"] == "interrupted"


async def test_missing_cli_guidance(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    ok, detail = check_cli()
    assert ok is False and "PATH" in detail


# What the real CLI printed when the sign-in lapsed mid-run (runway, V1_T11):
# a "success" result whose text is the 401.
EXPIRED = ('Failed to authenticate. API Error: 401 {"type":"error","error":'
           '{"type":"authentication_error","message":"OAuth access token has '
           'expired. Re-authenticate to continue."}}')

EXPIRES_ONCE_BODY = """
import json, pathlib, sys
if sys.argv[1:] == ["--version"]:
    print("1.2.3 (fake)"); sys.exit(0)
seen = pathlib.Path("calls.txt")
n = int(seen.read_text()) + 1 if seen.exists() else 1
seen.write_text(str(n))
if n <= LIMIT:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                      "session_id": "s1", "result": EXPIRED, "usage": {}}))
    sys.exit(1)
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "session_id": "s1", "result": "done", "usage": {}}))
"""


def _expiring(limit: int) -> str:
    return (EXPIRES_ONCE_BODY.replace("LIMIT", str(limit))
            .replace("EXPIRED", repr(EXPIRED)))


async def test_lapsed_sign_in_is_retried_once(tmp_path, fake_claude):
    fake_claude(_expiring(1))
    ws = tmp_path / "ws"
    ws.mkdir()
    result = await ClaudeDriver().run("x", workdir=ws)
    assert (ws / "calls.txt").read_text() == "2"
    assert result["status"] == "completed"
    assert not result["error"]


async def test_signed_out_says_what_to_do(tmp_path, fake_claude):
    fake_claude(_expiring(99))
    ws = tmp_path / "ws"
    ws.mkdir()
    result = await ClaudeDriver().run("x", workdir=ws)
    assert (ws / "calls.txt").read_text() == "2"      # one retry, no loop
    assert result["status"] != "completed"
    assert "sign in again" in result["error"]
    assert "401" not in result["error"]


# What the real CLI does when the agent leaves a command running (Status
# Board, V1_T2 and V1_T3): it prints its result, then stays alive for as long
# as that command does. The command here is in a process group of its own,
# as the CLI's are.
LINGERING_BODY = """
import json, os, subprocess, sys, time
if sys.argv[1:] == ["--version"]:
    print("1.2.3 (fake)"); sys.exit(0)
open("env.json", "w").write(json.dumps(
    {"background_off": os.environ.get("CLAUDE_CODE_DISABLE_BACKGROUND_TASKS")}))
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                         start_new_session=True)
open("child.pid", "w").write(str(child.pid))
print(json.dumps({"type": "result", "subtype": "success", "is_error": False,
                  "session_id": "s4", "usage": {"input_tokens": 1, "output_tokens": 1}}))
sys.stdout.flush()
time.sleep(120)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_session_ends_with_its_result_not_with_what_it_left_running(
        tmp_path, fake_claude, monkeypatch):
    from genesis_cli.runner import claude_driver

    monkeypatch.setattr(claude_driver, "_EXIT_GRACE_S", 0.5)
    fake_claude(LINGERING_BODY)
    ws = tmp_path / "ws"
    ws.mkdir()
    result = await asyncio.wait_for(ClaudeDriver().run("x", workdir=ws), timeout=20)

    assert result["status"] == "completed"
    assert result["error"] is None
    assert result["session_id"] == "s4"
    # Nothing the session started is left behind on the machine.
    child = int((ws / "child.pid").read_text())
    for _ in range(50):
        if not _alive(child):
            break
        await asyncio.sleep(0.1)
    assert not _alive(child)
    # And the CLI is told not to move slow commands to the background.
    assert json.loads((ws / "env.json").read_text()) == {"background_off": "1"}


async def test_kill_stops_what_the_session_started(tmp_path, fake_claude):
    report = 'print(json.dumps({"type": "result"'
    fake_claude(LINGERING_BODY.replace(report, "time.sleep(120)\n" + report))
    ws = tmp_path / "ws"
    ws.mkdir()
    driver = ClaudeDriver()
    task = asyncio.create_task(driver.run("x", workdir=ws))
    for _ in range(100):
        if (ws / "child.pid").exists() and (ws / "child.pid").read_text():
            break
        await asyncio.sleep(0.1)
    child = int((ws / "child.pid").read_text())
    driver.kill()
    result = await asyncio.wait_for(task, timeout=10)
    assert result["status"] == "interrupted"
    for _ in range(50):
        if not _alive(child):
            break
        await asyncio.sleep(0.1)
    assert not _alive(child)
