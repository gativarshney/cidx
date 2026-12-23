"""Tests for scripts/claude_code_ab.py: the plumbing, not the outcome.

The real run needs a logged-in Claude Code, so these tests drive the script
with a stand-in ``claude`` that prints canned stream-json. Its numbers are
invented and prove nothing about cidx; what is under test is that both arms
get identical conditions apart from the cidx server, that the log is parsed
and checked correctly, and that the table comes from the JSONL alone.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from benchmark.runners.tasks import Task

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "claude_code_ab.py"

FAKE_CLAUDE = r"""
import json, os, sys
argv = sys.argv[1:]
if argv == ["--version"]:
    print("9.9.9 (stand-in)"); raise SystemExit
def emit(obj): print(json.dumps(obj))
if os.environ.get("FAKE_CLAUDE_LOGGED_OUT"):
    emit({"type": "result", "is_error": True, "result": "Not logged in"})
    raise SystemExit
with_cidx = "--mcp-config" in argv
emit({"type": "system", "subtype": "init",
      "mcp_servers": [{"name": "cidx", "status": "connected"}] if with_cidx else []})
names = ["mcp__cidx__find_definition"] if with_cidx else ["Grep", "Read"]
emit({"type": "assistant", "message": {"content": [
    {"type": "text", "text": "looking"},
    *[{"type": "tool_use", "name": n, "input": {}} for n in names]]}})
print("not json, must be skipped")
emit({"type": "result", "is_error": False, "result": "It is in app.py:4",
      "num_turns": 2, "total_cost_usd": 0.01, "duration_ms": 1200,
      "usage": {"input_tokens": 10, "cache_creation_input_tokens": 100,
                "cache_read_input_tokens": 400 if with_cidx else 4000,
                "output_tokens": 50}})
"""


@pytest.fixture
def ab():
    spec = importlib.util.spec_from_file_location("claude_code_ab", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def fake_claude(tmp_path: Path) -> str:
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE, encoding="utf-8")
    return f'"{sys.executable}" "{script}"'


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ab) -> Path:
    cache = tmp_path / "cache"
    monkeypatch.setenv("LOCALAPPDATA", str(cache))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    repos = tmp_path / "repos"
    (repos / "tiny").mkdir(parents=True)
    (repos / "tiny" / "app.py").write_text("\n\n\ndef target():\n    return 1\n")
    tasks = [
        Task("t-hit", "tiny", "dev", "Where is target?",
             {"type": "location", "file": "app.py", "line_between": [4, 5]}),
        Task("t-miss", "tiny", "dev", "Where is other?",
             {"type": "location", "file": "other.py"}),
    ]  # fmt: skip
    monkeypatch.setattr(ab.tasks_mod, "load_tasks", lambda: tasks)
    return tmp_path


def test_arms_differ_only_by_the_cidx_server(ab, tmp_path: Path) -> None:
    config = tmp_path / "c.json"
    builtin = ab.build_command(["claude"], "Q?", "sonnet", None)
    cidx = ab.build_command(["claude"], "Q?", "sonnet", config)
    assert "--mcp-config" not in builtin
    assert not any("mcp__" in part for part in builtin)
    assert cidx[cidx.index("--mcp-config") + 1] == str(config)
    allowed = cidx[cidx.index("--allowedTools") + 1].split(",")
    assert allowed == [*ab.BUILTIN_TOOLS, *(f"mcp__cidx__{t}" for t in ab.CIDX_TOOLS)]

    def shared(command: list[str]) -> list[str]:
        skip = {"--allowedTools", "--mcp-config"}
        kept, drop_next = [], False
        for part in command:
            if drop_next:
                drop_next = False
            elif part in skip:
                drop_next = True
            else:
                kept.append(part)
        return kept

    assert shared(builtin) == shared(cidx), "everything else must be identical"
    assert "--strict-mcp-config" in builtin and "--strict-mcp-config" in cidx
    assert builtin[builtin.index("--tools") + 1] == "Grep,Glob,Read"


def test_parse_stream_sums_tokens_and_lists_tools(ab) -> None:
    lines = [
        json.dumps({"type": "system", "subtype": "init",
                    "mcp_servers": [{"name": "cidx", "status": "connected"}]}),
        "garbage",
        json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__cidx__repo_map"},
            {"type": "text", "text": "x"}]}}),
        json.dumps({"type": "result", "is_error": False, "result": "a.py:1",
                    "num_turns": 3,
                    "usage": {"input_tokens": 1, "cache_read_input_tokens": 20,
                              "cache_creation_input_tokens": 300,
                              "output_tokens": 4000}}),
    ]  # fmt: skip
    parsed = ab.parse_stream(lines)
    assert parsed["total_tokens"] == 4321
    assert parsed["tools"] == ["mcp__cidx__repo_map"]
    assert parsed["mcp_status"] == {"cidx": "connected"}
    assert parsed["answer"] == "a.py:1" and parsed["is_error"] is False


def test_parse_stream_without_a_result_is_an_error(ab) -> None:
    parsed = ab.parse_stream(['{"type": "assistant", "message": {"content": []}}'])
    assert parsed["is_error"] is True and parsed["failure"] == "no result line"


def test_end_to_end_logs_every_episode_and_scores_from_the_log(
    ab, workspace: Path, fake_claude: str, capsys
) -> None:
    out = workspace / "raw.jsonl"
    code = ab.main(
        [
            "--claude",
            fake_claude,
            "--repos",
            str(workspace / "repos"),
            "--out",
            str(out),
        ]
    )
    assert code == 0
    episodes = [json.loads(line) for line in out.read_text().splitlines()]
    assert [(e["task_id"], e["arm"]) for e in episodes] == [
        ("t-hit", "builtin"),
        ("t-hit", "cidx"),
        ("t-miss", "cidx"),  # order alternates between tasks
        ("t-miss", "builtin"),
    ]
    assert [e["success"] for e in episodes] == [True, True, False, False]
    assert [e["cidx_calls"] for e in episodes] == [0, 1, 1, 0]
    assert episodes[0]["total_tokens"] == 4160 and episodes[1]["total_tokens"] == 560
    assert episodes[0]["claude_version"] == "9.9.9"

    printed = capsys.readouterr().out
    table = ab.score(out)
    assert table in printed, "the printed table is the one recomputed from the log"
    assert "| builtin | 2 | 1 (50%) | 4,160 |" in table
    assert "| cidx | 2 | 1 (50%) | 560 |" in table
    assert table.splitlines()[3].endswith("| 2/2 |")


def test_not_logged_in_stops_before_any_episode(
    ab, workspace: Path, fake_claude: str, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_OUT", "1")
    out = workspace / "raw.jsonl"
    code = ab.main(
        [
            "--claude",
            fake_claude,
            "--repos",
            str(workspace / "repos"),
            "--out",
            str(out),
        ]
    )
    assert code == 1
    assert not out.exists()
    assert "Not logged in" in capsys.readouterr().err


def test_missing_repositories_are_reported(
    ab, workspace: Path, fake_claude: str, capsys
):
    code = ab.main(["--claude", fake_claude, "--repos", str(workspace / "nowhere")])
    assert code == 1
    assert "clone_datasets.py" in capsys.readouterr().err
