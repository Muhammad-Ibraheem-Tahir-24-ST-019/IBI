# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | yes (current) |

IBI is a pre-1.0, solo-maintained project. Security fixes are released as patch versions on the latest minor line.

## Reporting a vulnerability

**Please do not open a public issue for security problems.** Use GitHub's private vulnerability reporting:

**<https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI/security/advisories/new>**

If that form is unavailable, contact the maintainer, Muhammad Ibraheem Tahir, at <tahhiribraheeem@gmail.com> with `[IBI security]` in the subject.

Please include:

- what the issue is and which file, tool, endpoint or setting is involved;
- steps to reproduce, or a small proof of concept;
- the IBI version (`ibi version`), OS and Python version;
- the impact you believe it has.

Do not include real API keys, tokens, personal data or other people's private information. Use dummy values.

**What to expect:** I aim to acknowledge a report within 7 days and to give an initial assessment within 14 days. This is an unpaid, single-maintainer project, so these are targets, not a contractual SLA. If the report is confirmed I will fix it, credit you in the advisory and changelog unless you prefer otherwise, and publish a patch release. If I cannot reproduce it or consider it out of scope, I will explain why. There is no bug bounty and no payment.

Please give me a reasonable opportunity to fix the issue before publishing details. This policy follows the spirit of coordinated disclosure, not a specific foundation's process.

## Scope

### In scope

- Authentication or origin bypasses on the local web server: reaching `/api/*` without the session token, bypassing the loopback `Host` check (DNS rebinding), CORS misconfiguration that lets an arbitrary web page drive the API, token leakage through responses, logs or URLs beyond the documented `?token=` for SSE.
- Remote code execution, command injection, path traversal or sandbox escape in any tool or endpoint: workspace confinement in `files_*`, the `docs_index` roots check, terminal argument/command handling, desktop helpers, `browser_*` URL handling, MCP command/env handling, plugin loading.
- SSRF: `web_fetch` (or another tool) reaching loopback, link-local, private or cloud-metadata addresses by default, or non-http(s) schemes.
- Secret exposure: API keys or tokens written into `config.json`, returned by an API, written to logs or screenshots, or inherited by child processes when the scrubbing should have removed them.
- XSS or HTML injection in the web UI or the extension that leads to script execution or token theft, and CSP/header weaknesses in the web server.
- Permission bypass: running an `ask` or `deny` tool without approval, including over MCP (`ibi mcp serve`), in the task queue, or via crafted arguments that skip a hard-deny validator.
- Denial of service that is more than a local user running their own paid-for CPU at full tilt: for example a request that crashes or permanently hangs the server for other local tabs, unbounded memory growth from a single API request, or a malformed MCP message that takes the server down.
- Vulnerabilities in the bundled example plugin or the extension's permissions/manifest.

### Out of scope

