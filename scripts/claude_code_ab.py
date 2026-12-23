"""A/B: the same questions to Claude Code, with and without cidx.

Runs every task in ``benchmark/tasks`` twice through the real Claude Code
CLI in headless mode (``claude -p``): once with only its built-in search
tools (Grep, Glob, Read), once with the same tools plus the cidx MCP server.
Same model, same prompt, same repository bytes; the only difference is
whether cidx is connected. Each episode is one line of raw JSONL, and the
table is recomputed from that file alone (benchmark/methodology.md).

It uses whatever account ``claude`` is logged in to, so a Claude
subscription covers it; no API key is read. A full dev-split run is
21 tasks x 2 arms = 42 short episodes per repetition.

Usage::

    python scripts/clone_datasets.py            # once: the pinned repositories
    python scripts/claude_code_ab.py            # dev split, one repetition
    python scripts/claude_code_ab.py --limit 4  # a quick look first
    python scripts/claude_code_ab.py --score benchmark/results/<label>/raw.jsonl

Run it from a normal terminal: a ``claude`` started from inside the Claude
desktop app cannot use the app's sign-in.
"""

from __future__ import annotations

import argparse
import json
import shlex
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from importlib.metadata import version
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmark.runners import tasks as tasks_mod  # noqa: E402

BUILTIN_TOOLS = ("Grep", "Glob", "Read")
CIDX_TOOLS = (
    "search_symbols",
    "find_definition",
    "find_references",
    "outline_file",
    "repo_map",
)
ARMS = ("builtin", "cidx")
PROMPT_SUFFIX = "\n\nAnswer in one or two lines."
TOKEN_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


