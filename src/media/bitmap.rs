use super::{ocr, pgs, run, vobsub, Track};
use crate::{
    temp_root,
    translation::{serialize, Cue},
};
use anyhow::{anyhow, ensure, Result};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fs,
    io::BufWriter,
    path::{Path, PathBuf},
};
use time::{macros::format_description, OffsetDateTime};

// Match TimeSpan precision in the diagnostic timeline. Truncate only for SRT.
pub(super) const TICKS: i64 = 10_000_000;
pub(super) struct Frame {
    pub path: PathBuf,
    pub start: i64,
    pub end: i64,
}

pub(super) fn pixel_count(w: usize, h: usize) -> Result<usize> {
    let count = w
        .checked_mul(h)
        .filter(|n| *n <= 8192 * 8192)
        .ok_or_else(|| anyhow!("Invalid subtitle bitmap size: {w}x{h}"))?;
    Ok(count)
}

pub(super) struct Bitmap {
    pub width: usize,
    pub height: usize,
    pub pixels: Vec<[u8; 4]>,
}

impl Bitmap {
    pub fn new(width: usize, height: usize) -> Result<Self> {
        Ok(Self {
            width,
            height,
            pixels: vec![[0; 4]; pixel_count(width, height)?],
        })
    }
    pub fn save(&self, path: &Path) -> Result<()> {
        let mut encoder = png::Encoder::new(
            BufWriter::new(fs::File::create(path)?),
            self.width as u32,
            self.height as u32,
        );
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        let mut writer = encoder.write_header()?;
        writer.write_image_data(self.pixels.as_flattened())?;
        writer.finish()?;
        Ok(())
    }
}

pub(super) struct Packet {
    pub start: i64,
    pub duration: i64,
    pub size: usize,
}
impl Packet {
    pub fn end(&self, next: Option<i64>) -> i64 {
        let end = if self.duration > 0 {
            self.start.saturating_add(self.duration)
        } else {
            next.unwrap_or(self.start.saturating_add(2 * TICKS))
        };
        next.unwrap_or(end).min(end).max(self.start)
    }
}

fn ticks(s: &str) -> Option<i64> {
    s.trim()
        .parse::<f64>()
        .ok()
        .filter(|n| n.is_finite())
        .map(|n| (n.max(0.) * TICKS as f64) as i64)
}

// The FFmpeg packet dump is in demux order, including palette updates and
// fragments. Reordering these rows before decoding corrupts byte boundaries.
pub(super) fn packet_rows(csv: &str) -> Vec<Packet> {
    csv.lines()
        .filter_map(|line| {
            let mut parts = line.split(',');
            Some(Packet {
                start: ticks(parts.next()?)?,
                duration: parts.next().and_then(ticks).unwrap_or_default(),
                size: parts
                    .next()
                    .and_then(|s| s.trim().parse::<i32>().ok())
                    .unwrap_or_default()
                    .max(0) as usize,
            })
        })
        .collect()
}

pub(super) fn display_order(packets: &[Packet]) -> Vec<usize> {
    let mut order: Vec<_> = (0..packets.len()).collect();
    order.sort_by_key(|&i| packets[i].start);
    order
}

// One DVD subpicture can span several demuxed packets. Accept a join only
// when the encoded length ends exactly on a packet boundary. Never guess a
// split inside a packet, or recover an incomplete frame by dropping bytes.
fn subpictures(
    packets: Vec<Packet>,
    data: &[u8],
    input: &str,
    order: usize,
) -> Result<Vec<Packet>> {
    let mut groups = Vec::new();
    let mut offset = 0;
    let mut i = 0;
    while i < packets.len() {
        let first = i;
        let mut size = packets[i].size;
        let declared = vobsub::declared_size(&data[offset..])
            .ok_or_else(|| anyhow!("Truncated VOBSub fragment header at packet {}", i + 1))?;
        i += 1;
        if declared > size {
            while i < packets.len() && size < declared {
                size += packets[i].size;
                i += 1;
            }
            ensure!(
                size == declared,
                "VOBSub fragments do not match declared size at packet {}.",
                first + 1
            );
        }
        groups.push((first..i, size));
        offset += size;
    }
    if groups.len() == packets.len() {
        return Ok(packets);
    }

    // For a fragmented unit only the decoder can tell which packet PTS
    // applies. Require FFprobe to corroborate each whole display unit.
    let text = run(
        "ffprobe",
        &[
            "-v",
            "error",
            "-select_streams",
            &format!("s:{order}"),
            "-show_frames",
            "-show_entries",
            "subtitle=pts_time,start_display_time,end_display_time",
            "-of",
            "json",
            input,
        ],
    )?;
    let probe: Value = serde_json::from_str(&text)?;
    let frames = probe["frames"]
        .as_array()
        .ok_or_else(|| anyhow!("Missing VOBSub frame timeline."))?;
    ensure!(
        frames.len() == groups.len(),
        "VOBSub frame count mismatch. expected={} actual={}",
        groups.len(),
        frames.len()
    );
    let mut result = Vec::with_capacity(groups.len());
    for ((range, size), frame) in groups.into_iter().zip(frames) {
        let pts = frame["pts_time"]
            .as_str()
            .and_then(ticks)
            .ok_or_else(|| anyhow!("Missing VOBSub frame PTS."))?;
        ensure!(
            packets[range].iter().any(|p| p.start == pts),
            "VOBSub frame PTS does not match packet timeline."
        );
        let start = frame["start_display_time"].as_u64().unwrap_or(0);
        let end = frame["end_display_time"].as_u64().unwrap_or(0);
        ensure!(
            start < u32::MAX as u64 && end <= u32::MAX as u64,
            "Invalid VOBSub frame duration."
        );
        let duration = if end == u32::MAX as u64 {
            0
        } else {
            end.saturating_sub(start)
        };
        result.push(Packet {
            start: pts.saturating_add(start as i64 * 10000),
            duration: duration as i64 * 10000,
            size,
        });
    }
    Ok(result)
}

