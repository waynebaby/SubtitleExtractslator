# OpenSubtitles behavior inventory

Source under `SubtitleExtractslator.Cli` at development 76f99ea. Tests use fake credentials and an ephemeral loopback service. The original .NET test project contains no OpenSubtitles coverage.

| Surface | Reference and behavior |
|---|---|
| CLI | `CliCommandRunner.cs` requires input, lang and both search queries, or input, lang and output for download. Reject nonpositive rank before auth. Preserve `subtitle auth login\|aquire\|status\|clear`, TTY prompts with hidden password, endpoint and user agent overrides. Reject obsolete `--opensubtitles-api-key` on credential acquisition. CLI results use PascalCase and CLI failures use stderr plus exit 1. |
| Cache | `OpenSubtitlesAuthStore.cs` uses LocalApplicationData/SubtitleExtractslator/opensubtitles.auth.json. LocalApplicationData depends on LOCALAPPDATA (Windows), HOME/Library/Application Support (macOS), XDG_DATA_HOME or HOME/.local/share (Linux). An absent base directory yields a relative path in .NET. Login validates online before saving credentials. Status inspects only the primary path without a network call. Acquire migrates a legacy relative cache. Clear removes both. |
| Search | `SubtitleOperations.cs` and `OpenSubtitlesAccessor.cs` support OPENSUBTITLES_MOCK after credential acquisition. Try primary and normalized queries, target language and any language. Try spaced and stripped variants, Chinese and English aliases, then unrestricted language if strict search is empty. Collect up to five unique candidates, order by descending score then case-insensitive name. Search errors produce an empty list except for errors requiring login. |
| HTTP | API key, User-Agent and JSON accept headers, POST login for bearer token, base_url override, 60s timeout, GET subtitles, 20 attempts for rate-limited searches with numeric/date Retry-After capped at 120s or increasing delay. HTTP 401/403 and missing token require login. Do not include raw credentials in diagnostics. |
| Download | CLI checks local file existence, resolves file ID directly or searches by rank using episode-derived query. Prefer POST download with file_id over a transient candidate URL. GET raw bytes without bearer token. Preserve parent directory creation and direct-file-id/search-rank result strategies. |
| MCP | `McpTools.cs` removes transient URLs, uses fileId and output directly without requiring a local input, and maps auth_relogin_required with login guidance. |
| Internal workflow | `WorkflowOrchestrator.cs` can prompt a CLI user to adopt candidate 1. Accept y/yes, fall back to local extraction on download failure. This internal workflow has no dedicated .NET CLI command. |

Run `python3 tests/opensub_contract.py /absolute/path/to/executable` for each implementation. Tests use isolated temporary directories and never access the production API. Rust unit tests additionally exercise query derivation, retry boundaries, candidate parsing, error redaction and cache parsing. Real service, platform-specific cache locations and interactive terminal behavior require separate verification.

Security differences from the .NET reference apply to diagnostics and outbound credentials. The Rust client redacts sensitive response values, avoids logging request bodies that contain credentials, and only includes an API key on a file request to the active API origin. The reference sent the key to third-party file servers. Use `TEST_DOTNET_REFERENCE=1` only for the reference invocation of the contract script, which omits the key suppression assertion. Direct requests to both same-origin and external file servers omit the bearer token.

## Validation notes

Running the .NET CLI contracts concurrently with the Rust tests once produced a transport error during `test_direct_download`. The Rust suite passed in that run. The original failure did not recur in ten isolated repeats of that .NET test. Its cause remains unconfirmed. Added coverage for missing second-session tokens, preserving a pre-existing file on download rejection and preferring an ID over a stale direct URL. The additional cases use the same loopback fixture. No production change was made for this reference-only incident.

### User-Agent parity regression

Reproduce with `subtitle auth login` against the loopback service and `--opensubtitles-user-agent "App/1.0 Extra"`. Before the correction, Rust accepted the login and persisted the credentials. .NET rejected the extra product before contacting the server. The initial implementation delegated validation to the HTTP header parser, which permits arbitrary header text. The reference uses `ProductInfoHeaderValue.Parse`, requiring one product or one comment. Add contracts before changing the parser for a missing version after a slash, whitespace normalization around the slash, and nested comments. Also cover a malformed comment and the original extra-product case.

On Linux x64 all 20 loopback CLI/MCP tests passed on both the NuGet 0.2.9-beta reference executable and the Rust debug executable. All seven Rust unit tests passed. The reference invocation used `TEST_DOTNET_REFERENCE=1` for the documented cross-origin header difference. No real OpenSubtitles account or external service was used.

### User data directories created on first login

Point HOME at a new Linux profile or set XDG_DATA_HOME to an absolute location that does not exist yet. Login in one directory, change directories, then run status and clear. The reference and initial Rust implementation selected a relative cache when the base did not exist. Status could not see the login and clear left the first copy behind.

Use the absolute user data path even before its directory exists. A successful login or migration creates the directory. Status checks the primary cache without creating directories or using the network. For an existing working-directory cache, run `subtitle auth aquire` from the original directory to migrate it. Clear from that directory to remove both files. Cover a fresh home, a missing absolute XDG path, an existing XDG path and migration after read-only status. An environment with no absolute user directory retains the legacy relative path.
