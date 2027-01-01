//! Native decoder for DVD subpicture packets (SD and HD).
use super::Bitmap;

pub(super) struct Decoder {
    // The stream can update the color map and alpha independently between packets.
    colors: [u8; 4],
    alpha: [u8; 256],
}

impl Default for Decoder {
    fn default() -> Self {
        Self {
            colors: [0; 4],
            alpha: [0; 256],
        }
    }
}

fn read_offset(bytes: &[u8], wide: bool) -> Option<usize> {
    let n = if wide { 4 } else { 2 };
    Some(
        bytes
            .get(..n)?
            .iter()
            .fold(0, |acc, b| acc * 256 + *b as usize),
    )
}

pub(super) fn declared_size(bytes: &[u8]) -> Option<usize> {
    if bytes.starts_with(&[0, 0]) {
        read_offset(&bytes[2..], true)
    } else {
        read_offset(bytes, false)
    }
}

fn span(bytes: &[u8]) -> usize {
    let start = bytes[0] as usize * 16 + (bytes[1] >> 4) as usize;
    let end = (bytes[1] & 15) as usize * 256 + bytes[2] as usize;
    (end + 1).saturating_sub(start)
}

impl Decoder {
    pub(super) fn decode(&mut self, packet: &[u8]) -> Option<Bitmap> {
        if packet.len() < 10 {
            return None;
        }
        let wide = packet.starts_with(&[0, 0]);
        let header = if wide { 6 } else { 4 };
        let mut pos = read_offset(&packet[if wide { 6 } else { 2 }..], wide)?;
        let mut image = None;
        let mut hd = false;
        let mut yuv = None;
        while pos > 0 && pos + header < packet.len() {
            let next = read_offset(&packet[pos + 2..], wide)?;
            let mut commands = &packet[pos + header..];
            let mut offsets = None;
            let (mut w, mut h) = (0, 0);
            while let Some((&cmd, bytes)) = commands.split_first() {
                let size = match cmd {
                    0..=2 => 0,
                    3 | 4 if bytes.len() >= 2 => {
                        let table = if cmd == 3 {
                            &mut self.colors[..]
                        } else {
                            &mut self.alpha[..4]
                        };
                        table.copy_from_slice(&[
                            bytes[1] & 15,
                            bytes[1] >> 4,
                            bytes[0] & 15,
                            bytes[0] >> 4,
                        ]);
                        2
                    }
                    5 | 0x85 if bytes.len() >= 6 => {
                        hd |= cmd == 0x85;
                        w = span(bytes);
                        h = span(&bytes[3..]);
                        6
                    }
                    6 | 0x86 => {
                        let big = cmd == 0x86;
                        let n = if big { 4 } else { 2 };
                        if bytes.len() < 2 * n {
                            break;
                        }
                        offsets = Some([read_offset(bytes, big)?, read_offset(&bytes[n..], big)?]);
                        2 * n
                    }
                    0x83 if bytes.len() >= 768 => {
                        yuv = Some(&bytes[..768]);
                        768
                    }
                    0x84 if bytes.len() >= 256 => {
                        for (a, b) in self.alpha.iter_mut().zip(bytes) {
                            *a = 255 - *b
                        }
                        256
                    }
                    _ => break,
                };
                commands = &bytes[size..];
            }
            if let Some(fields) =
                offsets.filter(|f| w > 0 && h > 1 && f.iter().all(|&i| i < packet.len()))
            {
                let palette = self.palette(yuv.filter(|_| hd));
                let mut frame = Bitmap::new(w, h).ok()?;
                for (parity, start) in fields.into_iter().enumerate() {
                    let mut reader = Bits {
                        data: &packet[start..],
                        bit: 0,
                    };
                    for row in frame.pixels.chunks_mut(w).skip(parity).step_by(2) {
                        let mut x = 0;
                        while x < w {
                            let (length, color) = reader.run(hd, w - x)?;
                            row.get_mut(x..x + length)?.fill(palette[color]);
                            x += length;
                        }
                        reader.bit = reader.bit.next_multiple_of(8);
                    }
                }
                image = Some(frame);
            }
            if next <= pos {
                break;
            }
            pos = next;
        }
        image
    }

    // Composite over black so OCR sees the same luminance as the source decoder.
    fn palette(&self, yuv: Option<&[u8]>) -> [[u8; 4]; 256] {
        let mut palette = [[0, 0, 0, 255]; 256];
        if let Some(data) = yuv {
            for (i, triple) in data.as_chunks::<3>().0.iter().enumerate() {
                let y = 1.164 * (triple[0] as f32 - 16.);
                let cr = triple[1] as f32 - 128.;
                let cb = triple[2] as f32 - 128.;
                let convert = |v: f32| {
                    ((v.round_ties_even() as u8 as u16) * self.alpha[i] as u16 / 255) as u8
                };
                palette[i] = [
                    convert(y + 1.596 * cr),
                    convert(y - 0.813 * cr - 0.391 * cb),
                    convert(y + 2.018 * cb),
                    255,
                ];
            }
        } else {
            let mut opaque = Vec::new();
            for (&color, &a) in self.colors.iter().zip(&self.alpha) {
                if a != 0 && !opaque.contains(&color) {
                    opaque.push(color)
                }
            }
            let levels: &[u16] = match opaque.len() {
                1 => &[255],
                2 => &[0, 255],
                3 => &[0, 128, 255],
                _ => &[0, 85, 170, 255],
            };
            for (i, color) in self.colors.iter().enumerate() {
                if let Some(j) = opaque.iter().position(|c| c == color) {
                    let grey = (((levels[j] * 255) >> 8) * self.alpha[i].wrapping_mul(17) as u16
                        / 255) as u8;
                    palette[i] = [grey, grey, grey, 255];
                }
            }
        }
        palette
    }
}

struct Bits<'a> {
    data: &'a [u8],
    bit: usize,
}
impl Bits<'_> {
    fn read(&mut self, n: usize) -> Option<usize> {
        let mut value = 0;
        for _ in 0..n {
            value = value * 2 + ((self.data.get(self.bit / 8)? >> (7 - self.bit % 8)) & 1) as usize;
            self.bit += 1;
        }
        Some(value)
    }
    fn run(&mut self, hd: bool, remaining: usize) -> Option<(usize, usize)> {
        if hd {
            let has_run = self.read(1)? != 0;
            let bits = 2 + 6 * self.read(1)?;
            let color = self.read(bits)?;
            let count = if !has_run {
                1
            } else if self.read(1)? == 0 {
                self.read(3)? + 2
            } else {
                match self.read(7)? {
                    0 => remaining,
                    v => v + 9,
                }
            };
            Some((count, color))
        } else {
            let mut code = 0;
            for threshold in [1, 4, 16, 64] {
                if code >= threshold {
                    break;
                }
                code = (code << 4) | self.read(4)?;
            }
            Some((if code < 4 { remaining } else { code >> 2 }, code & 3))
        }
    }
}
