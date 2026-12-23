"""The cidx MCP server: five read-only tools over stdio.

Read-only is a security stance: a tool that cannot write or execute has no
prompt-injection blast radius (ADR-006). Tool descriptions are prompts —
wording changes agent behavior, so treat them as a measured surface and A/B
against the benchmark before rewording (AGENTS.md).

Every tool opens a fresh read connection per call (WAL keeps readers and the
watcher's writer independent), fits its response to a token budget, stamps
freshness, and fails open: on any miss the answer says so and recommends
grep, so the worst case with cidx equals not having it. Before answering, the
files a response cites are re-checked against disk, and any that changed
since indexing are named in the response (ADR-018).
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from cidx.core import freshness
from cidx.core import query as query_layer
from cidx.core.store import Store
from cidx.ranking import budget, scorer

#: Sent to the client at initialize and shown to the model once per session.
#: Like the tool descriptions, this is a prompt: it states when the index is
#: the better tool and when it is not, and it is paid for on every session.
INSTRUCTIONS = (
    "cidx is a prebuilt index of this repository's Python and"
    " TypeScript/JavaScript symbols. Use it before grep when you need: where"
    " a named function, class, method or constant is defined"
    " (find_definition; search_symbols if the name is approximate), what a"
    " file defines (outline_file, cheaper than reading it), who uses a"
    " function or class (find_references), or a first look at an unfamiliar"
    " repository (repo_map). Answers cite path:start-end; read only that"
    " range. Use grep instead for strings, comments, config, other"
    " languages, and whenever cidx reports a miss. References tagged"
    " [name-only] are unverified name matches, which is the usual case for"
    " methods called on objects."
)


def create_server(repo_root: str | Path, db_path: str | Path) -> FastMCP:
    """Build the stdio server for one repository's index."""
    root = Path(repo_root).resolve()
    database = Path(db_path)
    server = FastMCP("cidx", instructions=INSTRUCTIONS)

    def open_store() -> Store | None:
        if not database.exists():
            return None
        return Store.open(database)

    def respond(
        store: Store,
        lines: list[str],
        cited: list[str],
        total: int,
        max_tokens: int,
        notes: tuple[str, ...] = (),
    ) -> str:
        """Budget *lines*, then flag any shown citation that went stale."""
        shaped = budget.shape(lines, total, store, max_tokens, notes=notes)
        stale = freshness.changed_paths(store, root, cited[: len(shaped.lines)])
        if stale:
            shaped = dataclasses.replace(
                shaped, notes=(*shaped.notes, budget.stale_message(stale))
            )
        return shaped.render()

    @server.tool(
        description=(
            "Fuzzy-search symbols (functions, classes, methods, consts) by"
            " name across the whole repository. Returns ranked, terse"
            " `qualified_name kind path:start-end signature` rows. Start here when"
            " you only roughly know a name."
        )
    )
    def search_symbols(query: str, max_tokens: int = budget.DEFAULT_MAX_TOKENS) -> str:
        store = open_store()
        if store is None:
            return budget.fail_open_message(f"no index for {root}")
        with store:
            if not query.strip():
                return _empty(store, "the query is empty; give part of a name")
            rows, total = scorer.search_symbols(store, query, limit=100)
            if not rows:
                return _empty(store, f"no symbols match {budget.clip(query)!r}")
            return respond(
                store,
                [budget.symbol_line(row) for row in rows],
                [row.path for row in rows],
                total,
                max_tokens,
            )

    @server.tool(
        description=(
            "Find where a symbol is defined. Give the exact name or qualified"
            " name (`Repo.save`). Returns `path:start-end` with the signature;"
            " read just that line range to see the definition."
        )
    )
    def find_definition(name: str, max_tokens: int = budget.DEFAULT_MAX_TOKENS) -> str:
        store = open_store()
        if store is None:
            return budget.fail_open_message(f"no index for {root}")
        with store:
            match = query_layer.locate_definition(store, name)
            if not match.rows:
                shown = budget.clip(name)
                return _empty(store, f"no definition of {shown!r} in the index")
            notes = (
                ()
                if match.exact
                else (budget.trailing_name_message(name, match.matched),)
            )
            return respond(
                store,
                [budget.symbol_line(row) for row in match.rows],
                [row.path for row in match.rows],
                match.total,
                max_tokens,
                notes,
            )

    @server.tool(
        description=(
            "Find every usage of a symbol: calls, constructions, decorators,"
            " JSX usages. Each row is `path:line name [confidence]` with the"
            " resolved target when known; confidence `exact` and `import`"
            " beat `name-only`."
        )
    )
    def find_references(name: str, max_tokens: int = budget.DEFAULT_MAX_TOKENS) -> str:
        store = open_store()
        if store is None:
            return budget.fail_open_message(f"no index for {root}")
        with store:
            match = query_layer.locate_definition(store, name)
            target = match.matched
            rows = query_layer.find_references(store, target)
            if not rows:
                shown = budget.clip(name)
                return _empty(store, f"no references to {shown!r} in the index")
            lines = [
                f"{r.path}:{r.line}  {r.name}  [{r.confidence}]"
                + (
                    f"  -> {r.resolved_qualified_name} ({r.resolved_path})"
                    if r.resolved_qualified_name
                    else ""
                )
                for r in rows
            ]
            cited = [r.path for r in rows]
            trailing = (
                None
                if match.exact
                else budget.trailing_name_message(name, match.matched)
            )
            unresolved = budget.unresolved_references_message(target, rows)
            notes = tuple(note for note in (trailing, unresolved) if note)
            total = query_layer.count_references(store, target)
            return respond(store, lines, cited, total, max_tokens, notes)

    @server.tool(
        description=(
            "Outline one file: every symbol it defines, in source order, as"
            " `start-end qualified_name kind signature`. Use a repo-relative"
            " path with forward"
            " slashes (`src/app.py`). Cheaper than reading the file."
        )
    )
    def outline_file(path: str, max_tokens: int = budget.DEFAULT_MAX_TOKENS) -> str:
        store = open_store()
        if store is None:
            return budget.fail_open_message(f"no index for {root}")
        with store:
            relative = query_layer.resolve_file_path(
                store, query_layer.clean_file_path(path, root)
            )
            rows = query_layer.outline_file(store, relative)
            if not rows:
                shown = budget.clip(path)
                return _empty(
                    store, f"no symbols for {shown!r} (is the path repo-relative?)"
                )
            lines = [
                f"{budget.line_span(r.start_line, r.end_line)}"
                f"  {r.qualified_name}  {r.kind}"
                + (f"  {r.signature}" if r.signature else "")
                for r in rows
            ]
            cited = [relative] * len(rows)
            return respond(store, lines, cited, len(rows), max_tokens)

    @server.tool(
        description=(
            "A ranked map of the repository: most-referenced files first,"
            " each with its top-level symbols. Use this to orient in an"
            " unfamiliar codebase before searching."
        )
    )
    def repo_map(max_tokens: int = budget.DEFAULT_MAX_TOKENS) -> str:
        store = open_store()
        if store is None:
            return budget.fail_open_message(f"no index for {root}")
        with store:
            entries = query_layer.repo_map(store)
            if not entries:
                return _empty(store, "the index is empty")
            lines = [
                f"{e.path}  ({e.language}, {e.symbol_count} symbols,"
                f" {e.incoming_refs} inbound)  " + (", ".join(e.top_symbols) or "-")
                for e in entries
            ]
            cited = [e.path for e in entries]
            total = store.stats()["files"]
            return respond(store, lines, cited, total, max_tokens)

    return server


def _empty(store: Store, reason: str) -> str:
    return budget.shape(
        [], 0, store, notes=(budget.fail_open_message(reason),)
    ).render()
