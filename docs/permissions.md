# Permissions and approvals

IBI can run commands, write files, drive a browser, press keys on your desktop and connect to external servers. None of that happens silently. Every tool call passes through one permission decision, and side-effecting tools are set to **ask** by default.

## The model

Every tool has a **category** (`terminal`, `browser`, `desktop`, `files_write`, …) and a **risk** (`safe` or `confirm`). Each category has a **policy**:

| Policy | Meaning |
| --- | --- |
| `allow` | The tool runs immediately when the assistant calls it. |
| `ask` | The call is parked in the task queue with its exact arguments; it runs only after you approve it. Denying it does nothing. |
| `deny` | The tool is refused. The refusal is shown to the assistant and recorded. |

A **per-tool override** (`permissions.overrides["tool_name"] = "allow" | "ask" | "deny"`) takes priority over its category policy.

Decision order, evaluated in `PermissionManager.decide()`:

1. **Hard denial** from the tool's own validator (see [Hard limits](#hard-limits-no-policy-can-override-these)) → `deny`. No policy or approval can override it.
2. **Per-tool override**, if one is set for that exact tool name.
3. **Category policy**.
4. If neither is set: `ask` for `confirm`-risk tools, `allow` for `safe` tools.

Then: `deny` → refused; `allow` → runs; `ask` + already approved → runs; `ask` + not approved → approval requested.

Risk does not weaken a policy: a `safe` tool in a category set to `deny` is denied, and a `confirm` tool in a category set to `allow` runs without asking.

## Default policies

| Category | Tools | Default |
| --- | --- | --- |
| `system` | `time_now`, `system_info` | `allow` |
| `web` | `web_search`, `web_fetch`, `weather_get` | `allow` |
| `docs` | `docs_index`, `docs_search` | `allow` |
| `reminders` | `reminders_add`, `reminders_list`, `reminders_complete` | `allow` |
| `files_read` | `files_list`, `files_read`, `files_search`, `code_outline` | `allow` |
| `files_write` | `files_write`, `files_edit` | `ask` |
| `desktop` | `desktop_open_app`, `desktop_screenshot`, `desktop_volume`, `desktop_brightness`, `desktop_media`, `desktop_type_text`, `web_open` | `ask` |
| `terminal` | `terminal_run` | `ask` |
| `browser` | `browser_open`, `browser_read`, `browser_click`, `browser_type`, `browser_press`, `browser_scroll`, `browser_links`, `browser_screenshot` | `ask` |
| `mcp` | every tool exposed by a connected MCP server (`mcp_<server>_<tool>`) | `ask` |
| `plugins` | every tool registered by a plugin | `ask` |

Why these defaults: `system`, `web` and `docs` are read-only and either local or ordinary web requests the user asked for; `files_read` only sees the workspace. Everything that changes your machine, writes files, spends network actions on your behalf or runs third-party code is `ask`.

## What "ask" looks like

When the assistant wants to call an `ask` tool, the turn ends with a short message ("Approval needed before I can run …") and the task appears as `awaiting_approval` with the tool name, a human-readable description and the arguments. Approve or deny it in whichever surface you are using:

| Surface | How you approve |
| --- | --- |
| **Web UI** | An approval card appears in the chat; the sidebar badge counts pending tasks; the **Activity** view lists tasks with Approve / Deny buttons and the execution history below. |
| **Tkinter widget** (`ibi widget`) | The pending action is shown inline with Approve / Deny buttons. |
| **Chrome extension** | The popup shows the pending task with Approve / Deny buttons. |
| **`ibi chat`** | An inline prompt asks ``Approve `<description>`? [y/N]``. Only `y`/`yes` approves; anything else (including an empty answer or non-interactive input) denies the task. After approving, it waits up to `--approval-timeout` seconds (default 120) for the result. |
| **`ibi ask`** | Prints the approval request; it does not approve anything by itself. Use `ibi chat`, the UI or the widget. |
| **`ibi voice`** | Speaks/prints the reply and tells you to approve in the web UI or `ibi chat`. |
| **MCP clients** (`ibi mcp serve`) | There is no interactive approver, so `ask` tools are refused with a message explaining how to allow them. Only tools whose policy is `allow` can be called over MCP. |

After approval the task is queued and executed by a single worker thread; the result is added to the conversation and to the execution history. If the IBI process stops while tasks are queued or running, they are marked `failed` on the next start with an explanation instead of being retried silently.

## Changing policies

**Web UI → Settings → Permissions**: a matrix of categories with `allow` / `ask` / `deny` selectors, plus a per-tool list of the same tools where you can add overrides.

**`config.json`:**

```json
{
  "permissions": {
    "policies": {
      "browser": "deny",
      "desktop": "ask",
      "files_write": "allow"
    },
    "overrides": {
      "files_write": "ask",
      "browser_screenshot": "allow",
      "mcp_notes_delete": "deny"
    }
  }
}
```

