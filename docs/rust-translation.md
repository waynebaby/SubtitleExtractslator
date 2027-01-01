# Translation compatibility

Inventory for development at `76f99ea`. Reference methods are in `RuntimeInfrastructure.cs`, `WorkflowOrchestrator.cs` and `SubtitleOperations.cs`. Scope includes the live CLI and MCP translation path. The .NET test provider is replaced by deterministic local responses.

| Boundary | Observable contract |
| --- | --- |
| Input and output | Require .srt and at least one parsed cue on translate, read UTF-8 and detect BOM, skip non-index and non-arrow pairs, accept comma or dot and exactly hh:mm:ss.fff, reject out-of-range TimeSpan. Sort by index on save and emit UTF-8 BOM, native newlines, blank cue separator. Return PascalCase groups including TimeSpan strings. MCP omits group details. |
| Grouping | Stable start order. SUBTITLEEXTRACTSLATOR_CUES_PER_GROUP defaults to 5 (1–500), SUBTITLEEXTRACTSLATOR_TRANSLATION_BODY_SIZE to 20 (1–32), SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM to 4 (1–32). Explicit overrides precede the environment. Body units have one adjacent context group per side. |
| Context | Use XML previous, indexed main and following sections, with a hint listing group indices. Keep every source cue and timeline. Normalize full-width brackets and selected invisible characters, use the last occurrence of each translated index, retry on missing indices. Wrap translated words or split long tokens to 32 display cells. |
| HTTP | GET derived /models first. Any HTTP answer permits translation. OCR checks HTTP status, model ID, state or status, and image modality when reported. POST legacy local /api/v1/chat, OpenAI or Claude. Use LLM_ENDPOINT, LLM_MODEL, LLM_API_TYPE, LLM_SYSTEM_PROMPT, LLM_REASONING, LLM_MAX_TOKENS. |
| Auth | LLM_AUTH_TYPE none, key, azure-rbac. Key precedence LLM_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY. Bearer, Azure api-key or Claude x-api-key and LLM_ANTHROPIC_VERSION. Azure bearer uses LLM_AZURE_SCOPE. Key preflights use the provider headers. RBAC preflights are anonymous. |
| Retry and sampling | CLI or MCP override, then LLM_RETRY_COUNT, default 3 (1–20) with 400 ms × attempt delay. MCP uses sampling/createMessage only. Hard guard 65536 bytes, dynamic guard twice the rolling mean after four validated interior samples, window of five per task. Oversize retry hint. |
| Artifacts | CLI HTTP requests record Markdown under translatehistory in SUBTITLEEXTRACTSLATOR_TEMPDIR. HTTP, empty output and count errors write snapshots. DUMP_PROMPT has no active branch in the .NET implementation. Never place authorization headers in logs. |
| Coverage | TranslationBatchTests maps to sample discovery and one offline round trip per SRT using fake translated text. Additional contracts cover irregular input, context, guard, retries, authentication and transport. Live Azure tenant access is a separate integration check. |

## Regression ledger

### Single-block MCP translation request

Reproduce with a sampling-enabled MCP client using protocol 2025-06-18. Initialize, call translate on samples/demo.en.srt and compare the outbound sampling/createMessage params to the .NET 0.2.9-beta package. The Rust request put the only text block in an array. The .NET SDK serializes a one-element list into a single JSON object. A client expecting content.text cannot read the array. Add tests for the object shape with multiline CJK text, blank model hints and custom token/system settings with an explicit model. The fix applies only to sampling requests.

### Malformed timestamps

Run translate against a local /models mock and an SRT with timestamp 00:00:01,00. The .NET parser distinguishes an incomplete or malformed prefix from excess trailing characters. Rust returned the trailing-character error for every syntax failure. Cover missing precision, malformed separators and non-ASCII digits independently, and retain a trailing-character test.

### Out-of-range timestamps

Compare the first error line on inputs using an hour of 24, a minute of 61 or a second of 60. The Rust range check omitted the normalized token included by .NET in CLI and batch errors. Check hour, minute and second overflow separately and preserve the comma-to-dot normalization.

### Empty OpenAI-style fields

Serve an empty string in `output` together with valid indexed text in `content`, then serve a valid response to the next request. With two attempts allowed, the .NET 0.2.9-beta apphost made two requests and Rust made one. Rust used the same nonblank filter for all fields. The reference treats string-valued `output` and `content` as final, including blank values that trigger the existing retry policy. Tests cover an empty output before content, whitespace-only content before choices, an empty content after a reasoning-only block, and valid fallback from blank `output_text` to a structured result.