pub(super) fn format_time(ticks: i64) -> String {
    let secs = ticks / TICKS;
    let mut result = String::new();
    if secs >= 86400 {
        result.push_str(&format!("{}.", secs / 86400))
    }
    result.push_str(&format!(
        "{:02}:{:02}:{:02}",
        secs / 3600 % 24,
        secs / 60 % 60,
        secs % 60
    ));
    if ticks % TICKS != 0 {
        result.push_str(&format!(".{:07}", ticks % TICKS))
    }
    result
}

fn write_meta(path: &Path, data: &Value) -> Result<()> {
    fs::write(
        path,
        format!("\u{feff}{}", serde_json::to_string_pretty(data)?),
    )?;
    Ok(())
}

fn timeline(path: &Path, frames: &[Frame]) -> Result<()> {
    let items = frames
        .iter()
        .enumerate()
        .map(|(i, f)| {
            json!({
                "Index":i+1,"ImagePath":f.path,"Start":format_time(f.start),"End":format_time(f.end)
            })
        })
        .collect();
    write_meta(path, &Value::Array(items))
}

struct Job<'a> {
    input: &'a str,
    order: usize,
    dir: &'a Path,
    manifest: Value,
}
impl Job<'_> {
    fn pgs(&mut self) -> Result<Vec<Cue>> {
        let png = self.dir.join("png");
        fs::create_dir_all(&png)?;
        let sup = self.dir.join("subtitle.sup");
        // A standalone SUP already carries its display times on the media
        // timeline. FFmpeg's default rebasing drops its initial delay.
        let raw = Path::new(self.input)
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("sup"));
        let stream = format!("0:s:{}", self.order);
        let output = sup.to_string_lossy();
        let mut args = vec!["-nostdin", "-y"];
        if raw {
            args.push("-copyts");
        }
        args.extend(["-i", self.input, "-map", &stream, "-c:s", "copy"]);
        if raw {
            args.extend(["-avoid_negative_ts", "disabled"]);
        }
        args.push(&output);
        run("ffmpeg", &args)?;
        let frames = pgs::decode(&fs::read(&sup)?, &png)?;
        timeline(&self.dir.join("timeline.json"), &frames)?;
        self.manifest["SupPath"] = json!(sup);
        self.manifest["PngDirectory"] = json!(png);
        self.manifest["ImageCount"] = json!(frames.len());
        self.manifest["CueCount"] = json!(frames.len());
        write_meta(&self.dir.join("manifest.json"), &self.manifest)?;
        let settings = ocr::Settings::new(None)?;
        let texts = settings.pgs(&frames)?;
        let mut cues = Vec::new();
        for (frame, text) in frames.iter().zip(texts) {
            let lines = ocr::lines(&text);
            if !lines.is_empty() {
                cues.push(Cue {
                    index: cues.len() as i32 + 1,
                    start: frame.start / 10000,
                    end: frame.end / 10000,
                    lines,
                });
            }
        }
        ensure!(
            !cues.is_empty(),
            "PGS extraction completed but OCR produced no subtitle cues. Artifacts: {}",
            self.dir.display()
        );
        Ok(cues)
    }

    fn dvd(&mut self, retry: Option<i32>) -> Result<Vec<Cue>> {
        let folder = self.dir.join("frames");
        fs::create_dir_all(&folder)?;
        let csv = run(
            "ffprobe",
            &[
                "-v",
                "error",
                "-select_streams",
                &format!("s:{}", self.order),
                "-show_entries",
                "packet=pts_time,duration_time,size",
                "-of",
                "csv=p=0",
                self.input,
            ],
        )?;
        let packets = packet_rows(&csv);
        ensure!(
            !packets.is_empty(),
            "VOBSub extraction found no subtitle packets on stream order {}. Artifacts: {}",
            self.order,
            self.dir.display()
        );
        let dump = self.dir.join("subunits.bin");
        run(
            "ffmpeg",
            &[
                "-nostdin",
                "-hide_banner",
                "-y",
                "-i",
                self.input,
                "-map",
                &format!("0:s:{}", self.order),
                "-c",
                "copy",
                "-f",
                "data",
                &dump.to_string_lossy(),
            ],
        )?;
        let data = fs::read(&dump)?;
        let expected: usize = packets.iter().map(|p| p.size).sum();
        ensure!(
            data.len() == expected,
            "VOBSub subunit dump size mismatch. expected={expected} actual={}. Artifacts: {}",
            data.len(),
            self.dir.display()
        );
        let packet_count = packets.len();
        let packets = subpictures(packets, &data, self.input, self.order)?;
        let mut decoder = vobsub::Decoder::default();
        let mut pos = 0;
        let mut paths = Vec::new();
        let mut unique = Vec::new();
        let mut ids = HashMap::new();
        let mut mapping = Vec::new();
        for (i, packet) in packets.iter().enumerate() {
            let image =
                decoder
                    .decode(&data[pos..pos + packet.size])
                    .ok_or_else(|| {
                        anyhow!(
                    "VOBSub subunit {}/{} failed to decode to a bitmap. Refusing to write a \
                     misaligned or incomplete SRT. Evidence artifacts: {}",
                    i+1, packets.len(), self.dir.display()
                )
                    })?;
            pos += packet.size;
            let path = folder.join(format!("f{:05}.png", i + 1));
            image.save(&path)?;
            let hash = Sha256::digest(fs::read(&path)?);
            mapping.push(*ids.entry(hash).or_insert_with(|| {
                unique.push(path.clone());
                unique.len() - 1
            }));
            paths.push(path);
        }
        let order = display_order(&packets);
        let frames: Vec<_> = order
            .iter()
            .map(|&i| Frame {
                path: paths[i].clone(),
                start: packets[i].start,
                end: packets[i].start.saturating_add(packets[i].duration),
            })
            .collect();
        timeline(&self.dir.join("timeline.json"), &frames)?;
        let texts = ocr::Settings::new(retry)?.dvd(&unique)?;
        let mut cues = Vec::new();
        for (i, &source) in order.iter().enumerate() {
            let packet = &packets[source];
            let lines = ocr::lines(&texts[mapping[source]]);
            ensure!(
                !lines.is_empty(),
                "VOBSub OCR produced empty text for packet {}/{} (frame {}). Refusing to write a \
                 misaligned or incomplete SRT. Evidence artifacts: {}",
                i + 1,
                packets.len(),
                frames[i].path.display(),
                self.dir.display()
            );
            cues.push(Cue {
                index: i as i32 + 1,
                start: packet.start / 10000,
                end: packet.end(order.get(i + 1).map(|&next| packets[next].start)) / 10000,
                lines,
            });
        }
        self.manifest["FramesDirectory"] = json!(folder);
        self.manifest["PacketCount"] = json!(packet_count);
        self.manifest["DecodedImageCount"] = json!(packets.len());
        self.manifest["UniqueImageCount"] = json!(unique.len());
        write_meta(&self.dir.join("manifest.json"), &self.manifest)?;
        Ok(cues)
    }
}

