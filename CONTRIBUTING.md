# Contributing to IBI

Thanks for taking the time to help. IBI is a small, solo-maintained project, and useful contributions come in many sizes: a clear bug report, a benchmark from a 16 GB or 5th-generation CPU machine, a documentation fix, a focused pull request with a test.

This file explains what is expected so that reviews stay quick and the project stays honest. By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before you start

- **Bugs and ideas:** open an issue using the templates. For security problems, follow [SECURITY.md](SECURITY.md) — do not open a public issue.
- **Questions, setups, benchmarks:** [Discussions](https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/discussions) are the right place.
- **Something in the docs or UI that claims a feature works when it does not:** treat that as a bug. Accuracy matters more than looking complete here.
- **Large changes:** open an issue or discussion first and describe what you want to change. A pull request that adds a dependency, a second model, a new framework or a large refactor is unlikely to be merged without prior agreement.

## Ground rules

1. **Never claim an untested feature works.** In issues, PRs, docs and commit messages, say what you actually ran and what you could not run. If part of a change is untested on Windows or Linux, write that down.
2. **The core stays dependency-free.** `pip install -e .` installs nothing outside the Python standard library (`dependencies = []` in `pyproject.toml`). Optional features go behind extras (`speech`, `browser`, `docs`) and must be imported lazily so that IBI still starts and runs when the extra is not installed.
3. **New dependencies need a reason.** Open an issue before adding one. It must be needed for a tested feature, have an OSI-approved licence, be actively maintained, and fit in a 16 GB CPU-only machine. Then add it to the right extra with a lower bound and check that `pip-audit` stays clean.
4. **Side effects need permissions.** Any new capability that touches files, the shell, the desktop, the browser, the network or the user's data must go through the tool registry with an appropriate `category`, `risk` and (where possible) a hard-deny validator. See [docs/permissions.md](docs/permissions.md).
5. **No secrets, no personal data.** Never commit API keys, tokens, `.env` files, local databases, logs, model files, or screenshots showing personal information or real session tokens.
6. **Attribution stays accurate.** IBI is an independent rewrite of the MIT-licensed S.A.R.A project. Do not remove or rewrite the upstream copyright or the records in `NOTICE` and `UPSTREAM.md`, and do not copy code from projects whose licence is incompatible with MIT.
7. **Keep it small.** Do not add an animation, a framework or an abstraction unless the task needs it. Three straightforward lines are better than a clever helper.

## Development setup

You need Python 3.10 or newer and git. Ollama is only needed for live chat tests; the automated test suite does not require it.

```bash
git clone https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI.git
cd IBI
python -m venv .venv
# Windows (PowerShell):  .venv\Scripts\Activate.ps1
# Windows (cmd):         .venv\Scripts\activate.bat
# Linux / macOS:         source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

Install the optional extras only if you are working on those features:

```bash
pip install -e ".[speech,browser,docs]"
python -m playwright install chromium
```

If you change `pyproject.toml` or add package data under `ibi/web/static/`, re-run `pip install -e ".[dev]"` so the editable install picks it up.

## Running the checks

These are the exact commands CI runs in [`.github/workflows/ci.yml`](.github/workflows/ci.yml). Run them before opening a pull request.

```bash
# Automated tests (unit + integration; 271 tests, 269 pass and 2 skip on Windows)
python -m pytest -rs

# A single file or test
python -m pytest tests/test_agent.py -q
python -m pytest -q -k "permission or terminal"

# Linting
ruff check ibi tests

# Security scan of the package (medium and high severity)
bandit -q -r ibi -c pyproject.toml -ll

# Known vulnerabilities in installed dependencies
pip-audit --skip-editable