### Translation health history correlation

Translate with a model name surrounded by spaces and make the mock return one incomplete response before success. With `LLM_MODEL=" demo "`, the .NET 0.2.9-beta history used a shared `translate-<32 hex digits>|demo|zh` bucket throughout one task. Rust kept its monitoring window per task but logged only the untrimmed model and language. Add tests for trimming and case preservation, missing components, and distinct task scopes across sequential translations and the compound workflow.

### History for rejected model output

Using the same two-attempt fixture, the .NET apphost produced three Markdown files and Rust produced two. Rust emitted one file per attempt, losing the ordinary response record when a decoded HTTP result failed subtitle validation. Preserve both the response and validation-error records on incomplete or blank output, and keep one error record on a transport failure. Test all three situations independently.

## Azure identity and platform coverage

The client uses Azure Identity for Rust and the configured `LLM_AZURE_SCOPE`, defaulting to `https://cognitiveservices.azure.com/.default`. Service-principal authentication uses `AZURE_TENANT_ID` and `AZURE_CLIENT_ID` plus either `AZURE_CLIENT_SECRET` or `AZURE_CLIENT_CERTIFICATE_PATH`. The certificate path accepts PFX or a combined PEM certificate and RSA private key. OpenSSL converts PEM to PKCS12 in memory. The SDK handles certificate assertions and token renewal. Its options honor `AZURE_CLIENT_CERTIFICATE_PASSWORD` and `AZURE_CLIENT_SEND_CERTIFICATE_CHAIN`. Other SDK providers cover federated workload identity, VM or App Service managed identity, Azure CLI and Azure Developer CLI.

SDK differences matter for deployments relying on .NET-specific credential providers. The Rust SDK has no provider for Visual Studio, Azure PowerShell, the desktop shared cache or username/password sign-in. Operators using only these sources need a supported credential provider. No interactive browser sign-in is enabled. Local tests exercise an App Service identity stub, a rejected PFX and invalid PEM without real credentials. A successful live tenant grant, production federation and certificate login need separate validation.

## Verification

Run `cargo test --locked translation::` and `python3 -B tests/translation_contract.py` after building. To repeat the same HTTP, authorization and concurrency checks against the reference apphost, set `SUBTITLE_TEST_CLI` to its absolute path. The fake endpoint accepts both the .NET chunked request body and Rust requests with Content-Length. It checks that a reachable 404 /models still permits translation, that output survives reversed completion order, and that failed requests leave the destination unwritten. All filesystem writes during the HTTP tests use a temporary directory.

The Rust Markdown history redacts configured API keys and endpoint URL credentials or query strings. Error snapshots point to this protected history. The history still contains input text and the provider response, so choose a private temporary directory.

### Endpoints with a query string or trailing slash

A loopback translation request to `/v1/chat/completions?api-version=2025-02-01` reached the correct POST path but probed `/v1/chat/completions?api-version=2025-02-01/models`. Both implementations originally matched suffixes against the entire URL. This also selected the wrong payload for `/api/v1/chat?stream=false` and `/api/v1/chat/`. Cover a versioned chat URL, URL-encoded parameters on a nested Claude route, an existing models path, and a local chat URL with a query or trailing slash. Determine the route from the path, preserve query parameters on the derived health request and send the POST to the exact configured URL. A bare `/v1` is not expanded to a chat route.

### Authenticated bitmap OCR

With a loopback `LLM_ENDPOINT`, `LLM_AUTH_TYPE=key` and a dummy key, the historical CLI and initial Rust port sent a Bearer token to the health check but omitted it from PGS and VobSub generation requests. An endpoint enforcing authentication on both calls rejected OCR. The OCR request builder did not apply authentication. Cover PGS generation with retries, VobSub batches, explicit anonymous mode and the fallback OCR URL. Restrict credential routing to the explicitly configured primary endpoint. Keep sampling independent of HTTP credentials and prevent credentials from following cross-host redirects.

### Models route authority

For an endpoint named `http://chat`, matching the entire URL against the suffix `/chat` would consume the hostname. Only match the parsed path. Verify host-only, IPv6 and escaped-prefix endpoints with nonstandard ports and queries without sending any network requests.

### Matching replies to out-of-order cues

