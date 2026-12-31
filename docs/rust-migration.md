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

## Regression ledger

- MCP capabilities. Reproduce with initialize capabilities {} and translate of samples/demo.en.srt with llmRetryCount 1. The reference returns a tool error. The initial Rust transport sent sampling/createMessage and waited even when the client did not advertise sampling. The transport had no per-connection capability check. Cover no sampling, an explicit client error, and a successful sample plus an interleaved ping.
- Bootstrap tests. The six rejection variants for a bad Loom package shared one incorrect assumption after adding CLI identity. The fixture considered every runtime.json to be a Loom installation. The recorded failure path was the valid, independently installed CLI. Cover corrupted CLI identity fields, invalid CLI paired with valid Loom, and rejected channel updates. Check that only the CLI manifest exists and absolutely no rejected Loom execution tree exists.
- MCP scalar coercion. A translate call with cuesPerGroup set to the JSON string "2" and a non-SRT input reached the reference handler. Rust rejected it at schema validation because it only read JSON numbers. Add quoted signed boundaries, overflow, boolean and malformed strings to the wire tests before sharing conversion in validation and dispatch. The reference also accepts null lang on probe and omits targetLanguage. Exercise null, empty and absent separately.
- Batch lists. Pass a UTF-16LE BOM file or a list with lone carriage returns to translate-batch. Rust's UTF-8-only reader and lines() miss .NET StreamReader BOM and line-ending behavior. Cover LE and BE, UTF-32, lone CR and mixed separators. Share the subtitle text decoder.
- Sampling responses. A reply with a 65,536-space content block next to valid indexed text counted the blank block toward the Rust size guard. RuntimeInfrastructure.cs filters blank text before measuring UTF-8. Exercise leading, trailing, interleaved and all-blank responses.
- Missing parent directory. Read or save a subtitle under a nonexistent parent. A single NotFound mapping reported a missing file even when the missing component was the directory. Check missing input, nested missing output directory after sampling, and nonexistent leaf in an existing directory separately.
- Mixed runtime payload. The initial Rust restore checked the main entrypoint and manifest, but unlike the packer accepted extra files under tools. Add cases for a DLL, a second executable and another RID before constraining the signed subtitle payload to exactly the executable and runtime.json. Loom's documented reference tree is independent.
- Reference test environment. Comparing a framework-dependent .NET build in a private SDK install returned status 131 for every command. The test's clean environment omitted the private SDK root. Only forward explicit DOTNET_ROOT and architecture-specific host paths and retain an isolated HOME. Test private roots, default system resolution, and credential exclusion. The packaged Rust smoke test still runs with no SDK paths.

### Runtime documentation

Compare the MCP sections of both READMEs with `src/mcp.rs` and the result of `tools/list`. Both pages still described the old SDK registration, omitted `ffmpeg_set_bin_dir` and presented the tool payload as the outer response. The hand-maintained examples had drifted from the wire contract. Check the published lists against the schema, test the documented error layers and enforce Rust-only entry points in source and installed-skill instructions.

### Historical package diagnostics

Restore from a verified Linux x64 cache populated with the original 0.2.9-beta package. A local diagnostic expected a missing Rust manifest. The real archive also includes `SubtitleExtractslator.Cli.dbg`, so the payload check correctly stops earlier. The minimal legacy test fixture had only the executable. Keep both rejection checks. Cover a cached Linux symbol file, a Windows symbol file on a direct restore and a nested macOS symbol bundle during an explicit update. The recovery reference needs to describe both diagnostics.

### Version selection and governed descriptions

The former build-version check queried the reference project's assembly properties. The Rust check now runs the compiled CLI under the same stable, beta, rollover and conflicting metadata scenarios. Only the selected release version overrides Cargo's source version. The package check independently tests the unpacked binary on each RID.

Two descriptions in the protected Lua workflow still say NativeAOT. Their bootstrap command and the verified absolute path remain valid. The old wording identifies the previous implementation and must never select a subtitle binary. Update the descriptions through the governed authoring process when workflow changes resume. Leave historical sessions bound to their original SO hosts.
