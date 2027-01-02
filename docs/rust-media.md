# Media compatibility inventory

Baseline source: development 76f99ea. The reference CLI 0.2.9-beta reports PascalCase JSON. File paths are kept verbatim in command output.

| Interface | Required behavior | Reference |
|---|---|---|
| probe | SRT infers a final two/three-character language suffix, otherwise und. FFprobe selects subtitle streams, keeps stream index and zero-based subtitle order separate, and tests language case-insensitively. | SubtitleOperations 25–43, 540–588 |
| subtitle-timing-check | Media plus SRT only. Use maximum end and strictly less than 600 seconds. Empty cues always fail. Report three-decimal rounded times. | SubtitleOperations 44–93 |
| extract | Byte copy for SRT, otherwise prefer exact, then English, then first. FFmpeg text extraction uses subtitle order. Video mux uses mov_text for MP4/M4V/MOV and SRT otherwise. | SubtitleOperations 416–539 |
| PGS | Export SUP. Assemble objects across segments, convert palettes, render full transparent PNGs. Preserve display times and minimum gaps. Persist manifest and timeline before OCR. Skip empty results. | PgsSupDecoder, SubtitleOperations 611–686 |
| VobSub | Validate packet size sum. Decode SD and HD, maintain alpha/colormap state. Deduplicate PNGs for OCR only. Emit one cue per complete subpicture and prevent overlaps. Verify split units against decoded FFprobe frames. Refuse partial output. | VobSubDecoder, SubtitleOperations 687–912 |
| OCR | CLI checks endpoint health first. PGS tries reasoning off, low, omitted. DVD validates numbered batches with retries. MCP uses text data URI for PGS and image blocks for DVD. | SubtitleOperations 913–1636 |
| FFmpeg | Explicit FFMPEG_BIN_DIR must contain both tools. Fall back to system locations (WinGet, Homebrew, Linux standard directories) then PATH. No shell or stdin. | RuntimeInfrastructure 20–172 |

OCR uses LLM_ENDPOINT, LLM_MODEL, LLM_RETRY_COUNT and SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM. SUBTITLEEXTRACTSLATOR_BITMAP_OCR_{ENDPOINT,MODEL,TIMEOUT_SECONDS,BATCH_SIZE} takes precedence over legacy SUBTITLEEXTRACTSLATOR_PGS_OCR_* settings when no global setting applies. SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES defaults to 60000 decoded images per track and accepts lower positive limits through 60000 for CLI and MCP. SUBTITLEEXTRACTSLATOR_TEMPDIR holds intermediate artifacts. PNG compression, job identifiers and temporary paths are not stable across implementations.

The three original VobSubDecoderTests cover parity and truncation only. Additional tests target boundary times, synthetic PGS streams, malformed packet offsets, numbered OCR responses, track selection and subprocess integration. Live OCR quality requires a separate model and representative media.

## Decoder review

The initial PGS cursor design rounded the linear pixel position up to a multiple of width at an end-of-line marker. A second marker at the same offset (an empty row) could leave the cursor unchanged. This diverged from PgsSupDecoder's explicit x/y cursor. The three fixtures in pgs::tests cover consecutive blank lines, a full row followed by a blank line and implicit wrapping before a terminator. Use cargo test media::pgs::tests to reproduce.

The .NET MCP sample request serializes a single PGS text block as an object. The initial Rust request encoded a one-element array. The media contract tests cover the PGS request object, the separate DVD image block array, and a DVD retry after an empty result. Reproduce with python3 tests/media_contract.py -k mcp.

A separate UTF-8 read in timing checks bypassed the BOM detection used for translation. Run python3 tests/media_contract.py -k bom with UTF-16LE, UTF-16BE and UTF-32LE fixture cases. All three use the same cue count and end-time assertions as a normal SRT, and exercise the same shared SRT reader as translation.

## Repeating media validation

Run `cargo test --locked media::` with ffmpeg and ffprobe installed. The mux smoke test generates a one-second silent video with the lavfi color source and MPEG-4 encoder. It adds an English SubRip stream to MKV, then adds a French track to MP4. It checks language metadata, stream ordering, mov_text conversion, and French text after re-extraction. FFmpeg builds without these codecs or the lavfi input device cannot run this fixture.

