# Plugins

Plugins add tools to IBI without changing its source code. A plugin is a folder with a `plugin.json` manifest and a Python file that exposes a `setup(ctx)` function. Plugins are **discovered** at startup but only **imported** when you explicitly enable them.

> **Security:** a plugin is ordinary Python code running inside the IBI process with your user's privileges. There is no sandbox. Only enable plugins whose source you have read. Plugin tools are still permission-gated (category `plugins`, default `ask`), so the assistant cannot use them silently, but loading the plugin already executes its `setup()`.

## Quick start with the bundled example

The repository ships an example plugin in [`examples/plugins/notes/`](../examples/plugins/notes) with three tools: `notes_add`, `notes_list` and `notes_search`. Notes are stored in `<IBI_HOME>/plugin-data/notes.json`.

```bash
# copy the folder into your plugins directory
# Windows:  xcopy /E /I examples\plugins\notes "%APPDATA%\IBI\plugins\notes"
# Linux:    cp -r examples/plugins/notes ~/.config/ibi/plugins/notes

ibi plugins list           # notes 1.0.0 [available] — Example plugin: save, list and search short local notes.
ibi plugins load notes     # notes: loaded.   (also remembered in config.plugins.enabled for future starts)
ibi plugins list           # in a new process: notes 1.0.0 [enabled] — the running server / chat loads it on start
```

In the web UI, **Settings → Plugins** lists every plugin found in the plugin folders with a Load / Unload button and its state (available, enabled, loaded, or broken with an error). After loading, the three tools appear in the assistant's tool registry and in **Settings → Permissions** under the `plugins` category.

Try it in chat:

```text
Save a note: buy oat milk on the way home
List my notes
Search notes for oat
```

Because `notes_list` is in category `plugins` (default `ask`), IBI asks for approval the first time. To let listing run without a prompt, add an override in `config.json`:

```json
{ "permissions": { "overrides": { "notes_list": "allow", "notes_search": "allow" } } }
```

or set it in Settings → Permissions → per-tool overrides.

To stop using it: `ibi plugins unload notes` (or the Unload button). The folder stays; nothing is imported at the next start.

## Plugin folder layout

```text
<IBI_HOME>/plugins/
  my-plugin/
    plugin.json        manifest (required)
    plugin.py          entry module (default name; configurable via "entry")
    ...                any other files your plugin needs
```

Plugin folders are searched in `<IBI_HOME>/plugins` and in every folder listed in `plugins.dirs`. A folder without a `plugin.json` is ignored.

### `plugin.json`

| Field | Required | Rules | Meaning |
| --- | --- | --- | --- |
| `name` | yes | `^[a-z0-9][a-z0-9_\-]{1,39}$` (2–40 chars, lowercase) | Unique plugin id. Also the id used by `ibi plugins load <name>` and `plugins.enabled`. If omitted, the folder name is used. |
| `version` | no | string, ≤ 20 chars | Free-form version, shown in the UI. |
| `description` | no | string, ≤ 300 chars | Shown in the plugin list. |
| `author` | no | string, ≤ 120 chars | Shown in the plugin list. |
| `entry` | no | file name, default `plugin.py` | Python file to import. It must live inside the plugin folder. |

```json
{
  "name": "notes",
  "version": "1.0.0",
  "description": "Example plugin: save, list and search short local notes.",
  "author": "IBI contributors",
  "entry": "plugin.py"
}
```

If `plugin.json` is not valid JSON, or the name in it is invalid, the folder is skipped during discovery and does not appear in the list (`ibi plugins load <folder>` then reports that the plugin was not found). A folder without `plugin.json` is ignored. If the entry file is missing, the manifest lists an entry outside the plugin folder, or `setup(ctx)` raises, `ibi plugins load` and the UI report the error and nothing the plugin registered stays in the registry.

## Writing a plugin

The entry module must define `setup(ctx)` (or `register(ctx)`). IBI imports the module under an internal name, calls `setup(ctx)`, and records the tools it registered.

```python
def setup(ctx):
    ctx.register_tool(
        "hello_world",
        "Return a greeting for a name.",
        {
            "type": "object",
            "properties": {"name": {"type": "string", "maxLength": 80}},
            "required": ["name"],
        },
        _hello,
        risk="safe",
        keywords=("hello", "greet", "greeting"),
    )


def _hello(args, ctx):
    return f"Hello, {args['name']}!"
```

## The `PluginContext` API

`ctx` is an `ibi.plugins.api.PluginContext` with:

| Attribute | Type | Use |
| --- | --- | --- |
| `ctx.plugin_name` | `str` | The plugin's name. |
| `ctx.plugin_dir` | `Path` | The resolved folder the plugin was loaded from (read-only data files can live here). |
| `ctx.logger` | `logging.Logger` | Logger named `ibi.plugins.<name>`; messages go to the normal IBI log. |
| `ctx.tools` | `list[str]` | Names of the tools registered so far. |
| `ctx.registry` | `ToolRegistry` | Direct access to the registry. Prefer `register_tool`. |
| `ctx.config` | `Config` | The live configuration object. Treat as read-only; use `services` or persistence for changes. |
| `ctx.db` | `Database` | IBI's SQLite wrapper (conversation, task and RAG tables). Do not change IBI's own tables. |
| `ctx.paths` | `Paths` | Runtime folders: `ctx.paths.home`, `ctx.paths.workspace`, `ctx.paths.tmp_dir`, … Store your data under `ctx.paths.home` (for example a `plugin-data/` subfolder). |
| `ctx.services` | `Services` | The whole service container, if you need something not exposed above. It is internal API and may change between minor versions. |

### `ctx.register_tool(...)`