def build_command(
    claude: list[str],
    question: str,
    model: str,
    mcp_config: Path | None,
    *,
    isolate: bool = True,
    budget_usd: float | None = None,
) -> list[str]:
    """The exact ``claude -p`` invocation for one episode.

    Both arms get the same three built-in tools and no other MCP servers
    (``--strict-mcp-config``); the cidx arm adds one MCP config file.
    """
    allowed = list(BUILTIN_TOOLS)
    if mcp_config is not None:
        allowed += [f"mcp__cidx__{tool}" for tool in CIDX_TOOLS]
    command = [
        *claude,
        "-p",
        question + PROMPT_SUFFIX,
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--tools",
        ",".join(BUILTIN_TOOLS),
        "--allowedTools",
        ",".join(allowed),
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    if mcp_config is not None:
        command += ["--mcp-config", str(mcp_config)]
    if isolate:
        # no user or project settings: no CLAUDE.md, hooks, or plugins
        command += ["--setting-sources", ""]
    if budget_usd is not None:
        command += ["--max-budget-usd", f"{budget_usd:.2f}"]
    return command


def parse_stream(lines: Iterable[str]) -> dict:
    """Reduce Claude Code's stream-json output to the fields we log.

    Tolerant by design: unknown line types are skipped, and a run that ends
    without a ``result`` line comes back with ``is_error`` set.
    """
    tools: list[str] = []
    mcp_status: dict[str, str] = {}
    result: dict | None = None
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            for server in event.get("mcp_servers") or []:
                mcp_status[str(server.get("name"))] = str(server.get("status"))
        elif kind == "assistant":
            content = (event.get("message") or {}).get("content") or []
            tools += [
                str(block.get("name"))
                for block in content
                if isinstance(block, dict) and block.get("type") == "tool_use"
            ]
        elif kind == "result":
            result = event
    if result is None:
        return {
            "is_error": True,
            "answer": "",
            "failure": "no result line",
            "tools": tools,
            "mcp_status": mcp_status,
        }
    usage = result.get("usage") or {}
    parsed = {field: int(usage.get(field) or 0) for field in TOKEN_FIELDS}
    parsed.update(
        is_error=bool(result.get("is_error")),
        answer=str(result.get("result") or ""),
        failure=None,
        num_turns=int(result.get("num_turns") or 0),
        total_cost_usd=float(result.get("total_cost_usd") or 0.0),
        duration_ms=int(result.get("duration_ms") or 0),
        total_tokens=sum(int(usage.get(field) or 0) for field in TOKEN_FIELDS),
        tools=tools,
        mcp_status=mcp_status,
    )
    return parsed


def run_episode(command: list[str], cwd: Path, timeout: float) -> dict:
    """Run one headless episode and parse it; a timeout is a failed episode."""
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {
            "is_error": True,
            "answer": "",
            "failure": f"timeout after {timeout:.0f}s",
            "tools": [],
            "mcp_status": {},
            "wall_seconds": round(time.monotonic() - started, 2),
        }
    parsed = parse_stream(completed.stdout.splitlines())
    parsed["wall_seconds"] = round(time.monotonic() - started, 2)
    if parsed["is_error"] and not parsed.get("failure"):
        parsed["failure"] = (parsed["answer"] or completed.stderr.strip())[:300]
    return parsed


def write_mcp_config(directory: Path, repo: Path) -> Path:
    """An MCP config that starts this checkout's cidx for *repo*."""
    path = directory / f"cidx-{repo.name}.mcp.json"
    config = {
        "mcpServers": {
            "cidx": {
                "command": sys.executable,
                "args": ["-m", "cidx", "serve", "--repo", str(repo)],
            }
        }
    }
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def score(log_path: Path) -> str:
    """The results table, recomputed from the raw JSONL and nothing else."""
    episodes = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not episodes:
        return "no episodes in the log"
    header = (
        "| Arm | Episodes | Solved | Median total tokens | Median output tokens"
        " | Median tool calls | Median wall (s) | Used cidx |\n"
        "|---|---|---|---|---|---|---|---|"
    )
    rows = [header]
    for arm in ARMS:
        runs = [e for e in episodes if e["arm"] == arm]
        if not runs:
            continue
        solved = sum(1 for e in runs if e["success"])
        used = sum(1 for e in runs if e.get("cidx_calls", 0) > 0)

        def median(field: str, runs: list[dict] = runs) -> float:
            return statistics.median(e.get(field) or 0 for e in runs)

        rows.append(
            f"| {arm} | {len(runs)} | {solved} ({100 * solved / len(runs):.0f}%)"
            f" | {median('total_tokens'):,.0f} | {median('output_tokens'):,.0f}"
            f" | {statistics.median(len(e.get('tools') or []) for e in runs):.0f}"
            f" | {median('wall_seconds'):.1f}"
            f" | {f'{used}/{len(runs)}' if arm == 'cidx' else '-'} |"
        )
    first = episodes[0]
    tasks_run = len({e["task_id"] for e in episodes})
    rows.append(
        f"\nModel `{first.get('model')}`, Claude Code {first.get('claude_version')},"
        f" cidx {first.get('cidx_version')}; {tasks_run} tasks,"
        f" split `{first.get('split_filter')}`. Total tokens include cached"
        " input. Small repositories; a result here does not describe large ones."
    )
    return "\n".join(rows)


def _split_command(command: str) -> list[str]:
    """Split a command line, keeping Windows backslashes and dropping the
    quotes around a path that contains spaces."""
    parts = shlex.split(command, posix=False)
    return [part[1:-1] if part[:1] == part[-1:] == '"' else part for part in parts]


def _claude_version(claude: list[str]) -> str:
    try:
        completed = subprocess.run(
            [*claude, "--version"], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return completed.stdout.strip().split(" ")[0] or "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--claude", default="claude", help='CLI command ("claude")')
    parser.add_argument("--model", default="sonnet", help="model alias or id")
    parser.add_argument("--split", default="dev", choices=["dev", "holdout", "all"])
    parser.add_argument("--reps", type=int, default=1, help="repetitions per task")
    parser.add_argument("--limit", type=int, help="run only the first N tasks")
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds/episode")
    parser.add_argument(
        "--episode-budget-usd",
        type=float,
        default=0.5,
        help="API-equivalent cap per episode (default 0.50)",
    )
    parser.add_argument(
        "--no-isolate",
        action="store_true",
        help="load your own Claude Code settings (CLAUDE.md, hooks, plugins)",
    )
    parser.add_argument("--repos", type=Path, help="directory of pinned clones")
    parser.add_argument("--out", type=Path, help="raw JSONL path to append to")
    parser.add_argument("--score", type=Path, help="only score an existing log")
    args = parser.parse_args(argv)

    if args.score:
        print(score(args.score))
        return 0

    claude = _split_command(args.claude)
    repos_dir = args.repos or REPO_ROOT / "benchmark" / "datasets" / "repos"
    tasks = [
        task
        for task in tasks_mod.load_tasks()
        if args.split == "all" or task.split == args.split
    ]
    if args.limit:
        tasks = tasks[: args.limit]
    missing = sorted(
        {t.repository for t in tasks if not (repos_dir / t.repository).is_dir()}
    )
    if missing:
        print(
            f"error: missing repositories {missing} under {repos_dir};"
            " run `python scripts/clone_datasets.py` first",
            file=sys.stderr,
        )
        return 1

    isolate = not args.no_isolate
    preflight = run_episode(
        build_command(
            claude,
            "Reply with the single word: ready",
            args.model,
            None,
            isolate=isolate,
        ),
        REPO_ROOT,
        120.0,
    )
    if preflight["is_error"]:
        print(
            f"error: Claude Code could not answer a test prompt:"
            f" {preflight.get('failure')}\nRun `claude` once in a normal terminal"
            " and log in, then retry (add --no-isolate if your setup needs"
            " your own settings).",
            file=sys.stderr,
        )
        return 1

    label = time.strftime("%Y-%m") + "-claude-code-ab"
    out = args.out or REPO_ROOT / "benchmark" / "results" / label / "raw.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    claude_version = _claude_version(claude)
    total = len(tasks) * len(ARMS) * args.reps
    print(f"{total} episodes -> {out}")

    with tempfile.TemporaryDirectory(prefix="cidx-ab-") as tmp:
        configs: dict[str, Path] = {}
        for name in sorted({t.repository for t in tasks}):
            repo = (repos_dir / name).resolve()
            subprocess.run(
                [sys.executable, "-m", "cidx", "index", "--repo", str(repo)],
                check=True,
                capture_output=True,
            )
            configs[name] = write_mcp_config(Path(tmp), repo)
        done = 0
        with out.open("a", encoding="utf-8") as log:
            for repetition in range(args.reps):
                for index, task in enumerate(tasks):
                    repo = (repos_dir / task.repository).resolve()
                    # alternate which arm goes first so neither always pays
                    # for a cold prompt cache
                    order = ARMS if (index + repetition) % 2 == 0 else ARMS[::-1]
                    for arm in order:
                        config = configs[task.repository] if arm == "cidx" else None
                        command = build_command(
                            claude,
                            task.question,
                            args.model,
                            config,
                            isolate=isolate,
                            budget_usd=args.episode_budget_usd,
                        )
                        episode = run_episode(command, repo, args.timeout)
                        cidx_calls = sum(
                            1 for t in episode["tools"] if t.startswith("mcp__cidx__")
                        )
                        success = not episode["is_error"] and tasks_mod.check_answer(
                            task, episode["answer"]
                        )
                        record = {
                            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                            "task_id": task.id,
                            "repository": task.repository,
                            "split": task.split,
                            "split_filter": args.split,
                            "arm": arm,
                            "repetition": repetition,
                            "model": args.model,
                            "claude_version": claude_version,
                            "cidx_version": version("cidx"),
                            "isolated": isolate,
                            "success": success,
                            "cidx_calls": cidx_calls,
                            **episode,
                        }
                        log.write(json.dumps(record) + "\n")
                        log.flush()
                        done += 1
                        print(
                            f"[{done}/{total}] {task.id} {arm}:"
                            f" {'ok' if success else 'FAIL'}"
                            f" {episode.get('total_tokens', 0):,} tok"
                            f" {len(episode['tools'])} calls"
                        )
    print()
    print(score(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
