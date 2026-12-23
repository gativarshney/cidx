"""Answers cite a definition's full line span, not only its first line.

An agent that knows only ``path:847`` has to read the file (or guess a
window) to see the definition. With ``path:847-962`` it reads exactly those
lines. On Django's non-test Python definitions the cited span is a median 72
tokens against 4,168 for the whole file (ADR-019), so the span is the part
of the answer that saves the most.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from cidx.cli import main
from cidx.core import indexer
from cidx.core.store import Store
from cidx.ranking import budget

APP = (
    b"LIMIT = 10\n"
    b"\n"
    b"\n"
    b"class Repo:\n"
    b"    def save(self, item):\n"
    b"        check(item)\n"
    b"        return item\n"
    b"\n"
    b"\n"
    b"def check(item):\n"
    b"    return item is not None\n"
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "app.py").write_bytes(APP)
    return root


@pytest.fixture
def isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    cache = tmp_path / "cache"
    monkeypatch.setenv("LOCALAPPDATA", str(cache))
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    return cache


def test_line_span_collapses_single_lines() -> None:
    assert budget.line_span(7, 7) == "7"
    assert budget.line_span(7, 12) == "7-12"


def test_symbol_line_cites_the_whole_definition(repo: Path, tmp_path: Path) -> None:
    with Store.open(tmp_path / "i.db") as store:
        indexer.index_repository(repo, store)
        (save,) = store.lookup_exact("Repo.save")
        (limit,) = store.lookup_exact("LIMIT")
    assert budget.symbol_line(save).startswith("Repo.save  method  app.py:5-7  def")
    assert budget.symbol_line(limit) == "LIMIT  const  app.py:1"


def _mcp(repo: Path, db: Path, tool: str, arguments: dict) -> str:
    from cidx.mcp.server import create_server

    content, _ = asyncio.run(create_server(repo, db).call_tool(tool, arguments))
    return content[0].text


def test_mcp_answers_carry_ranges(repo: Path, tmp_path: Path) -> None:
    db = tmp_path / "i.db"
    with Store.open(db) as store:
        indexer.index_repository(repo, store)
    assert "app.py:5-7" in _mcp(repo, db, "find_definition", {"name": "Repo.save"})
    assert "app.py:10-11" in _mcp(repo, db, "search_symbols", {"query": "check"})
    outline = _mcp(repo, db, "outline_file", {"path": "app.py"}).splitlines()
    assert outline[0].startswith("1  LIMIT  const")
    assert any(line.startswith("4-7  Repo  class") for line in outline)
    assert any(line.startswith("5-7  Repo.save  method") for line in outline)


def test_cli_answers_carry_ranges(repo, isolated_cache, capsys) -> None:
    assert main(["index", "--repo", str(repo)]) == 0
    capsys.readouterr()
    assert main(["query", "Repo.save", "--repo", str(repo)]) == 0
    assert "app.py:5-7" in capsys.readouterr().out
    assert main(["query", "app.py", "--outline", "--repo", str(repo)]) == 0
    assert "5-7" in capsys.readouterr().out


def test_server_tells_agents_when_to_use_it_and_when_not(tmp_path: Path) -> None:
    from cidx.mcp.server import create_server

    instructions = create_server(tmp_path, tmp_path / "i.db").instructions
    assert instructions, "the server must ship usage guidance for agents"
    for needle in ("find_definition", "start-end", "grep", "name-only"):
        assert needle in instructions, needle
    assert len(instructions) // 4 < 250, "guidance is paid for on every session"