- **Prompt injection or the model doing something wrong after the user approved it.** Content the assistant reads (web pages, documents) can try to steer the model; that is why side-effecting tools are `ask` by default. A report about the model being persuaded to request a tool, where the approval prompt shows the real tool and arguments correctly, is not a vulnerability — but a case where the approval card hides or misrepresents what will run **is**.
- **Effects of commands the user explicitly approved** or of policies the user deliberately set to `allow`.
- **Anyone with access to the user's OS account** reading `IBI_HOME` (`config.json`, `.env`, `ibi.db`, logs). IBI does not claim to protect data from other processes running as the same user.
- **Terminal blocklist gaps in isolation.** `terminal_run` is documented as a best-effort guard, not a sandbox; the approval prompt is the boundary. Report the blocklist bypass only if it can be triggered *without* the user approving the exact command shown to them.
- **Vulnerabilities in third-party dependencies** (Ollama, faster-whisper, Playwright, pypdf, etc.) with no IBI-specific impact. Report them upstream; Dependabot and `pip-audit` track them here.
- **Unverified or missing features** (see the README's known limitations) unless they create a security problem.
- **Model quality, hallucinations, bias or offensive outputs** of the models you choose to run.
- **The ZIP file in the upstream S.A.R.A repository** (below) — it is not part of IBI.

## Known upstream risk: the ZIP linked from the old S.A.R.A README

The README of the upstream repository this project descends from (`Orianagroovy128/Sara-the-ai-assistant`, commit `6a0a77f`; the same README is carried in IBI's history at `15e3f53` without the ZIP) redirects four links — the "OpenClaw" link, the official Ollama download link, a `git clone` command and the author's profile — to a file committed in that repository (added in upstream commit `4c92f72`):

```text
https://raw.githubusercontent.com/Orianagroovy128/Sara-the-ai-assistant/main/assets/assistant_Sara_ai_the_v2.4.zip
```

A ZIP archive served as raw GitHub content, with the official Ollama download link and a clone command rewritten to point at it, matches the pattern of a supply-chain lure (for example a fake installer or a malicious browser extension). **IBI did not download, extract or run that file**, and it is not in this repository or its history. The legacy Python code in the original S.A.R.A commit does not download or launch it either (its "OpenClaw" references are an HTTP client for a local gateway).

What you should do:

- If you cloned the old Sara repository or followed its README, **do not run `assets/assistant_Sara_ai_the_v2.4.zip`**. Delete it.
- If you already ran it or installed anything from it, treat the machine as potentially compromised: scan it, change passwords for accounts used on it, and review browser extensions and startup entries.
- Always install Ollama from <https://ollama.com/download> and IBI from <https://github.com/Muhammad-Ibraheem-Tahir-24-ST-019/IBI>.
- Warnings about the upstream repository itself belong with the upstream owner or GitHub support; this policy covers IBI.

## How IBI is designed to be secure

Details are in [`ARCHITECTURE.md`](ARCHITECTURE.md) and [`docs/permissions.md`](docs/permissions.md). The short version:

- **Loopback first.** The server binds to `127.0.0.1`; binding elsewhere requires `server.allow_remote` and a fixed token. A `Host` header check blocks DNS rebinding. CORS is limited to the local UI and `chrome-extension://` origins.
- **Token on every API call.** A random token per session (or a fixed `IBI_API_TOKEN`), compared with `hmac.compare_digest`. The extension only has host permissions for `http://127.0.0.1/*` and `http://localhost/*`.
- **Permissions for side effects.** `files_write`, `desktop`, `terminal`, `browser`, `mcp` and `plugins` default to `ask`; approvals show the concrete tool and arguments; every decision is logged to the execution history. Hard-deny validators cannot be overridden by a policy or approval, and they fail closed.
- **Secrets stay out of settings and logs.** API keys live in `<IBI_HOME>/.env` or the environment; `config.json` stores only the variable name; `GET /api/secrets` returns names, not values; logs redact token-like strings and known secret values; child processes get a scrubbed environment; `.env` is written with owner-only permissions where supported and is git-ignored.
- **Least data.** Prompts go only to the provider you configured; non-loopback providers are refused while `privacy.local_only` is true (the default). There is no telemetry or analytics of any kind.
- **No secrets in the repository.** The repository contains no API keys, personal data, local models or private screenshots; `.env`, databases, logs and generated media are git-ignored.
- **CI checks.** Every push and pull request runs `ruff`, `bandit` (medium and above), `pip-audit --skip-editable` and the test suite on Windows and Linux.

## Safe harbour

I will not pursue legal action against anyone who reports a vulnerability in good faith, follows this policy, avoids privacy violations and data destruction, and does not exploit the issue beyond what is needed to demonstrate it.

## Verifying this repository

If you suspect the repository or its maintainer account has been compromised, check that commits are signed by the maintainer's account, that no unexpected files touch `.env`, workflows or releases, and compare tags against the GitHub Releases page. Report suspected tampering through the private channel above or to GitHub support.
