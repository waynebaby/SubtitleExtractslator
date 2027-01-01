# OpenSubtitles Auth And Interface Design

## Scope

The Rust [OpenSubtitles module](../src/opensub.rs) serves both the CLI and subtitle MCP. See [the contract tests and migration notes](rust-opensub.md) for HTTP behavior, retries and platform differences.

## Design Goals

1. Remove per-call secret arguments from operational OpenSubtitles interfaces.
2. Keep auth state mutations explicit and minimal.
3. Ensure MCP and CLI return actionable relogin guidance when auth is unavailable.
4. Keep OpenSubtitles operation calls deterministic and cheap.

## Command Model

Auth command group:
1. `subtitle auth login`
2. `subtitle auth aquire`
3. `subtitle auth status`
4. `subtitle auth clear`

Behavior:
1. `login`
- required fields: `api-key`, `username`, `password`
- missing required values in interactive terminal are prompted
- password input is hidden (no echo)
- validates session via OpenSubtitles login endpoint before saving
- writes auth cache
2. `aquire`
- no arguments
- reads and validates auth state for current operation
- may migrate the legacy working-directory cache
3. `status`
- no arguments
- reports whether auth cache is present and complete
- no disk write
4. `clear`
- no arguments
- deletes auth cache

Mutation rule:
1. only `login` updates credentials
2. only `clear` deletes
3. `status` is read-only. Credential acquisition can copy an existing legacy cache to the platform-specific location.

### Auth command mutation decision tree

```mermaid
flowchart TD
	A([subtitle auth <action>]) --> B{Action}
	B -- login --> C[Validate credentials and session]
	C --> D[Write auth cache]
	B -- clear --> E[Delete auth cache]
	B -- aquire --> F[Read and validate auth cache]
	B -- status --> G[Read auth cache state]
	D --> H([Return result])
	E --> H
	F --> H
	G --> H
```

## Credential Storage

Auth cache file:
1. Windows uses `%LOCALAPPDATA%/SubtitleExtractslator/opensubtitles.auth.json`.
2. Linux uses `$XDG_DATA_HOME` or `~/.local/share`, and macOS uses `~/Library/Application Support`, followed by the same relative path.
3. When the platform base directory is absent, the reference resolves a working-directory cache. Keep credential files private and outside version control.

Stored fields:
1. api key
2. username
3. password
4. endpoint
5. user agent
6. update time

Resolver behavior:
1. per-call optional overrides may replace endpoint and user agent
2. api key, username, and password come from auth cache

## OpenSubtitles Interface Changes

Operational surface (CLI + MCP):
1. `opensubtitles-search`
2. `opensubtitles-download`

Removed parameters:
1. api key
2. username
3. password

Remaining optional overrides:
1. endpoint
2. user agent

All operations resolve credentials through per-call `aquire` semantics.

## Auth preflight decision tree for operational calls

```mermaid
flowchart TD
	A([OpenSubtitles search/download requested]) --> B[Acquire from auth cache]
	B --> C{Cache exists and parseable?}
	C -- No --> X[Return auth_relogin_required]
	C -- Yes --> D{api key, username, password complete?}
	D -- No --> X
	D -- Yes --> E[Login to OpenSubtitles and resolve token]
	E --> F{401/403/token missing?}
	F -- Yes --> X
	F -- No --> G[Continue operation]
```

## Error Contract

Canonical auth error:
1. `code = auth_relogin_required`

Canonical guidance text:
1. `Run subtitle auth login and retry.`

MCP error payload:
1. `error.code`
2. `error.message`
3. `error.snapshotPath` (optional)
4. `error.guidance` (optional, stable for auth routing)
5. `error.timeUtc`

CLI behavior:
1. auth failures return `opensub::AuthError`
2. message includes explicit relogin guidance text

## Auth Failure Mapping

The following must map to relogin-required behavior:
1. auth cache missing or incomplete
2. login rejected (401)
3. permission denied (403)
4. token missing for protected endpoint
5. invalid cache parse

## Implementation Index

`src/opensub.rs` coordinates CLI and MCP requests. `src/opensub/auth.rs` stores credentials and migrates the legacy cache. `src/opensub/query.rs` normalizes queries and parses metadata. `src/opensub/service.rs` handles login, retries, downloads and diagnostic redaction.

The Rust implementation omits API credentials for files hosted outside the active API origin. See the [OpenSubtitles contracts](rust-opensub.md) for the reference comparison.

Skill-facing docs intentionally omit internal rationale and focus on runtime contract.