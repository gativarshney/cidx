"""Token budgeting and response shaping.

Every tool response fits a token budget (default ~700 tokens, estimated as
chars/4), and always tells the truth about what it left out: a truncation
marker with the total match count, an index freshness stamp, and — on any
miss — a fail-open message recommending grep, so the worst case with cidx
equals not having it.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from cidx.core.query import ReferenceRow
from cidx.core.store import Store, SymbolRow

DEFAULT_MAX_TOKENS = 700


def line_span(start_line: int, end_line: int) -> str:
    """``start-end``, or just ``start`` for a one-line definition."""
    return str(start_line) if end_line <= start_line else f"{start_line}-{end_line}"


def symbol_line(row: SymbolRow) -> str:
    """The one line every consumer prints for a symbol.

    ``qualified_name  kind  path:start-end  signature``. The span lets an
    agent read exactly the definition instead of the file around it
    (ADR-019).
    """
    span = line_span(row.start_line, row.end_line)
    line = f"{row.qualified_name}  {row.kind}  {row.path}:{span}"
    if row.signature:
        line += f"  {row.signature}"
    return line


def estimate_tokens(text: str) -> int:
    """chars/4: cheap, deliberately rough, and applied uniformly."""
    return max(1, len(text) // 4) if text else 0


@dataclass(frozen=True, slots=True)
class ShapedResponse:
    """A budgeted, honest response: lines plus the metadata contract."""

    lines: tuple[str, ...]
    truncated: bool
    total_matches: int
    index_age_ms: int
    notes: tuple[str, ...] = field(default=())

    def render(self) -> str:
        """The terse fixed-shape text an agent receives."""
        parts = list(self.lines)
        if self.truncated:
            parts.append(f"truncated: true, total_matches: {self.total_matches}")
        parts.append(f"index_age_ms: {self.index_age_ms}")
        parts.extend(self.notes)
        return "\n".join(parts)


def shape(
    lines: list[str],
    total_matches: int,
    store: Store,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    notes: tuple[str, ...] = (),
) -> ShapedResponse:
    """Trim *lines* to the token budget, never dropping the metadata."""
    kept: list[str] = []
    spent = 0
    for line in lines:
        cost = estimate_tokens(line)
        if kept and spent + cost > max_tokens:
            break
        kept.append(line)
        spent += cost
    truncated = len(kept) < total_matches
    return ShapedResponse(
        lines=tuple(kept),
        truncated=truncated,
        total_matches=total_matches,
        index_age_ms=index_age_ms(store),
        notes=notes,
    )


def index_age_ms(store: Store) -> int:
    """Milliseconds since the most recent file was indexed; 0 for empty."""
    row = store.connection.execute(
        "SELECT MAX(indexed_at) AS newest FROM files"
    ).fetchone()
    if row is None or row["newest"] is None:
        return 0
    return max(0, int((time.time() - row["newest"]) * 1000))


def stale_message(paths: list[str]) -> str:
    """Flag citations into files that changed after indexing (ADR-018)."""
    shown = ", ".join(paths[:3])
    if len(paths) > 3:
        shown += f", +{len(paths) - 3} more"
    noun = "file" if len(paths) == 1 else "files"
    return (
        f"cidx: {len(paths)} cited {noun} changed on disk since indexing"
        f" ({shown}); their lines may be out of date. Re-read them, or run"
        " `cidx index` (a running `cidx serve` catches up on its own)."
    )


def unresolved_references_message(
    name: str, rows: Sequence[ReferenceRow]
) -> str | None:
    """Say so when no returned usage resolved to a definition, or None.

    Row tags are honest one by one; this states the property of the whole
    list, which an agent would otherwise have to infer from every row.
    """
    if not rows or any(row.resolved_qualified_name for row in rows):
        return None
    bare = name.rsplit(".", maxsplit=1)[-1]
    return (
        f"cidx: none of these usages resolved to a definition of {name!r};"
        f" they match the name `{bare}` only. Calls through an object"
        f" (`x.{bare}()`) need type information cidx does not have, so verify"
        " each one before relying on it."
    )


def clip(text: str, limit: int = 80) -> str:
    """*text* cut for echoing back: an input must not blow the budget."""
    return text if len(text) <= limit else text[:limit] + "..."


def trailing_name_message(asked: str, matched: str) -> str:
    """Say that a dotted name matched only by its trailing part."""
    return (
        f"cidx: no symbol is named {clip(asked.strip())!r};"
        f" matched by its trailing name `{matched}`."
    )


def fail_open_message(reason: str) -> str:
    """The honest miss: say what happened and hand the agent its fallback."""
    return (
        f"cidx: {reason}."
        " Fall back to grep/ripgrep for this question;"
        " results may simply not be indexed yet."
    )
