//! Blu-ray Presentation Graphics Stream decoder for ffmpeg's SUP output.
use super::{Bitmap, Frame, TICKS};
use anyhow::{ensure, Result};
use std::{collections::HashMap, path::Path};

type Palette = [[u8; 4]; 256];

#[derive(Default)]
struct Stream {
    palettes: HashMap<u8, Palette>,
    fragments: HashMap<usize, Object>,
    complete: HashMap<usize, Object>,
}
struct Object {
    width: usize,
    height: usize,
    data: Vec<u8>,
}

fn word(data: &[u8]) -> usize {
    u16::from_be_bytes([data[0], data[1]]) as usize
}

pub(super) fn decode(mut data: &[u8], dir: &Path) -> Result<Vec<Frame>> {
    let mut stream = Stream::default();
    let mut composition = None;
    let mut frames: Vec<Frame> = Vec::new();
    let mut active: Option<usize> = None;
    while data.len() >= 13 {
        ensure!(
            data.starts_with(b"PG"),
            "Invalid SUP stream: missing PG segment header."
        );
        let len = word(&data[11..]);
        let Some(payload) = data.get(13..13 + len) else {
            break;
        };
        match data[10] {
            0x14 if len >= 2 => {
                let mut table = [[0; 4]; 256];
                for entry in payload[2..].as_chunks::<5>().0 {
                    let y = entry[1] as f32;
                    let cr = entry[2] as f32 - 128.;
                    let cb = entry[3] as f32 - 128.;
                    table[entry[0] as usize] = [
                        (y + 1.402 * cr) as u8,
                        (y - 0.344136 * cb - 0.714136 * cr) as u8,
                        (y + 1.772 * cb) as u8,
                        entry[4],
                    ];
                }
                stream.palettes.insert(payload[0], table);
            }
            0x15 if len >= 4 => stream.object(payload),
            0x16 => {
                let pts = u32::from_be_bytes(data[2..6].try_into()?) as i64;
                composition = (len >= 11).then_some((payload, pts * TICKS / 90000));
            }
            0x80 => {
                if let Some((display, start)) = composition.take() {
                    // A zero-object PCS clears the display even without a palette.
                    // A failed rendering of a nonempty composition is not a clear.
                    if display[10] == 0 {
                        if let Some(i) = active.filter(|&i| start > frames[i].start) {
                            frames[i].end = start;
                            active = None;
                        }
                    } else if let Some(bitmap) = stream.render(display)? {
                        let path = dir.join(format!("cue_{:06}.png", frames.len() + 1));
                        bitmap.save(&path)?;
                        if let Some(i) = active {
                            let last = &mut frames[i];
                            last.end = if start <= last.start {
                                last.start + 4 * TICKS / 10
                            } else {
                                start.max(last.start + 3 * TICKS / 10)
                            };
                        }
                        active = Some(frames.len());
                        frames.push(Frame {
                            path,
                            start,
                            end: start + 2 * TICKS,
                        });
                    }
                }
            }
            _ => {}
        }
        data = &data[13 + len..];
    }
    Ok(frames)
}

impl Stream {
    fn object(&mut self, payload: &[u8]) {
        let id = word(payload);
        let first = payload[3] & 0x80 != 0;
        if first {
            if payload.len() < 11 {
                return;
            }
            self.fragments.insert(
                id,
                Object {
                    width: word(&payload[7..]),
                    height: word(&payload[9..]),
                    data: Vec::new(),
                },
            );
        }
        if let Some(obj) = self.fragments.get_mut(&id) {
            obj.data
                .extend_from_slice(&payload[if first { 11 } else { 4 }..]);
        }
        if payload[3] & 0x40 != 0 {
            if let Some(obj) = self.fragments.remove(&id) {
                self.complete.insert(id, obj);
            }
        }
    }

