# vizbin

Renders arbitrary bytes as images and tests structural hypotheses (records, tagged
chunks, checksums, compressed streams), to find structure in data with no parser.
Published on PyPI as `vizbin`.

## Rules

- **Zero runtime dependencies.** Pure Python standard library (BMP, GIF and LZW are
  hand-written). `ffmpeg` is optional and only for `--format mp4`. Justify any
  exception before adding one; dev tools (pytest, ruff, mypy) are fine.
- **Python 3.11+.** The oldest supported version is always tested in CI (3.11-3.14).
- **Branches and releases.** Work on feature branches with PRs; merge to `main` only
  for semver-touching changes. Releases are tag-triggered: bump `__version__` in
  `src/vizbin/__init__.py` (single source of truth), move CHANGELOG `[Unreleased]`
  under the new version, merge, then push a `vX.Y.Z` tag; PyPI upload waits for a
  manual approval. Never push `main` or a tag without the maintainer asking.
- **README is PyPI's long description:** every link and image must be an absolute
  GitHub URL.
- **Every feature** comes with tests and a CHANGELOG line.
- Docs that show command output use real, pasted vizbin output.

## Checks

```
.venv/bin/pytest -q
.venv/bin/ruff check src tests
.venv/bin/mypy src
```

Local mypy can lag CI's typeshed; trust the CI matrix over one local run. Don't
commit past a failing check.