Run `cargo build --locked` and `python3 -B tests/media_contract.py` on a POSIX system. Set `SUBTITLE_TEST_CLI` to a packaged Rust apphost to exercise that executable. The suite uses disposable FFmpeg stand-ins for fault injection, real FFmpeg for timestamp checks, generated DVD and PGS packets, a local HTTP endpoint and an MCP sampling client. It never connects to a model provider. Historical CLI 0.2.9-beta predates the fragmentation, raw SUP and authorization corrections.

The Rust decoder rejects frames larger than 67,108,864 pixels before allocating an RGBA buffer. The cap protects against corrupt width and height metadata and accommodates 8K video. Codec checks use synthetic streams and public test fixtures. Live OCR accuracy and full commercial disc workflows remain unverified. The platform-specific path checks still need a run on native Windows and macOS.

With CLI progress logging disabled, failure on an invalid MKV still prints a single FFmpeg bootstrap diagnostic in the reference and quotes the media argument in the process error. The initial Rust implementation emitted only the command trace via the progress logger and joined raw arguments. Three diagnostics cases exercise explicit directory selection, multiple subprocesses within one operation, and an error path containing spaces.

## Fragmented VobSub packets

Run extraction on FFmpeg FATE's `sub/vobsub.idx` with its matching `vobsub.sub`. The reference algorithm and initial Rust port assumed a complete DVD subpicture unit in each demuxed packet. The Rust candidate rejected packet 5 of 46 before OCR. Three units occupy two packets each. For instance, packet 5 declares a 3,232-byte unit but supplies only 2,019 bytes. The next 1,213 bytes complete that unit. Its second timestamp also precedes the first by 9 ms. Sorting probe rows before slicing the unsorted dump further separates sizes from the corresponding bytes. FFprobe reports 43 decoded subtitle frames. The source files stay outside this repository.

Exercise a two-part unit with a backward timestamp, a three-part unit adjacent to a complete one, truncated tail and inconsistent boundaries, a missing or mismatched frame timestamp, and complete out-of-order packets with different lengths and content. Keep the stream's decode order until after subpicture assembly and palette application. Recheck all chronological cue indices and text bindings at output.

The Rust extractor joins fragments only if their byte lengths total the exact declared subpicture size. For these streams it verifies the decoded FFprobe frame count and each frame PTS against its constituent packets, then uses the decoder’s display times. It rejects inconsistent joins before calling OCR. Ordinary single-packet units retain packet timing. In the manifest, `PacketCount` counts demuxed packets and `DecodedImageCount` counts complete subpictures.

## Raw PGS timestamps

Probe a raw SUP and compare the display PTS against `subtitle.sup` exported by the reference stream-copy command. FFmpeg normally rebases timestamps. The Subtitle Edit multi-image sample starts at 679.846 s, but the copied stream starts the display at 0.084 s. The 3.559 s test display also became 0 s, and negative decoder lead-in moved a zero display by 67 ms. Check delayed, fractional and multiple displays with genuine FFmpeg. Preserve the original PTS for raw SUP inputs only. Multiplexed video retains the existing export path and PGS duration policy.

## Repeating the sample sweep

Use the [sample verifier](../scripts/verify_media_samples.py) with trusted local fixtures. Put a matching `.sub` beside each `.idx`. The script runs the Rust apphost, FFmpeg and FFprobe, then sends OCR and translation requests to a loopback HTTP server with a dummy key. It never downloads subtitles. Use this Bash command from the repository root.

```bash
python3 -B scripts/verify_media_samples.py --cli target/release/subtitle-extractslator \
  samples/*.srt /path/to/fixtures/*.{srt,idx,sup}
```

The Linux x64 sweep used the five repository SRTs and the following upstream test files. No third-party subtitle content is included here.

