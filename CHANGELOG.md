# Changelog

All notable changes to cidx are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `scripts/measure.py` measures indexing, `cidx check`, query latency, and
  save-to-queryable time on one repository and writes the numbers as JSON.
- `CODE_OF_CONDUCT.md`, a pull request template, and a workflow that builds
  the website and fails when its CLI reference differs from `cidx --help`.

### Fixed

- `docs/mcp.md` said `outline_file` needs a repository-relative path; since
  0.1.0a3 it accepts absolute and backslashed paths too. Its example rows
  now show line spans.

### Changed

- Website: updated for 0.1.0a3 (line spans, true match counts, the
  one-command Claude Code setup, numbers from `docs/verification.md` only)
  and extended with full documentation pages.

## [0.1.0a3] - 2026-12-23

Makes the answers themselves better for agents: definitions are cited as
line spans, names and paths are accepted as agents write them, truncation
counts are true, and the server says when to use it. Verified against the
real Claude Code client. No new MCP tools and no new indexed languages.

### Added

- `scripts/claude_code_ab.py` asks every benchmark task twice through the
  real Claude Code CLI, with and without cidx connected, logs each episode
  as raw JSONL, and recomputes its table from that log. It runs on whatever
  account `claude` is logged in to; no result has been published.

### Fixed

- Names and paths written the way agents write them were reported as
  misses: `Model.save()`, a name with stray spaces or backticks, an
  import-style path (`django.db.models.Model`), an absolute file path, a
  path without its extension, and `path:line` copied from an earlier answer.
  They now resolve; a dotted name that matches only by its trailing part
  says so, and is narrowed to files under the module prefix. Of 24 such
  calls tried against Django over stdio, 14 failed before and none after.
- An empty `search_symbols` query returned a page of arbitrary symbols, and
  an oversized input was echoed back whole (1,282 tokens for one miss).
  Empty queries are now a miss, and echoed input is cut to 80 characters.
- `total_matches` in a truncated answer reported the size of the internally
  fetched page, not the number of matches: on Django, 200 for the 959 usages
  of `Model.save`, 50 for 54 definitions of `get`, 469 for 4,338 fuzzy
  matches, and 50 for 3,043 files in `repo_map`. Every tool now counts its
  matches separately; the count adds about 20-40 ms to `search_symbols` on
  Django.

### Changed

- Symbol answers cite the definition's full span (`path:847-915`) instead of
  its first line, in the CLI, all MCP tools, and `outline_file`, so an agent
  can read just the definition. On Django that is a median 72 tokens against
  4,168 for the whole file (ADR-019).
- The MCP server sends usage instructions at initialize: when to prefer cidx
  over grep, when not to, and how to read spans and confidence tags.

## [0.1.0a2] - 2026-10-10

Tagged but never published: the release run waited for its approval and
expired. Everything below ships in 0.1.0a3.

Fixes found by auditing cidx on Django (3,043 files) and by CI: two
superlinear paths, a write-lock race, a silent watcher failure, a blind
spot in the convergence check, and answers that could cite files changed
since indexing. The documentation now states performance at that scale
and where cidx helps and where grep or a language server is the better
tool. No new MCP tools and no new indexed languages.

### Added

- Project website in `website/` (Astro, Starlight, three.js): a landing page
  with a 3D graph of a real index, a terminal demo replayed from captured
  cidx output, and the start of the documentation. The Node toolchain is
  confined to that directory (ADR-017).
- `docs/mcp.md`: connecting an agent, what each of the five tools returns,
  a smoke test, and troubleshooting, written for someone who has never used
  cidx or MCP.
- `docs/verification.md`: the Django-scale measurements behind every
  published number, with the commands to reproduce them.
- `scripts/mcp_smoke.py` starts `cidx serve` the way a client does, checks
  that exactly the five tools are registered, and calls one.
- `scripts/index_fingerprint.py` prints a platform-independent digest of an
  index, and a manual workflow indexes a pinned revision on Linux and
  Windows and fails unless both digests match.

### Fixed

- Answers could cite files that had changed or been deleted since they were
  indexed, with nothing to say so: `index_age_ms` measures time since the
  last write, not drift on disk. Every CLI and MCP answer now re-checks the
  files it cites and names any that changed (ADR-018); measured at 0.8 ms
  for a typical answer on Django.
- Cold discovery and the incremental engine disagreed on junk directories
  (`.venv`, `node_modules`, `build`, …) that a repository had not
  gitignored: the cold walk indexed them via `git ls-files` while the
  incremental path refused them, breaking the convergence invariant and
  making `cidx check` report drift. The junk-directory skip-list now applies
  identically in both discovery modes (ADR-014).
- `cidx serve` on a repository with no index built it through the watcher's
  first reconciliation sweep, which recomputed whole-index reference
  resolution and spawned `git check-ignore` once per file, making a cold
  start O(n²): Django (3,043 files) had not finished after 400 s. The sweep
  now resolves once at the end and trusts discovery's filtering; the same
  cold start completes in about two minutes and converges (ADR-015).
- Foreign-key columns (`symbols.file_id`, `symbols.parent_id`,
  `refs.file_id`) had no index, so replacing one file's rows in a populated
  index scanned the whole `symbols` and `refs` tables: on Django a re-index
  ran past 11 minutes and every single-file save paid a 360 ms scan. The
  three indexes are now part of the schema; the re-index takes 46 s and the
  per-file delete 2 ms (ADR-016).
