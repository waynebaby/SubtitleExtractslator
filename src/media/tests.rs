use super::*;
use tempfile::tempdir;

// Minimal 64x8 DVD subpicture fixture, equivalent to BuildSubunitPacket.
// Each field repeats a single row, encoded in the MSB-first nibble format.
fn packet(top: &[u8], bottom: &[u8]) -> Vec<u8> {
    let cmd = 4 + 4 * (top.len() + bottom.len());
    let mut bytes = vec![0, (cmd + 23) as u8, 0, cmd as u8];
    bytes.extend(top.repeat(4));
    bytes.extend(bottom.repeat(4));
    bytes.extend_from_slice(&[
        0,
        0,
        0,
        cmd as u8,
        3,
        0x32,
        0x10,
        4,
        0xff,
        0xff,
        5,
        0,
        0,
        63,
        0,
        0,
        7,
        6,
        0,
        4,
        0,
        (4 + 4 * top.len()) as u8,
        0xff,
    ]);
    bytes
}
const BLACK: [u8; 2] = [0x0f, 0xc4]; // 63+1 background pixels
const INK: [u8; 4] = [0x20, 0x04, 0x30, 0xa0]; // 8 black, 16 white, 40 black

#[test]
fn synthetic_packet_reconstructs_interlaced_fields() {
    let image = vobsub::Decoder::default()
        .decode(&packet(&BLACK, &INK))
        .unwrap();
    assert_eq!((image.width, image.height), (64, 8));
    for row in image.pixels.as_chunks::<128>().0 {
        assert_eq!(row[32], [0, 0, 0, 255]);
        assert_eq!(row[64 + 12], [254, 254, 254, 255]);
        assert_eq!(row[64 + 2], [0, 0, 0, 255]);
    }
}
#[test]
fn two_field_patterns_have_distinct_parity() {
    let p = packet(&[0x04, 0x30, 0xc0], &[0x0c, 0x00, 0x43]);
    let image = vobsub::Decoder::default().decode(&p).unwrap();
    for row in image.pixels.as_chunks::<128>().0 {
        assert_eq!(row[4], [254, 254, 254, 255]);
        assert_eq!(row[56], [0, 0, 0, 255]);
        assert_eq!(row[64 + 4], [0, 0, 0, 255]);
        assert_eq!(row[64 + 56], [254, 254, 254, 255]);
    }
}
#[test]
fn truncated_packet_returns_none() {
    let p = packet(&BLACK, &BLACK);
    assert!(vobsub::Decoder::default()
        .decode(&p[..p.len() / 2])
        .is_none());
}
#[test]
fn invalid_offset_and_overwide_run_are_rejected() {
    let mut p = packet(&BLACK, &BLACK);
    let i = p.len() - 3;
    p[i] = 255;
    assert!(vobsub::Decoder::default().decode(&p).is_none());
    assert!(vobsub::Decoder::default()
        .decode(&packet(&[1, 4], &BLACK))
        .is_none());
}
#[test]
fn fill_to_end_of_row() {
    let image = vobsub::Decoder::default()
        .decode(&packet(&[0, 3], &[0, 0]))
        .unwrap();
    assert_eq!(image.pixels[63], [254, 254, 254, 255]);
    assert_eq!(image.pixels[127], [0, 0, 0, 255]);
}
fn segment(data: &mut Vec<u8>, pts: u32, kind: u8, body: &[u8]) {
    data.extend_from_slice(b"PG");
    data.extend_from_slice(&pts.to_be_bytes());
    data.extend_from_slice(&[0, 0, 0, 0, kind]);
    data.extend_from_slice(&(body.len() as u16).to_be_bytes());
    data.extend_from_slice(body);
}
#[test]
fn pgs_reassembles_objects_and_applies_end_rules() {
    let dir = tempdir().unwrap();
    let mut data = Vec::new();
    segment(&mut data, 0, 0x14, &[0, 0, 1, 255, 128, 128, 255]);
    segment(
        &mut data,
        0,
        0x15,
        &[0, 0, 0, 0x80, 0, 0, 9, 0, 2, 0, 1, 0, 0x82],
    );
    segment(&mut data, 0, 0x15, &[0, 0, 0, 0x40, 1, 0, 0]);
    for pts in [90000, 99000, 99000, 180000] {
        segment(
            &mut data,
            pts,
            0x16,
            &[0, 2, 0, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],
        );
        segment(&mut data, pts, 0x80, &[]);
    }
    let frames = pgs::decode(&data, dir.path()).unwrap();
    assert_eq!(frames.len(), 4);
    assert_eq!(
        frames.iter().map(|f| f.end).collect::<Vec<_>>(),
        [13000000, 15000000, 20000000, 40000000]
    );
    assert!(fs::read(&frames[0].path).unwrap().starts_with(b"\x89PNG"));
    data[0] = 0;
    assert!(pgs::decode(&data, dir.path()).is_err());
}
#[test]
fn probe_srt_and_copy_bytes() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("some film.ENG.SRT");
    fs::write(&path, b"\xef\xbb\xbfTest\r\n").unwrap();
    let input = path.to_str().unwrap();
    let result = probe(input, "Eng").unwrap();
    assert_eq!(result["HasTargetLanguage"], true);
    assert_eq!(result["Tracks"][0]["Language"], "eng");
    assert_eq!(infer("en.srt"), "und");
    assert_eq!(infer("video.hant.srt"), "und");
    let out = dir.path().join("out.srt");
    let result = extract(input, out.to_str().unwrap(), "fr").unwrap();
    assert_eq!(result["Strategy"], "copied-input-srt");
    assert_eq!(fs::read(out).unwrap(), fs::read(input).unwrap());
    assert!(extract(input, input, "en").is_err());
    assert!(timing(input, input).is_err());
}
#[test]
fn tracks_prefer_exact_then_english_then_first() {
    let list = read_tracks(
        &json!({"streams":[{"index":5,"tags":{"language":"fr"}},{"tags":{"language":"ENG"}},{"tags":{"language":"es"}}]}),
    );
    assert_eq!(select(&list, "ES").unwrap().subtitle_order, 2);
    assert_eq!(select(&list, "de").unwrap().subtitle_order, 1);
    assert_eq!(select(&list[..1], "de").unwrap().stream_index, 5);
    assert!(select(&[], "en").is_err());
}
#[test]
fn timing_strictly_under_ten_minutes() {
    for (duration, ok) in [(609.999, true), (610., false), (610.001, false)] {
        let result = timing_report("a", "b", duration, &[10000, 9000]);
        assert_eq!(result["IsWithinThreshold"], ok);
        assert_eq!(result["SubtitleLastCueSeconds"], 10.);
    }
    assert_eq!(
        timing_report("a", "b", 10., &[])["Verdict"],
        "subtitle_has_no_cues"
    );
}
#[test]
fn ocr_index_validation() {
    assert_eq!(
        ocr::numbered("[2]\ntwo\n[1]one\n[2]dropped", 2).unwrap(),
        ["one", "two"]
    );
    assert!(ocr::numbered("plain text", 1).is_err());
    assert!(ocr::numbered("[1]one\n[3]extra", 2).is_err());
}
#[test]
fn packet_durations_and_timeline() {
    let packets = packet_rows("N/A,1,40\n2.50,N/A,3\n-0.1,4,14\n");
    assert_eq!(packets[0].size, 3);
    let rows = bitmap::display_order(&packets)
        .into_iter()
        .map(|i| &packets[i])
        .collect::<Vec<_>>();
    assert_eq!(rows.len(), 2);
    assert_eq!(rows[0].start, 0);
    assert_eq!(rows[1].duration, 0);
    assert_eq!(rows[0].size, 14);
    assert_eq!(rows[0].end(Some(rows[1].start)), 25000000);
    assert_eq!(rows[1].end(None), 45000000);
    assert_eq!(format_time(25000000), "00:00:02.5000000");
}

