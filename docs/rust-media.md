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

## Decoder review

The initial PGS cursor design rounded the linear pixel position up to a multiple of width at an end-of-line marker. A second marker at the same offset (an empty row) could leave the cursor unchanged. This diverged from PgsSupDecoder's explicit x/y cursor. The three fixtures in pgs::tests cover consecutive blank lines, a full row followed by a blank line and implicit wrapping before a terminator. Use cargo test media::pgs::tests to reproduce.

The .NET MCP sample request serializes a single PGS text block as an object. The initial Rust request encoded a one-element array. The media contract tests cover the PGS request object, the separate DVD image block array, and a DVD retry after an empty result. Reproduce with python3 tests/media_contract.py -k mcp.

A separate UTF-8 read in timing checks bypassed the BOM detection used for translation. Run python3 tests/media_contract.py -k bom with UTF-16LE, UTF-16BE and UTF-32LE fixture cases. All three use the same cue count and end-time assertions as a normal SRT, and exercise the same shared SRT reader as translation.

## Repeating media validation

Run `cargo test --locked media::` with ffmpeg and ffprobe installed. The mux smoke test generates a one-second silent video with the lavfi color source and MPEG-4 encoder. It adds an English SubRip stream to MKV, then adds a French track to MP4. It checks language metadata, stream ordering, mov_text conversion, and French text after re-extraction. FFmpeg builds without these codecs or the lavfi input device cannot run this fixture.

Run `cargo build --locked` and `python3 -B tests/media_contract.py` on a POSIX system. Set SUBTITLE_TEST_CLI to the full path of the reference NativeAOT binary or a packaged Rust apphost to compare the same assertions. The script creates disposable FFmpeg stand-ins, generated DVD and PGS packets, a local HTTP endpoint and an MCP sampling client. It never connects to a model provider. The reference package for this comparison is SubtitleExtractslator.Cli.linux-x64 0.2.9-beta.

The Rust decoder rejects frames larger than 67,108,864 pixels before allocating an RGBA buffer. The cap protects against corrupt width and height metadata and accommodates 8K video. Codec checks use synthetic streams. No live OCR output quality or commercial disc formats were verified. The platform-specific path checks still need a run on native Windows and macOS.

With CLI progress logging disabled, failure on an invalid MKV still prints a single FFmpeg bootstrap diagnostic in the reference and quotes the media argument in the process error. The initial Rust implementation emitted only the command trace via the progress logger and joined raw arguments. Three diagnostics cases exercise explicit directory selection, multiple subprocesses within one operation, and an error path containing spaces.