- Write transactions used a deferred `BEGIN` and read before writing, so a
  second connection committing in between made the first write fail at
  once with "database is locked" (SQLITE_BUSY_SNAPSHOT, which bypasses the
  busy timeout). Seen on CI as the watcher's consumer thread dying during
  its first sweep. Every mutation now begins `IMMEDIATE`, so concurrent
  writers wait their turn.
- An unhandled exception in the watcher's consumer thread killed it
  silently, leaving `cidx serve` answering from a stale index. A failing
  refresh or sweep is now logged and the thread continues; the next sweep
  retries.
- `cidx query` fell back to raw FTS matching while the MCP `search_symbols`
  tool used the ranker, so the two consumers could order fuzzy results
  differently. The CLI fallback now calls the same ranked search.
- `cidx check` and the convergence suite compared row *sets*, so an index
  missing one of several identical rows still passed (minified one-line
  JavaScript yields distinct functions with identical rows; Django's
  vendored select2 has eleven). Snapshots are now multisets: counts must
  match too.
- TypeScript and ESM JavaScript imports whose specifier carries an emitted
  extension (`./core.js`, as NodeNext resolution requires) never resolved
  through the import: candidates were built from the specifier verbatim
  (`core.js.ts`). On zod, 0 of 53,535 references carried the `import`
  confidence. Such specifiers now map to the TypeScript source and, for
  plain JavaScript, to the literal file.

### Changed

- `find_references` now says so when not one returned usage resolved to a
  definition. On Django, `Model.save` returned 959 usages, all unresolved
  name matches, with only the per-row `[name-only]` tags to show it.
- Schema version is now 2. An index built by an earlier cidx is rebuilt
  automatically on first open; the next `cidx index` or `cidx serve` then
  repopulates it (a one-time cost equal to a fresh build).

## [0.1.0a1] - 2026-07-30

First alpha on PyPI: a name claim and an install path. The engine is
feature-complete for v1, and the repository ships an optional evaluation
harness anyone can run with their own API credentials (see DECISIONS.md,
ADR-012 and ADR-013).

### Fixed

- `cidx index` now reconciles: rows for files that were deleted, renamed,
  newly gitignored, or grew past the size cap are removed on reindex instead
  of lingering (previously `cidx query` served them while `cidx check`
  correctly reported drift).
- The incremental engine refuses paths that discovery would exclude
  (gitignored files, junk directories), so a watcher event can never index
  what a cold rebuild would not.
- Pinned `tree-sitter < 0.26` (heap corruption under repeated queries) and
  `mcp < 2` (2.0.0 breaks FastMCP stdio servers at initialize).

### Added

- Optional evaluation harness: pinned dataset manifest with
  `scripts/clone_datasets.py`, 32 machine-checkable tasks in JSON
  (dev/holdout split), a scripted agent loop with a recorded-response stub
  model, contestant adapters (grep baseline, cidx), and a scorer that
  recomputes every metric from raw JSONL logs alone. Runnable by anyone with
  their own API credentials; governed by `benchmark/methodology.md`.
- MCP server (`cidx serve`): five read-only tools over stdio —
  `search_symbols`, `find_definition`, `find_references`, `outline_file`,
  `repo_map` — with budgeted responses, freshness stamps, and fail-open
  behavior; the file watcher keeps the index fresh while serving.
- Ranking and token budgeting: engineered features (match tier, kind,
  popularity, locality, recency) under a weighted linear scorer with untuned
  default weights; responses fit a ~700-token budget with truncation markers,
  freshness stamps, and fail-open grep recommendations.
- Query engine: reference resolution (same-file, import-following, unique
  global name) with confidence tags; `cidx query` gains `--references`,
  `--outline`, and `--repo-map` modes; `cidx check` verifies the index
  against a cold rebuild and reports drift exactly.
- File watcher: debounced, coalescing, git-aware incremental updates with a
  reconciliation sweep safety net.
- Storage layer: SQLite index (WAL, FTS5) with one-transaction-per-file
  updates, stored outside the repository under the per-user cache directory.
- `cidx index`, `cidx query`, and `cidx stats` commands, each with `--json`.
  Indexing honors `.gitignore` (via git) and skips oversized files.
- TypeScript/JavaScript/TSX symbol and reference extractor: functions
  (including arrow functions bound to consts), classes, methods, class
  fields, consts, imports, re-exports, and anonymous default exports;
  references from calls, `new`, decorators, heritage clauses, and uppercase
  JSX component usages.
- Python symbol and reference extractor: functions, classes, methods, consts,
  and imports with qualified names, one-line signatures, and 1-based line
  spans; raw references from call sites, decorators, and base classes.
  Extraction patterns live in a `.scm` query file shipped with the package.
- Tree-sitter parsing foundation: language detection for Python, JavaScript,
  TypeScript, and TSX files, plus error-tolerant parsing from bytes. First
  runtime dependencies: `tree-sitter` and the three grammar wheels.
- Installable package skeleton (src layout) with the `cidx` console entry point;
  `cidx --help` and `cidx --version` work after `pip install -e .`.
- CI matrix running ruff and pytest on {Ubuntu, macOS, Windows} x {Python 3.11, 3.12, 3.13}.
- Project documentation: README, ARCHITECTURE, DECISIONS, MILESTONES, AGENTS.
- Apache-2.0 license.