    fn render(&self, payload: &[u8]) -> Result<Option<Bitmap>> {
        let Some(table) = self.palettes.get(&payload[9]) else {
            return Ok(None);
        };
        let mut layer = Bitmap::new(word(payload).max(1), word(&payload[2..]).max(1))?;
        let mut drawn = false;
        let mut placements = &payload[11..];
        for _ in 0..payload[10] {
            if placements.len() < 8 {
                break;
            }
            let id = word(placements);
            let x = word(&placements[4..]);
            let y = word(&placements[6..]);
            // PCS bit 7 adds crop coordinates. Bit 6 only marks a forced
            // object. Keep the base placement even if the extension ends early.
            let size = if placements[3] & 0x80 != 0 { 16 } else { 8 };
            placements = placements.get(size..).unwrap_or_default();
            if let Some(obj) = self.complete.get(&id) {
                if obj.width == 0 || obj.height == 0 {
                    continue;
                }
                let indices = obj.indices()?;
                for (dy, row) in indices
                    .chunks_exact(obj.width)
                    .enumerate()
                    .take(layer.height.saturating_sub(y))
                {
                    for (dx, &index) in row.iter().enumerate().take(layer.width.saturating_sub(x)) {
                        let color = table[index as usize];
                        if color[3] != 0 {
                            layer.pixels[(y + dy) * layer.width + x + dx] = color;
                            drawn = true;
                        }
                    }
                }
            }
        }
        Ok(drawn.then_some(layer))
    }
}
impl Object {
    fn indices(&self) -> Result<Vec<u8>> {
        let len = super::pixel_count(self.width, self.height)?;
        let mut pixels = vec![0; len];
        let mut data = self.data.iter().copied();
        let mut pos = 0;
        let mut row_start = 0;
        while let Some(code) = data.next() {
            if pos >= len {
                break;
            }
            if code != 0 {
                pixels[pos] = code;
                pos += 1;
                continue;
            }
            let Some(flags) = data.next() else { break };
            if flags == 0 {
                // A full row waits for the explicit terminator; no extra blank row.
                row_start = if pos == row_start {
                    pos + self.width
                } else {
                    pos.next_multiple_of(self.width)
                };
                pos = row_start;
                continue;
            }
            let mut count = (flags & 63) as usize;
            if flags & 64 != 0 {
                let Some(low) = data.next() else { break };
                count = count * 256 + low as usize;
            }
            let color = if flags & 128 != 0 {
                let Some(color) = data.next() else { break };
                color
            } else {
                0
            };
            let end = (pos + count).min(len);
            pixels[pos..end].fill(color);
            pos = end;
        }
        Ok(pixels)
    }
}

#[cfg(test)]
mod tests {
    use super::{Object, Stream};

    fn placement_row(flags: u8, tail: usize) -> Vec<u8> {
        let mut stream = Stream::default();
        let mut palette = [[0; 4]; 256];
        for index in 1..=4u8 {
            palette[index as usize] = [index, 0, 0, 255];
        }
        stream.palettes.insert(0, palette);
        for id in [1, 2] {
            stream.complete.insert(
                id,
                Object {
                    width: 4,
                    height: 1,
                    data: vec![1, 2, 3, 4],
                },
            );
        }
        let mut pcs = vec![0, 12, 0, 2, 0, 0, 0, 0, 0, 0, 2, 0, 1, 0, flags, 0, 1, 0, 1];
        if flags & 0x80 != 0 {
            // Misreading this as another placement redraws object 1 one pixel to the right.
            pcs.extend([0, 1, 0, 0, 0, 2, 0, 1]);
        }
        pcs.extend([0, 2, 0, 0, 0, 7, 0, 1]);
        pcs.truncate(pcs.len() - tail);
        let image = stream.render(&pcs).unwrap().unwrap();
        image.pixels[12..].iter().map(|p| p[0]).collect()
    }

    const BOTH: [u8; 12] = [0, 1, 2, 3, 4, 0, 0, 1, 2, 3, 4, 0];

    #[test]
    fn forced_placement_does_not_consume_next_object() {
        assert_eq!(placement_row(0x00, 0), BOTH);
        assert_eq!(placement_row(0x40, 0), BOTH);
    }

    #[test]
    fn cropped_placement_skips_coordinates_without_redrawing() {
        assert_eq!(placement_row(0x80, 0), BOTH);
    }

    #[test]
    fn forced_and_crop_flags_use_one_extension() {
        assert_eq!(placement_row(0xc0, 0), BOTH);
    }

    #[test]
    fn partial_placement_or_crop_tail_preserves_complete_base() {
        let first = [0, 1, 2, 3, 4, 0, 0, 0, 0, 0, 0, 0];
        for missing in 1..=16 {
            assert_eq!(placement_row(0x80, missing), first);
        }
    }
    fn decode(data: &[u8]) -> Vec<u8> {
        Object {
            width: 2,
            height: 3,
            data: data.to_vec(),
        }
        .indices()
        .unwrap()
    }
    #[test]
    fn multiple_blank_lines() {
        assert_eq!(decode(&[0, 0, 0, 0, 4]), [0, 0, 0, 0, 4, 0]);
    }
    #[test]
    fn blank_line_after_full_row() {
        assert_eq!(decode(&[1, 1, 0, 0, 0, 0, 3]), [1, 1, 0, 0, 3, 0]);
    }
    #[test]
    fn long_run_wraps_before_end_of_line() {
        assert_eq!(decode(&[0, 0xc0, 3, 1, 0, 0, 2]), [1, 1, 1, 0, 2, 0]);
    }
}