```python
ctx.register_tool(
    name,              # required; must match ^[a-zA-Z][a-zA-Z0-9_]{1,60}$ and be unique
    description,       # required; ≤ 500 chars, shown to the model
    parameters,        # required; a JSON Schema object for the arguments
    handler,           # required; callable(args, tool_ctx)
    *,
    risk="confirm",    # "safe" (read-only) or "confirm" (acts on the world)
    keywords=(),       # extra words that help the tool selector pick this tool for a request
    validator=None,    # callable(args) -> reason string or None; a reason is a hard denial
)
```

Returns the tool name.

- **Category and source.** Plugin tools are always registered in category `plugins` with source `plugin:<name>`. A plugin cannot choose another category. Permissions are controlled by `permissions.policies.plugins` or per-tool overrides.
- **`risk`** is metadata used by the UI and as the fallback if the category had no policy. `"confirm"` is the safe default; use `"safe"` only for tools that read data and change nothing.
- **`keywords`** are matched against the user's message together with the description when IBI chooses which tool schemas to send to the model (`model.max_tools_per_prompt`). Including a few words users are likely to type makes your tool much more likely to be offered to a small model.
- **`validator(args)`** runs before the permission decision and before the handler, on every call, including approved ones and calls over MCP. If it returns a non-empty string, the call is denied with that reason and nothing can override it. Use it for hard limits (paths, URLs, sizes, allowlists). If it raises, the call is denied (fail closed).
- **`parameters`** must describe the arguments the handler expects. Validation runs before the handler and rejects missing required arguments, unexpected arguments, wrong types and these keywords per property: `type` (`string`, `integer`, `number`, `boolean`, `array`, `object`), `items`, `enum`, `maxLength`, `minimum`, `maximum`. Keep the schema small and precise: it is sent to the model in every prompt where the tool is selected, so verbose schemas cost prompt-evaluation time on CPU. Strings longer than 100,000 characters are rejected.

### Handlers

`handler(args, tool_ctx)` is called with the validated argument dict and an `ibi.core.tools.ToolContext`. Return one of:

| Return value | Result |
| --- | --- |
| `str` | Success with that text. Keep it short; the model reads it. Output is redacted and capped at 60,000 characters. |
| `(ok, message)` tuple | `ok=True` is success; `ok=False` is a failure whose message is shown to the model and the user. |
| `ToolResult` | Full control (`ok`, `output`, `error`). |

Raising an exception is treated as a failed tool call with the exception text as the error; it never crashes IBI. Keep handlers fast (a few seconds at most). For long work, check `tool_ctx.check_cancel()` between steps so a cancel from the UI stops the task.

From `tool_ctx` you can read `config`, `db`, `permissions`, `services`, `conversation_id`, `task_id` and `logger`. Do not write to `tool_ctx.db` tables owned by IBI.

## Lifecycle and state

- **Enable / disable.** Plugins whose `name` is in `config.plugins.enabled` are loaded during `Services.start()` (which `ibi serve`, `ibi chat`, `ibi ask`, `ibi voice`, the widget and the web server all call). Enabling through the UI or `ibi plugins load NAME` adds the name to that list and loads the plugin in the running process; disabling removes it from the list and unregisters its tools via `unregister_source("plugin:NAME")`.
- **Failures.** If `setup(ctx)` raises, the tools it had already registered are removed, the module is dropped and the load call reports the error. If a plugin that is listed in `plugins.enabled` fails during startup, it is logged, shown as `broken` with the error in the plugin list, and IBI continues without it. Other plugins and IBI itself are unaffected.
- **State.** Plugins are reloaded on every start. Keep persistent data in a file under `ctx.paths.home` (see the example's `plugin-data/notes.json`, written atomically with a lock) or in your own SQLite table with a name that does not collide with IBI's tables. Do not rely on module globals for state that must survive a restart.
- **No hot reload.** After editing a plugin's code, unload and load it again, or restart IBI.
- **Unloading while a tool call is running** is not coordinated; unload when idle.

## How the assistant finds plugin tools

IBI never sends every tool schema to the model. For each step it scores tools by keyword overlap with the user's message (plus a few always-considered base tools) and sends at most `model.max_tools_per_prompt` (default 8). Plugin tools compete with built-in tools. Give your tool clear words in its `description` and `keywords` so a small model is offered it when relevant. Plugin tools work with `ibi ask`, `ibi chat`, the web UI, the widget, `ibi voice` and the MCP server (subject to permissions) without any further wiring.

## Checklist for plugin authors

- [ ] `plugin.json` is valid JSON with a lowercase `name` of 2–40 characters.
- [ ] `setup(ctx)` registers tools with precise `parameters` and a few `keywords`.
- [ ] The handler validates whatever the schema cannot express and returns friendly error strings instead of raising.
- [ ] Anything destructive has a `validator` that enforces your allowlists.
- [ ] `risk="safe"` is used only for read-only tools.
- [ ] Data is stored under `ctx.paths.home`, written atomically, and guarded against concurrent access if the tool can run from parallel requests.
- [ ] The plugin works with no network access unless it documents otherwise, and never logs secrets.
- [ ] You tested it through `ibi chat` and the web UI, including a denied approval.

## Current limitations

- Plugins can only register tools. There are no hooks for UI panels, custom providers, custom routes, commands or event listeners yet.
- There is no plugin packaging format or registry; a plugin is a folder you copy and enable.
- Plugin Python dependencies are not installed by IBI. If your plugin needs a third-party package, document it and import it lazily inside the handler (or validator) so a missing package produces a clear error instead of breaking loading.
- Plugin tools cannot be called over `ibi mcp serve` until their policy is `allow`, same as built-in `ask` tools.