Notes:

- Setting a whole category to `deny` is the simplest way to turn a feature off; it also stops the assistant from even queueing those calls.
- To make an `allow` category ask for specific tools, override those tools to `ask`.
- Plugin and MCP tools use the `plugins` and `mcp` categories. Override them per tool (`notes_list`, `mcp_<server>_<tool>`) if you want finer control than the whole category.
- Turning off `browser.enabled`, `terminal.enabled`, `rag.enabled`, `speech.enabled` or `web.enabled` in settings disables the feature itself, independent of permissions.

## Hard limits (no policy can override these)

These checks run before or regardless of the policy decision, and fail closed:

- **Terminal (`terminal_run`)**
  - One single-line command only (no newlines or NUL bytes), at most 2000 characters.
  - A blocklist rejects catastrophic commands even when the policy is `allow`. It covers: recursive force-deletion of system directories or drive roots, `--no-preserve-root`, disk formatting/partitioning (`mkfs`, `fdisk`, `parted`, `wipefs`, `diskpart`, `sfdisk`), `dd` or redirection to raw disk devices, shutdown/reboot/poweroff/halt and PowerShell equivalents, `format C:`, boot/system file modification (`bcdedit`, `cipher /w`, `takeown /r`, `icacls` on a drive root), writing system registry hives, deleting services, changing user accounts, `chmod -R 777 /`, killing critical Windows processes, piping `curl`/`wget` into a shell, `Invoke-WebRequest | iex`, encoded PowerShell commands and fork bombs.
  - Runs with the workspace folder as the working directory, a timeout (default 20 s; the whole process tree is killed on expiry), truncated output, and an environment scrubbed of variables whose names look sensitive (`KEY`, `TOKEN`, `SECRET`, `PASSWORD`, `AUTH`, `CREDENTIAL`).
  - **The blocklist is best-effort, not a sandbox.** The real boundary is the approval prompt. Treat an approved command as one you typed yourself.
- **Workspace files (`files_*`, `code_outline`)**
  - Paths are resolved (including `..` and symlinks) and must stay inside `files.workspace`; anything else is refused with the workspace path in the message.
  - Read and write size limits (`files.max_read_bytes`, `files.max_write_bytes`).
  - `files_edit` requires an exact, unique match of the old text, so it cannot silently change the wrong place.
  - Reading binary files is refused; searches skip binaries and oversized files.
- **Document index (`docs_index`, `docs_search`)**
  - Only folders inside `rag.roots` (plus `<IBI_HOME>/documents`) can be indexed; the index-tool refuses paths outside them. Supported extensions only; skipped directories (`.git`, `node_modules`, virtualenvs, caches, build output); per-file size limit; per-run file cap.
- **Web tools**
  - `http` and `https` only. `web_fetch` refuses loopback, link-local and private addresses unless `web.allow_localhost` is explicitly turned on (SSRF guard). Response size is capped.
- **Browser tools**
  - `http`/`https` URLs only; Chromium runs headless by default in its own profile, separate from your everyday browser; screenshots are written to `<IBI_HOME>/screenshots`.
- **Desktop tools**
  - `desktop_open_app` opens known application aliases, executables, URLs, or URIs; `desktop_type_text` only types while the desktop is unlocked and focused. Nothing else reads the screen or keyboard.
- **Screenshots**
  - Stored under `<IBI_HOME>/screenshots` with generated names.
- **Secrets**
  - API keys never enter `config.json`; the settings API returns names only; logs redact token-like strings; child processes for terminal and MCP do not inherit variables with sensitive names.
- **MCP and plugins**
  - Both are always registered in categories `mcp` / `plugins` (default `ask`); a plugin cannot register a tool in a lower category. Over MCP, `ask` tools are always refused.

## Audit trail

Every decision that reaches the tool registry is written to the `executions` table and shown in **Activity → Execution history**: tool name, a short argument summary, status (`ok`, `error`, `denied`, `cancelled`), duration and error text. Tasks keep their own lifecycle (`awaiting_approval` → `queued` → `running` → `done` / `failed` / `denied` / `cancelled`). The history survives restarts; there is no clear button yet (deleting `ibi.db` resets it).

## What permissions do not protect against

- **Prompt injection through content.** A web page, document or email that the assistant reads can try to persuade the model to call tools. That is exactly why side-effecting tools are `ask` by default: you see the concrete tool and arguments before anything runs. Do not set `terminal`, `files_write`, `browser` or `desktop` to `allow` unless you accept that content the assistant reads can then trigger them.
- **An approved command doing more than it says.** Approval is the trust boundary; read the arguments on the card.
- **Other programs on your user account.** IBI's API token protects the local web server from web pages and other local processes that do not have the token, but anything running as your user can read `IBI_HOME` files directly.
- **Remote access.** If you enable `server.allow_remote` with a fixed token, anyone with that token can control IBI. Keep the server on loopback unless you know what you are doing.