Give one translation unit two cues with increasing times but indices 2 and 1. Have the model prefix each line with a fixed marker. Both the original C# implementation and the initial Rust implementation returned success with the first and second translations swapped. Grouping is chronological, while the prompt numbers a stable sort by cue index. Zipping numbered replies directly with the chronological body loses the association. Preserve prompt order, group order and SRT serialization order, but undo the prompt permutation before rebuilding the cues. Check a reversed pair, a three-way permutation and repeated indices with equal start times.

### Selecting the authentication header by host

Use a local chat endpoint with `?name=openai.azure.com` and explicit key authentication. Both implementations sent an Azure `api-key` header to a non-Azure host. In automatic mode the same substring could select managed identity. Match the parsed hostname, including the DNS label boundary, for both automatic selection and key delivery. Exercise a query parameter, a path with automatic authentication and misleading domain names. Retain Azure headers for genuine Azure hosts and the explicit authentication choices.

### An indexed reply can still drop dialogue

Return `[1]` followed by a line containing `[2] translated` for two nonempty source cues. The C# reference and Rust CLI 0.2.10-beta accepted the full set of numbers and replaced an existing file with a blank first translation. The missing check was on the final text at each numbered position.

For CLI and MCP, retry that group when a nonempty source would be replaced by blank text. Use the prompt order and the last value for each number after normalization. Allow a blank translation for a genuinely blank source. On exhaustion report failure before writing the output. Test whitespace followed by recovery, zero-width content exhausting the retry budget and duplicate indices whose final value is empty. Also check an empty source in a reordered group and a duplicate that corrects an empty response.

Exclude this invalid response from the rolling size window. Otherwise a tiny fourth sample can lower the guard and reject a legitimate retry. Exercise a single worker with three qualifying groups, an empty fourth response and a longer valid retry.

### Invalid responses and the rolling size limit

With one worker, six single-cue groups and two attempts, return four short valid responses and one invalid response. For the fifth group, an empty response, an out-of-range number or an unnumbered string was recorded as a fourth interior sample in both the .NET reference and the initial Rust port. The resulting small guard rejected a longer valid retry. Only record a sample after the entire reply passes validation. Keep the original sample window and guard for valid groups, including four valid interior samples followed by an oversized result.

### Batch paths that alias another file

List both `movie.srt` and `movie.zh.srt` and target their directory with language zh. Earlier implementations reserved only generated names. The first job overwrote the second source, and the next request translated that newly written output. Relative paths, symlinks, hard links and a list file named like an output can hide the collision. A missing source could also be created by an earlier job.

Reserve the list and all input paths before assigning names. Keep duplicates in order and use the existing .2, .3 numbering on collisions, including aliases of earlier outputs. Keep missing inputs as per-item failures and allow updates to unrelated existing files. Test reversed and repeated tasks, custom suffixes, links and missing paths. Explicit single-file output selection is unchanged.

### No parsed cues

Translate a blank or malformed file over a previous result. With zero units both implementations skipped generation and saved only a BOM. Reject zero parsed cues before saving. Cover CLI, MCP and a mixed batch. The CLI still performs its endpoint check, MCP sends no sampling request and a cue with a timestamp and empty dialogue remains valid.

### Choosing the identity for a health check

Select Azure RBAC and also configure an API key. The translation preflight reread the key and sent it as Bearer even though generation selected RBAC. Claude and Azure key requests also used unrelated Bearer headers in preflight. Derive both requests from the validated HTTP configuration. Test RBAC with an unrelated key, Claude headers and the anonymous override, and inspect Azure header selection without contacting a tenant. RBAC checks reachability anonymously to preserve the identity acquisition order.

### Sampling without an HTTP provider

Set HTTP key mode without a key or supply an unsupported HTTP API or reasoning setting. The old shared provider validated those settings before checking the transport, rejecting a capable MCP host without requesting a sample. Validate HTTP settings only for CLI requests. Verify these three cases with model hint, system prompt and token limit, keeping the existing errors for missing sampling capability and invalid CLI settings.

### Multi-hop missing input links

Point a listed input through two symbolic links to the first job's planned output. Following only the first link let the earlier job create the last target and the next request translate the generated result. Reserve each target relative to its own link directory, keeping the original spelling for cycle detection. Bound this walk to 64 hops. Test relative and absolute chains, parent-directory aliases and long chains. A cycle or an unrelated missing target still fails just that task.
