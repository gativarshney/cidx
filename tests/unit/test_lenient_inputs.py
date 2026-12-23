"""The tools accept names and paths the way agents actually write them.

Observed by calling the server over stdio on Django with realistic inputs:
``Model.save()``, `` Model.save ``, ``django.db.models.Model``, an absolute
path, and ``django/shortcuts.py:79`` all came back as a miss telling the
agent to fall back to grep, although the index held the answer. An empty
search returned a page of arbitrary symbols, and a 5,000-character query was
echoed back whole, past the token budget.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from cidx.cli import main
from cidx.core import indexer, query
from cidx.core.store import Store

MODELS = (
    b"class Model:\n"
    b"    def save(self):\n"
    b"        return 1\n"
    b"\n"
    b"\n"
    b"def helper():\n"
    b"    return Model()\n"
)
OTHER = b"class Model:\n    pass\n\n\ndef use():\n    return helper()\n"


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> tuple[Path, Path]:
    root = tmp_path_factory.mktemp("lenient")
    repo = root / "repo"
    (repo / "pkg" / "db").mkdir(parents=True)
    (repo / "pkg" / "db" / "models.py").write_bytes(MODELS)
    (repo / "pkg" / "other.py").write_bytes(OTHER)
    db = root / "index.db"
    with Store.open(db) as store:
        indexer.index_repository(repo, store)
    return repo, db


def _call(built, tool: str, **arguments) -> str:
    from cidx.mcp.server import create_server

    repo, db = built
    content, _ = asyncio.run(create_server(repo, db).call_tool(tool, arguments))
    return content[0].text


@pytest.mark.parametrize(
    "name",
    ["Model.save()", " Model.save ", "Model.save(self)", "`Model.save`"],
)
def test_call_syntax_and_whitespace_are_ignored(built, name: str) -> None:
    text = _call(built, "find_definition", name=name)
    assert text.startswith("Model.save  method  pkg/db/models.py:2-3")
    assert "grep" not in text


def test_clean_symbol_name() -> None:
    assert query.clean_symbol_name("  Repo.save(item, 1) ") == "Repo.save"
    assert query.clean_symbol_name("`helper()`") == "helper"
    assert query.clean_symbol_name("plain") == "plain"


def test_import_style_path_finds_the_symbol_in_that_module(built) -> None:
    text = _call(built, "find_definition", name="pkg.db.models.Model")
    rows = [line for line in text.splitlines() if line.startswith("Model  class")]
    assert rows == ["Model  class  pkg/db/models.py:1-3  class Model"], (
        "the module prefix must narrow two same-named classes to one"
    )
    assert "matched by its trailing name `Model`" in text


def test_dotted_method_path_keeps_the_class_qualifier(built) -> None:
    text = _call(built, "find_definition", name="pkg.db.models.Model.save")
    assert text.startswith("Model.save  method  pkg/db/models.py:2-3")
    assert "matched by its trailing name `Model.save`" in text


def test_unknown_prefix_still_matches_and_says_how(built) -> None:
    text = _call(built, "find_definition", name="self.helper")
    assert text.startswith("helper  function  pkg/db/models.py:6-7")
    assert "matched by its trailing name `helper`" in text


def test_exact_match_gets_no_note(built) -> None:
    assert "trailing name" not in _call(built, "find_definition", name="Model.save")


def test_references_accept_the_same_spellings(built) -> None:
    text = _call(built, "find_references", name="pkg.db.models.helper()")
    assert "pkg/other.py:6  helper" in text


@pytest.mark.parametrize(
    "spelling",
    [
        "pkg/db/models.py",
        "pkg\\db\\models.py",
        "./pkg/db/models.py",
        "/pkg/db/models.py",
        "pkg/db/models.py:2",
        "pkg/db/models.py:2-3",
        "pkg/db/models",
    ],
)
def test_outline_accepts_common_path_spellings(built, spelling: str) -> None:
    text = _call(built, "outline_file", path=spelling)
    assert text.startswith("1-3  Model  class"), text


def test_outline_accepts_an_absolute_path_inside_the_repo(built) -> None:
    repo, _ = built
    text = _call(built, "outline_file", path=str(repo / "pkg" / "db" / "models.py"))
    assert text.startswith("1-3  Model  class")


def test_empty_search_is_a_miss_not_a_page_of_everything(built) -> None:
    text = _call(built, "search_symbols", query="   ")
    assert "Model" not in text
    assert "empty" in text and "grep" in text


def test_a_huge_input_is_not_echoed_back(built) -> None:
    for tool, arguments in (
        ("search_symbols", {"query": "x" * 5000}),
        ("find_definition", {"name": "y" * 5000}),
        ("outline_file", {"path": "z" * 5000}),
    ):
        text = _call(built, tool, **arguments)
        assert len(text) // 4 < 120, f"{tool} echoed {len(text) // 4} tokens"


def test_cli_accepts_the_same_spellings(built, tmp_path, monkeypatch, capsys) -> None:
    repo, _ = built
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    assert main(["index", "--repo", str(repo)]) == 0
    capsys.readouterr()
    assert main(["query", "pkg.db.models.Model.save()", "--repo", str(repo)]) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("Model.save  method  pkg/db/models.py:2-3")
    assert "trailing name" in captured.err
    assert (
        main(["query", "pkg/db/models.py:2-3", "--outline", "--repo", str(repo)]) == 0
    )
    assert "Model" in capsys.readouterr().out
