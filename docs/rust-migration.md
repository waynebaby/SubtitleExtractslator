# Subtitle CLI compatibility ledger

Baseline is development 76f99ea, including the release interlock. The C# sources and tests are reference inputs only. The independent SO runtime is out of scope. Rust source lives in src, with wire fixtures captured from the signed linux-x64 CLI 0.2.9-beta. Keep the C# program out of all deployed paths.

| Surface | Behavior to preserve | Verification |
| --- | --- | --- |
| AppOptions, Program, RuntimeContract | Case-insensitive keys, positional command precedence, multi-token paths and user agent, --mode cli/mcp, --help, --guide, --version, --capabilities, --quiet, --env and unknown-command help | tests/runtime.rs and scripts/compare_cli.py |
| CliCommandRunner | PascalCase JSON, exit 0 for results including partial batches, exit 1 and snapshot path on error. translate-batch reads UTF-8 lists, ignores blanks/comments, suffixes duplicates case-insensitively, continues on item errors | tests/runtime.rs |
| McpTools, AppJsonContext | Seven input schemas in src/tools.json, server identity, stdio JSON-RPC, sampling/createMessage, compact camelCase text content omits absent fields. Distinguish tool errors, invocation failures and protocol errors | tests/runtime.rs and scripts/verify_native_beta.py |
| RuntimeInfrastructure | FFMPEG_BIN_DIR and optional mcp.json servers entry, SUBTITLEEXTRACTSLATOR_CLI_LOG and SUBTITLEEXTRACTSLATOR_MCP_LOG, SUBTITLEEXTRACTSLATOR_TEMPDIR or system temp/SubtitleExtractslator. Diagnostics on stderr. Omit raw arguments from snapshots to avoid persisting secrets | config and error tests |
| SubtitleOperations, PgsSupDecoder, VobSubDecoder | probe, extract, subtitle-timing-check, text reuse, bitmap artifacts, OCR HTTP/sampling, mux, FFmpeg platform discovery | media tests and real FFmpeg smoke |
| OpenSubtitlesAccessor, OpenSubtitlesAuthStore | opensubtitles-search, opensubtitles-download, subtitle auth login, aquire, status, clear, cache path and permissions, mock and HTTP, retries, fileId and candidate rank | isolated auth and local service tests |
| WorkflowOrchestrator | translate only accepts SRT. Preserve internal RunWorkflowAsync routing separately, without adding a command. Group and body overrides, contextual history, retries, health, provider auth and concurrency | translation and workflow tests |
| Runtime packages | Eight existing RID IDs and executable paths. Validate catalog SHA-512, size, nuspec, Rust identity and selected binary. No old cache fallback. Keep exact version and channel from release resolver | Python bootstrap suite and matrix jobs |

Environment inventory in addition to the above: LOCALAPPDATA, USERPROFILE and per-platform home directories, OPENSUBTITLES_MOCK, SUBTITLEEXTRACTSLATOR_{CUES_PER_GROUP,TRANSLATION_BODY_SIZE,TRANSLATION_PARALLELISM,DUMP_PROMPT,PGS_OCR_MAX_CUES}, SUBTITLEEXTRACTSLATOR_{BITMAP,PGS}_OCR_{BATCH_SIZE,ENDPOINT,MODEL,TIMEOUT_SECONDS}, LLM_{ANTHROPIC_VERSION,API_KEY,API_TYPE,AUTH_TYPE,AZURE_SCOPE,ENDPOINT,MAX_TOKENS,MODEL,REASONING,RETRY_COUNT,SYSTEM_PROMPT}, OPENAI_API_KEY, ANTHROPIC_API_KEY and Azure credential chain settings. Never include credentials in fixtures.

The original tests do not establish provider interoperability, cross-platform packaging, real Azure identity, real OpenSubtitles or OCR accuracy. Run deterministic substitutes first. Record live checks separately. A passing Linux run alone does not qualify the other seven RIDs.

## Baseline results

On Linux x64 with .NET SDK 9.0.321, dotnet test ran 30 tests, all passing with none skipped. Restore reported ImageSharp 3.1.12 advisories in the reference project. Do not use untrusted media for reference tests. The Rust path does not depend on ImageSharp. The original public executable also passed the local OpenSubtitles and translation HTTP fixture suites. src/tools.json captures its tools/list response. Runtime tests port the externally observable assertions of RuntimeContractTests.cs, replacing reflection checks with metadata and wire checks.