| Upstream test suite | Files |
|---|---|
| [FFmpeg FATE](https://fate-suite.ffmpeg.org/sub/) | `vobsub.idx`, `vobsub.sub`, `pgs_sub.sup` |
| [subtitles-rs](https://github.com/emk/subtitles-rs/tree/5d02b526f1a7f49cdd4190e32c024247da107d42/fixtures) | `tiny.srt` and the `example`, `tiny`, `tiny-split` IDX/SUB pairs |
| [srt](https://github.com/cdown/srt/tree/ff96458d16e8e9f28315687fbed2bb23b013c6b0/srt_tools/tests/files) | `ascii.srt` |
| [Subtitle Edit](https://github.com/SubtitleEdit/subtitleedit/tree/1fc7120ba5c6478b70947afb970fccc6180ed76a/tests) | `seconv/Fixtures/test.srt`, `seconv/Fixtures/test2.srt`, `libse/Files/sample_BDSUP_multi_image.sup` |
| [PGS-Subtitle-Parser](https://github.com/C0bra5/PGS-Subtitle-Parser/tree/fdb4db2018be33f343177dee571f8579669b47ab) | `tests/simple.sup`, `sample/sup1.sup`, `sample/sup2.sup` |

The verifier checks the model path, port and Bearer header, SRT copy bytes, visible frame counts, cue indices, times, ordering and image-to-text associations using deterministic markers. FFprobe rounds timestamps to microseconds and SRT truncates to milliseconds, so the bitmap checks allow one millisecond plus a microsecond of rounding. SRT-to-SRT timing must match exactly. This verifies routing and structure only. The simulated model produces no real transcription or translation.

## Explicit PGS clear events

Read the visible and zero-rectangle frames of `sup1.sup` or `sup2.sup` with FFprobe. Keeping only the first and last display/clear pairs produces a visible start at 0 s, a clear at 2 s and the next display at 8.024 s. The original C# decoder and the initial Rust decoder discarded the empty composition and kept the first subtitle on screen until 8.024 s. The sample verifier dropped the same evidence.

A complete presentation with zero objects ends the active cue at the first later clear. A subsequent display must not extend that cue. Verify a long gap, an explicit final duration and repeated clears including an initial empty screen. Retain the old duration rules if there is no usable clear. Compare SRT ends to FFprobe's clear frames separately from the count of visible images.

## DVD batch validation and retry diagnostics

With two HTTP attempts available, return a numbered block containing only whitespace, then valid text. The reference and initial Rust code checked numbering inside the loop but detected empty text only during timeline assembly. Validate the chosen blocks before accepting a response. Retry the batch within the configured budget, preserve duplicate image fan-out and leave the destination untouched on failure. Cover recovery, exhaustion with a pre-existing SRT, and a mixed batch with one missing text.

If an HTTP failure precedes invalid numbering, the final message previously retained the older transport error because only the correction hint was updated. Track the last validation failure as well. Exercise HTTP failure followed by no markers, incomplete numbering, or blank text. Keep first-block precedence for duplicate image numbers. The DVD CLI prompt does not reserve the literal text `(empty)`. Only the MCP DVD sampling prompt assigns it special meaning.

### Invisible OCR replies

Supply a DVD numbered block or a sampled DVD or PGS response containing only zero-width spaces, joiners or byte order marks. Ordinary trimming left these characters in place. Three invisible lines also displaced the next visible line at the display limit. Treat whitespace, U+200B, U+200C, U+200D and U+FEFF alone as blank before limiting output to three lines. Preserve joiners within visible text. Test DVD HTTP recovery and MCP exhaustion, PGS empty and mixed frames, and a visible fourth line. Keep the existing PGS skip policy and DVD retry budget.

### Multiple objects with forced or cropped PCS records

Compose a PGS image with two objects and change only the flags on the first placement. Both the historical decoder and the first Rust implementation used the forced flag (0x40) to skip the optional eight crop bytes. This lost the second object or reinterpreted the crop coordinates as another placement. FFmpeg's default overlay retained both full objects on the same fixtures.

Read the extension only when 0x80 is set on the placement. Continue drawing all objects at their base positions. Preserve a complete base placement with a truncated extension and stop at an incomplete record. Check the complete pixel row for forced, cropped and combined flags against a plain placement, including a crop offset that could otherwise redraw the first object. ODS fragment flags and display timing are independent.

### PGS extraction could succeed with only the beginning of a track

On the published 0.2.14 apphost, extract a synthetic 161-image SUP by CLI or a 1201-image SUP through MCP sampling and return visible text for every request. Both paths successfully wrote only 160 cues. With `SUBTITLEEXTRACTSLATOR_PGS_OCR_MAX_CUES=5000`, a 2001-image CLI input and a 5001-image MCP input both yielded only 2000 cues. In all cases the manifest and decoded timeline contained the full input.

The shared Rust PGS selector inherited a default of 160 and clamped positive overrides to 2000 before either transport ran OCR. A successful SRT write therefore did not establish coverage. Raise both the default and maximum to 60000. Test the former boundaries, the new ceiling, invalid input and deliberate lower limits. Preserve PGS empty-result handling and the separate DVD path.
