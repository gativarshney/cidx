# Contributing to cidx

Thanks for your interest. cidx is a solo-maintained project with a strict
scope, so please read this page before opening a pull request. The full
engineering contract lives in [AGENTS.md](AGENTS.md); this page is the
practical summary.

## Ground rules

- **Scope is law.** v1 indexes exactly two languages (Python, TypeScript/JavaScript)
  and exposes exactly five read-only MCP tools. The
  [do-not-build list](AGENTS.md#do-not-build-list) (embeddings, more languages,
  write tools, HTTP transport, editor plugins, and more) is decided, with
  reasons in [DECISIONS.md](DECISIONS.md). PRs that expand scope will be
  declined with a pointer to that list.
- **Dependencies are capped.** Runtime: `tree-sitter`, grammar wheels,
  `watchdog`, `mcp`. Dev: `pytest`, `hypothesis`, `ruff`. Anything else needs a
  DECISIONS.md entry approved by the maintainer *before* the PR.
- **Every behavior change ships with tests in the same PR.** No exceptions.
- **The convergence invariant is sacred:** the incremental index must always
  equal a cold rebuild. A red convergence suite blocks every merge.

## Workflow

1. Open or comment on an issue first for anything non-trivial, so the approach
   is agreed before you write code.
2. Branch from `main`: `feat/…`, `fix/…`, `docs/…`, `bench/…`, or
   `chore/…`. Never commit to `main` directly.
3. Use [conventional commits](https://www.conventionalcommits.org/):
   `feat:`, `fix:`, `test:`, `docs:`, `bench:`, `chore:`.
4. Keep PRs small and single-concern; every diff gets a full human review.
5. User-visible changes update `CHANGELOG.md` in the same PR.

## Development setup

Requires Python 3.11+ (3.12 recommended).

```bash
git clone https://github.com/gativarshney/cidx
cd cidx
python -m venv .venv
# Windows: .venv\Scripts\activate    POSIX: source .venv/bin/activate
pip install -e .[dev]
```

## Before you push

Run the same checks CI runs — all three must pass on your machine:

```bash
ruff check .
ruff format --check .
pytest -q
```

CI repeats these on {Ubuntu, macOS, Windows} x {Python 3.11, 3.12, 3.13}.
Windows is first-class: never use POSIX-only paths or APIs without a fallback,
and use `pathlib` for all filesystem work.

## Tests

Three layers, each in its own directory:

- `tests/unit/` and `tests/fixtures/`: golden-file tests. A fixture is a
  source file plus a `.json` file holding the exact expected extraction
  (`tests/fixtures/python/classes.py` and `classes.json`). To cover a new edge
  case, add both files; the tests discover fixtures by name. When a golden
  test fails, read the diff first and regenerate the `.json` only if the new
  output is intended.
- `tests/convergence/`: the property-based suite. Hypothesis generates random
  sequences of writes, deletes, and renames and asserts the incremental index
  equals a cold rebuild, row for row. When it fails it prints the smallest
  failing sequence; keep it, it is the bug report.
- `tests/integration/`: a real `cidx serve` process driven over MCP, and the
  file watcher.

Run one layer while you work:

```bash
pytest tests/convergence -q
pytest tests/unit/test_python_extractor.py -q
pytest tests/integration -q
```

## Project structure

```
src/cidx/
  cli.py        thin dispatcher over the library
  core/         schema, store, indexer, incremental, resolve, query, watcher
  extractors/   base.py, python.py, typescript.py, queries/*.scm
  ranking/      features.py, scorer.py, budget.py
  mcp/          server.py (the five tools)
tests/          unit/, convergence/, integration/, fixtures/
benchmark/      optional evaluation harness
scripts/        smoke test, fingerprint, measurement, Claude Code A/B
docs/           MCP guide, verification record
website/        the project site (Astro; see website/README.md)
```

[ARCHITECTURE.md](ARCHITECTURE.md) describes each component. The site has
the same guide with more detail, including how a language is wired in:
<https://cidx.vercel.app/docs/contributing/>.

## Code style

- Complete type hints; `ruff` clean (lint and format).
- No clever metaprogramming, no premature abstraction, no speculative
  generality. Prefer boring stdlib solutions.
- Public functions get docstrings that state the contract, not narration.
- Error messages tell the user what to do next.

## Conduct

Participation in this project is covered by the
[Code of Conduct](CODE_OF_CONDUCT.md).

## Licensing

By contributing you agree that your contributions are licensed under the
[Apache License 2.0](LICENSE). There is no CLA.