#[test]
fn hd_subpicture_uses_wide_offsets_and_bt601() {
    // 32-bit offsets, two 2-pixel rows. 10xx0000 => two pixels in color xx.
    let mut packet = vec![
        0, 0, 0, 0, 0, 0, 0, 0, 0, 12, 0x90, 0xa0, 0, 0, 0, 0, 0, 12, 0x83,
    ];
    let mut palette = [0; 768];
    palette[3..9].copy_from_slice(&[235, 128, 128, 16, 128, 128]);
    packet.extend(palette);
    packet.push(0x84);
    packet.extend([0; 256]);
    packet.extend([0x85, 0, 0, 1, 0, 0, 1, 0x86, 0, 0, 0, 10, 0, 0, 0, 11, 255]);
    let n = packet.len() as u32;
    packet[2..6].copy_from_slice(&n.to_be_bytes());
    let image = vobsub::Decoder::default().decode(&packet).unwrap();
    assert_eq!(
        image.pixels,
        [
            [255, 255, 255, 255],
            [255, 255, 255, 255],
            [0, 0, 0, 255],
            [0, 0, 0, 255]
        ]
    );
}

#[test]
fn subpicture_palette_state_survives_between_packets() {
    let mut decoder = vobsub::Decoder::default();
    let mut p = packet(&INK, &BLACK);
    let first = decoder.decode(&p).unwrap();
    let i = p[3] as usize + 4;
    // Replace the color/alpha commands with no-ops.
    p[i..i + 6].fill(0);
    assert_eq!(decoder.decode(&p).unwrap().pixels, first.pixels);
    assert_ne!(
        vobsub::Decoder::default().decode(&p).unwrap().pixels,
        first.pixels
    );
}

