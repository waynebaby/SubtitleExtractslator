# Translation compatibility

Inventory for development at `76f99ea`. Reference methods are in `RuntimeInfrastructure.cs`, `WorkflowOrchestrator.cs` and `SubtitleOperations.cs`. Scope includes the live CLI and MCP translation path. The .NET test provider is replaced by deterministic local responses.

| Boundary | Observable contract |
| --- | --- |
| Input and output | Require .srt on translate, read UTF-8 and detect BOM, skip non-index and non-arrow pairs, accept comma or dot and exactly hh:mm:ss.fff, reject out-of-range TimeSpan. Sort by index on save and emit UTF-8 BOM, native newlines, blank cue separator. Return PascalCase groups including TimeSpan strings. MCP omits group details. |
| Grouping | Stable start order. SUBTITLEEXTRACTSLATOR_CUES_PER_GROUP defaults to 5 (1–500), SUBTITLEEXTRACTSLATOR_TRANSLATION_BODY_SIZE to 20 (1–32), SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM to 4 (1–32). Explicit overrides precede the environment. Body units have one adjacent context group per side. |
| Context | Use XML previous, indexed main and following sections, with a hint listing group indices. Keep every source cue and timeline. Normalize full-width brackets and selected invisible characters, use the last occurrence of each translated index, retry on missing indices. Wrap translated words or split long tokens to 32 display cells. |
| HTTP | GET derived /models first. Any HTTP answer permits translation. OCR checks HTTP status, model ID, state or status, and image modality when reported. POST legacy local /api/v1/chat, OpenAI or Claude. Use LLM_ENDPOINT, LLM_MODEL, LLM_API_TYPE, LLM_SYSTEM_PROMPT, LLM_REASONING, LLM_MAX_TOKENS. |
| Auth | LLM_AUTH_TYPE none, key, azure-rbac. Key precedence LLM_API_KEY, OPENAI_API_KEY, ANTHROPIC_API_KEY. Bearer, Azure api-key or Claude x-api-key and LLM_ANTHROPIC_VERSION. Azure bearer uses LLM_AZURE_SCOPE. The health probe has its own Bearer policy. |
| Retry and sampling | CLI or MCP override, then LLM_RETRY_COUNT, default 3 (1–20) with 400 ms × attempt delay. MCP uses sampling/createMessage only. Hard guard 65536 bytes, dynamic guard twice the rolling mean after four interior samples, window of five per task. Oversize retry hint. |
| Artifacts | CLI HTTP requests record Markdown under translatehistory in SUBTITLEEXTRACTSLATOR_TEMPDIR. HTTP, empty output and count errors write snapshots. DUMP_PROMPT has no active branch in the .NET implementation. Never place authorization headers in logs. |
| Coverage | TranslationBatchTests maps to sample discovery and one offline round trip per SRT using fake translated text. Additional contracts cover irregular input, context, guard, retries, authentication and transport. Live Azure tenant access is a separate integration check. |
