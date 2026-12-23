"""``total_matches`` is the true number of matches, not the query's LIMIT.

The truncation marker exists so an agent knows how much it is not seeing.
It used to report the size of the internally fetched page: on Django,
``find_references("Model.save")`` said ``total_matches: 200`` for 959
usages, ``find_definition("get")`` said 50 for 54 definitions, and
``repo_map`` said 50 for 3,043 files.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from cidx.core import indexer, query
from cidx.core.store import Store
from cidx.ranking import scorer


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> tuple[Path, Path]:
    root = tmp_path_factory.mktemp("totals")
    repo = root / "repo"
    repo.mkdir()
    for i in range(60):  # 60 definitions of one name, one per file
        (repo / f"mod_{i:02d}.py").write_text("def dup():\n    return 1\n")
    # 250 calls to a name defined nowhere: unresolved name-only references
    (repo / "caller.py").write_text("".join("ping()\n" for _ in range(250)))
    # 450 symbols sharing a substring, for the fuzzy search
    (repo / "many.py").write_text(
        "".join(f"def item_{i:03d}():\n    pass\n\n\n" for i in range(450))
    )
    db = root / "index.db"
    with Store.open(db) as store:
        indexer.index_repository(repo, store)
    return repo, db


def _total(repo: Path, db: Path, tool: str, arguments: dict) -> int:
    from cidx.mcp.server import create_server

    arguments = {**arguments, "max_tokens": 40}  # force truncation
    content, _ = asyncio.run(create_server(repo, db).call_tool(tool, arguments))
    match = re.search(r"truncated: true, total_matches: (\d+)", content[0].text)
    assert match, f"{tool} was not truncated:\n{content[0].text}"
    return int(match.group(1))


def test_count_functions_ignore_the_fetch_limit(built) -> None:
    _, db = built
    with Store.open(db) as store:
        assert len(query.find_definition(store, "dup")) == 50  # the page
        assert query.count_definitions(store, "dup") == 60  # the truth
        assert len(query.find_references(store, "ping")) == 200
        assert query.count_references(store, "ping") == 250
        rows, total = scorer.search_symbols(store, "item", limit=20)
        assert len(rows) == 20 and total == 450


def test_find_definition_reports_every_definition(built) -> None:
    assert _total(*built, "find_definition", {"name": "dup"}) == 60


def test_find_references_reports_every_usage(built) -> None:
    assert _total(*built, "find_references", {"name": "ping"}) == 250


def test_search_symbols_reports_every_match(built) -> None:
    assert _total(*built, "search_symbols", {"query": "item"}) == 450


def test_repo_map_reports_every_file(built) -> None:
    assert _total(*built, "repo_map", {}) == 62
