# Media compatibility inventory

Baseline source: development 76f99ea. The reference CLI 0.2.9-beta reports PascalCase JSON. File paths are kept verbatim in command output.

| Interface | Required behavior | Reference |
|---|---|---|
| probe | SRT infers a final two/three-character language suffix, otherwise und. FFprobe selects subtitle streams, keeps stream index and zero-based subtitle order separate, and tests language case-insensitively. | SubtitleOperations 25–43, 540–588 |
| subtitle-timing-check | Media plus SRT only. Use maximum end and strictly less than 600 seconds. Empty cues always fail. Report three-decimal rounded times. | SubtitleOperations 44–93 |
| extract | Byte copy for SRT, otherwise prefer exact, then English, then first. FFmpeg text extraction uses subtitle order. Video mux uses mov_text for MP4/M4V/MOV and SRT otherwise. | SubtitleOperations 416–539 |
| PGS | Export SUP. Assemble objects across segments, convert palettes, render full transparent PNGs. Preserve display times and minimum gaps. Persist manifest and timeline before OCR. Skip empty results. | PgsSupDecoder, SubtitleOperations 611–686 |
| VobSub | Validate packet size sum. Decode SD and HD, maintain alpha/colormap state. Deduplicate PNGs for OCR only. Emit one cue per packet and prevent overlaps. Refuse partial output. | VobSubDecoder, SubtitleOperations 687–912 |
| OCR | CLI checks endpoint health first. PGS tries reasoning off, low, omitted. DVD validates numbered batches with retries. MCP uses text data URI for PGS and image blocks for DVD. | SubtitleOperations 913–1636 |
| FFmpeg | Explicit FFMPEG_BIN_DIR must contain both tools. Fall back to system locations (WinGet, Homebrew, Linux standard directories) then PATH. No shell or stdin. | RuntimeInfrastructure 20–172 |

OCR uses LLM_ENDPOINT, LLM_MODEL, LLM_RETRY_COUNT and SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM. SUBTITLEEXTRACTSLATOR_BITMAP_OCR_{ENDPOINT,MODEL,TIMEOUT_SECONDS,BATCH_SIZE} takes precedence over legacy SUBTITLEEXTRACTSLATOR_PGS_OCR_* settings when no global setting applies. SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES defaults to 160. SUBTITLEEXTRACTSLATOR_TEMPDIR holds intermediate artifacts. PNG compression, job identifiers and temporary paths are not stable across implementations.

The three original VobSubDecoderTests cover parity and truncation only. Additional tests target boundary times, synthetic PGS streams, malformed packet offsets, numbered OCR responses, track selection and subprocess integration. Live OCR quality requires a separate model and representative media.