pub(super) fn extract(
    input: &str,
    output: &str,
    prefer: &str,
    track: &Track,
    retry: Option<i32>,
) -> Result<(&'static str, PathBuf)> {
    let dvd = track.codec_name.eq_ignore_ascii_case("dvd_subtitle");
    let root = temp_root().join(if dvd { "vobsub" } else { "pgs" });
    fs::create_dir_all(&root)?;
    let stem = Path::new(input)
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy();
    let when = OffsetDateTime::now_utc().format(format_description!(
        "[year][month][day]_[hour][minute][second]"
    ))?;
    let dir = tempfile::Builder::new()
        .prefix(&format!("{stem}.{when}."))
        .rand_bytes(32)
        .tempdir_in(root)?
        .keep();
    let manifest = json!({
        "Input":input,"Output":output,"SelectedLanguage":track.language,"PreferredLanguage":prefer,
        "SubtitleOrder":track.subtitle_order,"CodecName":track.codec_name,"TimelinePath":dir.join("timeline.json")
    });
    let mut job = Job {
        input,
        order: track.subtitle_order,
        dir: &dir,
        manifest,
    };
    let (strategy, cues) = if dvd {
        ("vobsub-decode-png-timeline-ocr", job.dvd(retry)?)
    } else {
        ("pgs-extract-png-timeline-ocr", job.pgs()?)
    };
    fs::write(output, format!("\u{feff}{}", serialize(&cues)))?;
    Ok((strategy, dir))
}