#[test]
fn real_mux_appends_subtitle_and_preserves_existing_stream() {
    let dir = tempdir().unwrap();
    let path = |name: &str| dir.path().join(name).to_str().unwrap().to_owned();
    let media = path("source video.mp4");
    let srt = path("source notes.srt");
    let with_english = path("english.mkv");
    let with_both = path("both.mp4");
    fs::write(&srt, "1\n00:00:00,100 --> 00:00:00,900\nTest\n").unwrap();
    run(
        "ffmpeg",
        &[
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:size=64x64:rate=5:duration=1",
            "-c:v",
            "mpeg4",
            &media,
        ],
    )
    .unwrap();
    assert_eq!(
        mux(&media, &srt, &with_english, " ENG ").unwrap(),
        with_english
    );
    let list = tracks(&with_english).unwrap();
    assert_eq!(list.len(), 1);
    assert_eq!(list[0].codec_name, "subrip");
    assert_eq!(list[0].language, "eng");
    assert_eq!(list[0].title, "AI eng subtitle");
    fs::write(&srt, "1\n00:00:00,100 --> 00:00:00,900\nBonjour\n").unwrap();
    mux(&with_english, &srt, &with_both, "fra").unwrap();
    let list = tracks(&with_both).unwrap();
    assert_eq!(list.len(), 2);
    assert_eq!(list[0].language, "eng");
    assert_eq!(list[1].language, "fra");
    assert!(list.iter().all(|t| t.codec_name == "mov_text"));
    let out = path("recovered.srt");
    let info = extract(&with_both, &out, "fra").unwrap();
    assert_eq!(info["SelectedLanguage"], "fra");
    let text = fs::read_to_string(out).unwrap();
    assert!(text.contains("Bonjour"));
    assert!(!text.contains("Test"));
}

fn display_ends(events: &[(u32, bool)]) -> Vec<i64> {
    let dir = tempdir().unwrap();
    let mut data = Vec::new();
    segment(&mut data, 0, 0x14, &[0, 0, 1, 255, 128, 128, 255]);
    segment(
        &mut data,
        0,
        0x15,
        &[0, 0, 0, 0xc0, 0, 0, 9, 0, 2, 0, 1, 0, 0x82, 1, 0, 0],
    );
    for &(ms, visible) in events {
        let mut pcs = vec![0, 2, 0, 1, 0, 0, 0, 0, 0, 0, visible as u8];
        if visible {
            pcs.extend_from_slice(&[0; 8]);
        }
        segment(&mut data, ms * 90, 0x16, &pcs);
        segment(&mut data, ms * 90, 0x80, &[]);
    }
    pgs::decode(&data, dir.path())
        .unwrap()
        .into_iter()
        .map(|f| f.end / 10_000)
        .collect()
}

#[test]
fn pgs_clear_keeps_the_gap_before_the_next_display() {
    assert_eq!(
        display_ends(&[(0, true), (2000, false), (8024, true)]),
        [2000, 10024]
    );
}

#[test]
fn pgs_final_clear_can_extend_past_default_duration() {
    assert_eq!(display_ends(&[(300, true), (7047, false)]), [7047]);
}

#[test]
fn pgs_initial_and_repeated_clears_do_not_create_or_extend_cues() {
    assert_eq!(
        display_ends(&[
            (0, false),
            (1000, true),
            (1100, false),
            (1200, false),
            (1500, true)
        ]),
        [1100, 3500]
    );
}