# Frontend and extension JavaScript syntax
node --check ibi/web/static/app.js
for file in extension/*.js; do node --check "$file"; done
```

Notes on the tests:

- The default run needs **no Ollama, no model, no browser engine, no audio device and no network**: the suite uses fake Ollama and OpenAI-compatible HTTP servers, fake audio streams and a real Tk window where Tk is available.
- Tests marked `integration` in `tests/test_integration.py` exercise live services only when they are present and skip themselves otherwise. They are not a substitute for trying the feature yourself.
- Two tests are skipped on Windows by design (one uses a POSIX-only shell construct, one uses an external audio player path that Windows does not take). On Linux both should run.
- Tests should be deterministic and fast. Do not add a test that sleeps for a long time, binds a fixed port, or depends on the network.

## Trying it for real

Unit tests prove logic, not that a feature works. Before you open a pull request:

- **Tools and agent:** run `ibi chat` or `ibi serve` and ask for the thing your change affects. For browser tools, point them at a local page; for terminal and file tools, use a scratch folder.
- **Web UI or extension:** open the UI in a browser (and the extension in Chrome if you changed it), click through the flow you changed, and check both light and dark themes for UI changes.
- **CLI:** run the affected command in a fresh shell, including the error path (bad arguments, missing file, disabled feature).
- **Docs:** check every command and setting name you write against the source or against real output.

If you could not test something — no Linux desktop, no Chrome, no microphone, no Ollama — say so in the PR under "How was it tested?". That is much more useful than silence.

## Code conventions

- Python 3.10+ with `from __future__ import annotations`; use standard type hints and keep modules free of side effects at import time.
- Imports of optional dependencies (`faster_whisper`, `playwright`, `pypdf`, `sounddevice`, `tkinter`) go **inside functions or guarded try/except blocks**, never at module top level of the core.
- Follow the Ruff configuration in `pyproject.toml` (line length 110, rules `E F W I B UP S C4 SIM RUF`). Fix the code rather than adding `noqa`; if a `noqa` is genuinely needed, add the reason in a short comment.
- Prefer clear names over comments. Add a comment only for a non-obvious reason: a platform quirk, a security constraint, a workaround for a specific bug.
- Error messages should tell the user what happened, which setting or path is involved and what to do next. Raise the specific exception types the codebase already uses (`ConfigError`, `PermissionError`-style tool errors, etc.) instead of returning silent `None`.
- Log through the project's logging setup; never `print()` from library code, and never log secrets or raw tokens.
- Database and config changes must stay backwards-readable or be called out in `CHANGELOG.md`. There is no migration system yet (pre-1.0).
- Keep the privacy defaults: loopback web server, `privacy.local_only = true`, secrets in `.env` (not `config.json`), redacted logs.

### Adding a built-in tool

1. Add a `ToolSpec` in the appropriate module under `ibi/tools/` (or a new module wired into `register_builtin_tools` in `ibi/tools/__init__.py`) with a concise `name`, a `description` written for the model, a JSON Schema `parameters` object, a `category` from the existing set, a `risk` (`safe` or `confirm`), and `keywords` so keyword selection can find it.
2. Validate arguments in the handler as well as in the schema when a bad value could be dangerous. If a hard limit applies (path confinement, URL scheme, size), reject it in a `validator` that fails closed — policies and approvals must never override it.
3. Add unit tests in `tests/test_tools.py` (or a dedicated test module) for the happy path, the refusal path and the error path, using fakes for anything that touches the OS, the network or the browser.
4. Update [README.md](README.md) (feature table), [CHANGELOG.md](CHANGELOG.md) under `[Unreleased]`, and any doc that lists tools or permission categories.

Plugins that add tools without touching the core are documented in [docs/plugins.md](docs/plugins.md) and are often the better route.

### Frontend

The web UI is hand-written HTML, CSS and JavaScript in `ibi/web/static/` with no framework, no bundler and no build step. Keep it that way: plain DOM APIs, `textContent` (never `innerHTML` with untrusted data), `fetch` against the token-authenticated API, and CSS variables for theming so light and dark modes both work. Serve it with `ibi serve` and check the browser console for errors.

## Commit messages and pull requests

- Use a short imperative subject line, for example `Fix reminder due parsing for "tonight"` or `Add scroll tool test for empty page`, and put the reason for the change in the body when it is not obvious.
- Keep each pull request focused on one topic; separate refactoring from behaviour changes.
- Fill in the pull request template: what changed, how it was tested, and the checklist. The boxes are commitments, not decoration.
- Reference issues with `Fixes #123`. Draft PRs are welcome if you want early feedback.
- Do not bump the version or edit release notes for a version in `CHANGELOG.md`; add your change under `[Unreleased]` and the maintainer handles releases.

## Review and releases

This is an unpaid, single-maintainer project. I aim to respond to issues and pull requests within about a week, but I cannot promise a fixed response time. Every pull request is reviewed for tests, permission and security impact, honest claims and attribution. I do not merge code I cannot test or understand; if something cannot be verified on the available machines it will be merged with an explicit "not verified" note or kept out.

Releases use semantic versioning and a tagged GitHub release with the matching `CHANGELOG.md` section. Before 1.0, minor versions may change internals and the database schema; breaking changes are listed in the changelog.

## Reporting bugs and benchmarks

For a bug report, include:

- the output of `ibi version` and `ibi doctor --json`;
- your OS, Python version and whether Ollama is running (and its version);
- exact steps to reproduce, what you expected and what happened;
- relevant lines from `<IBI_HOME>/logs/ibi.log`, **with secrets and personal paths removed**.

For a benchmark, run the probe and attach the JSON:

```bash
python benchmarks/perf_probe.py --speech --json benchmarks/my_machine.json
```

Open a discussion or an issue titled `Benchmark: <CPU model>` with the JSON and the machine description. See [docs/hardware.md](docs/hardware.md) for what the probe records.

## Licence of contributions

By contributing you agree that your contributions are licensed under the MIT License, the same licence as the rest of the project (see [LICENSE](LICENSE)). You keep the copyright to your work; do not contribute code you did not write or that you cannot licence this way.
