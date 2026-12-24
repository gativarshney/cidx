"""Measure cidx on one repository and write the numbers as JSON.

Runs the same paths a user runs: the CLI for indexing and ``cidx check``,
the query library for latency, and a real ``cidx serve`` subprocess driven
over MCP for save-to-queryable. The index is built in a temporary cache
directory, so every run starts from an empty cache and the user's own
indexes are untouched. One file in the repository is edited for the watcher
measurement and restored before the script exits.

Usage::

    python scripts/measure.py --repo path/to/django \\
        --definition Model.save --references get_object_or_404 \\
        --search get --outline django/shortcuts.py \\
        --save-file django/shortcuts.py --out measurements.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from cidx.core import query
from cidx.core.store import Store
from cidx.ranking import scorer

SAMPLES = 60
SAVES = 5
MARKER = "cidx_measure_symbol"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="repository to measure")
    parser.add_argument("--definition", required=True, help="name for find_definition")
    parser.add_argument("--references", required=True, help="name for find_references")
    parser.add_argument("--search", required=True, help="text for search_symbols")
    parser.add_argument("--outline", required=True, help="repo-relative file path")
    parser.add_argument("--save-file", required=True, help="Python file to edit")
    parser.add_argument("--out", required=True, help="where to write the JSON")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    with tempfile.TemporaryDirectory(prefix="cidx-measure-") as cache:
        env = {**os.environ, "LOCALAPPDATA": cache, "XDG_CACHE_HOME": cache}
        result = {
            "environment": _environment(repo),
            "arguments": {
                "definition": args.definition,
                "references": args.references,
                "search": args.search,
                "outline": args.outline,
                "save_file": args.save_file,
            },
        }
        cold = _cli(["index", "--repo", str(repo), "--json"], env)
        result["cold_index"] = cold
        result["reindex"] = _cli(["index", "--repo", str(repo), "--json"], env)
        result["check"] = _cli(["check", "--repo", str(repo), "--json"], env)
        result["queries"] = _queries(Path(cold["output"]["db"]), args)
        result["save_to_queryable"] = asyncio.run(
            _saves(repo, repo / args.save_file, env)
        )
        result["check_after_saves"] = _cli(
            ["check", "--repo", str(repo), "--json"], env
        )
    Path(args.out).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


def _environment(repo: Path) -> dict:
    def git(*argv: str) -> str:
        completed = subprocess.run(
            ["git", *argv], cwd=repo, capture_output=True, text=True, check=False
        )
        return completed.stdout.strip()

    return {
        "cidx": version("cidx"),
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()} ({platform.version()})",
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "measured": time.strftime("%Y-%m-%d"),
        "repository": git("remote", "get-url", "origin"),
        "commit": git("rev-parse", "HEAD"),
    }


def _cli(argv: list[str], env: dict[str, str]) -> dict:
    """Run one cidx command; wall seconds plus its parsed ``--json`` output."""
    started = time.perf_counter()
    completed = subprocess.run(
        [sys.executable, "-m", "cidx", *argv],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    seconds = time.perf_counter() - started
    return {
        "command": "cidx " + " ".join(argv[:1] + ["--repo", "<repo>", "--json"]),
        "wall_seconds": round(seconds, 2),
        "exit": completed.returncode,
        "output": json.loads(completed.stdout),
    }


def _queries(db_path: Path, args: argparse.Namespace) -> dict:
    calls: dict[str, Callable[[Store], object]] = {
        "find_definition": lambda store: query.find_definition(store, args.definition),
        "find_references": lambda store: query.find_references(store, args.references),
        "search_symbols": lambda store: scorer.search_symbols(
            store, args.search, limit=100
        ),
        "outline_file": lambda store: query.outline_file(store, args.outline),
        "repo_map": lambda store: query.repo_map(store),
    }
    measured = {}
    with Store.open(db_path) as store:
        for name, call in calls.items():
            call(store)  # one warm-up call, not counted
            samples = []
            for _ in range(SAMPLES):
                started = time.perf_counter()
                call(store)
                samples.append((time.perf_counter() - started) * 1000)
            samples.sort()
            measured[name] = {
                "samples": SAMPLES,
                "p50_ms": round(samples[len(samples) // 2], 1),
                "p95_ms": round(samples[math.ceil(0.95 * len(samples)) - 1], 1),
                "max_ms": round(samples[-1], 1),
            }
    return measured


async def _saves(repo: Path, target: Path, env: dict[str, str]) -> dict:
    """Isolated saves through a real ``cidx serve``: save, poll until queryable."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "cidx", "serve", "--repo", str(repo)],
        env=env,
    )
    original = target.read_bytes()
    edit = f"\n\ndef {MARKER}(): pass\n".encode()
    samples: list[float] = []

    async def present(session: ClientSession) -> bool:
        answer = await session.call_tool("find_definition", {"name": MARKER})
        return target.name in answer.content[0].text

    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                await asyncio.sleep(20)  # let the first reconciliation sweep finish
                for _ in range(SAVES):
                    target.write_bytes(original + edit)
                    saved = time.perf_counter()
                    while not await present(session):
                        if time.perf_counter() - saved > 120:
                            raise TimeoutError("the watcher never indexed the save")
                        await asyncio.sleep(0.02)
                    samples.append(time.perf_counter() - saved)
                    target.write_bytes(original)
                    while await present(session):
                        await asyncio.sleep(0.05)
                    await asyncio.sleep(8)  # isolate each save from the last one
    finally:
        target.write_bytes(original)
    samples.sort()
    return {
        "saves": SAVES,
        "samples_seconds": [round(sample, 2) for sample in samples],
        "median_seconds": round(samples[len(samples) // 2], 2),
    }


if __name__ == "__main__":
    sys.exit(main())
