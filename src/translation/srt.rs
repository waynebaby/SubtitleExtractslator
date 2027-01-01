use anyhow::{anyhow, ensure, Result};
use serde::{Serialize, Serializer};
use std::{fs, path::Path};

#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "PascalCase")]
pub struct Cue {
    pub index: i32,
    #[serde(serialize_with = "duration")]
    pub start: i64,
    #[serde(serialize_with = "duration")]
    pub end: i64,
    pub lines: Vec<String>,
}

impl Cue {
    pub(super) fn flatten(&self) -> String {
        self.lines
            .iter()
            .map(|l| l.trim())
            .filter(|l| !l.is_empty())
            .collect::<Vec<_>>()
            .join(" ")
    }
}

fn clock(ms: i64) -> String {
    format!(
        "{:02}:{:02}:{:02}",
        ms / 3600000 % 24,
        ms / 60000 % 60,
        ms / 1000 % 60
    )
}

fn duration<S: Serializer>(ms: &i64, s: S) -> Result<S::Ok, S::Error> {
    let mut value = clock(*ms);
    if ms % 1000 != 0 {
        value.push_str(&format!(".{:03}0000", ms % 1000));
    }
    s.serialize_str(&value)
}

fn time(value: &str) -> Result<i64> {
    let value = value.trim().replace(',', ".");
    let bytes = value.as_bytes();
    const FORMAT: &str = "Input string was not in a correct format.";
    // TimeSpan.ParseExact distinguishes a malformed field, an excess suffix,
    // and an otherwise well-formed value outside the clock range.
    ensure!(
        bytes.len() >= 12 && bytes[2] == b':' && bytes[5] == b':' && bytes[8] == b'.',
        FORMAT
    );
    let part = |field: &[u8]| -> Result<i64> {
        ensure!(field.iter().all(u8::is_ascii_digit), FORMAT);
        Ok(field.iter().fold(0, |n, d| n * 10 + i64::from(d - b'0')))
    };
    let (h, m, s, ms) = (
        part(&bytes[..2])?,
        part(&bytes[3..5])?,
        part(&bytes[6..8])?,
        part(&bytes[9..12])?,
    );
    ensure!(
        bytes.len() == 12,
        "String '{value}' was not recognized as a valid TimeSpan."
    );
    ensure!(h<24 && m<60 && s<60,
        "The TimeSpan string '{value}' could not be parsed because at least one of the numeric components is out of range or contains too many digits.");
    Ok(((h * 60 + m) * 60 + s) * 1000 + ms)
}

pub fn parse(text: &str) -> Result<Vec<Cue>> {
    let mut rows = text.trim_start_matches('\u{feff}').lines();
    let mut cues = Vec::new();
    while let Some(row) = rows.next() {
        let Ok(index) = row.trim().parse::<i32>() else {
            continue;
        };
        let Some(timing) = rows.next() else {
            break;
        };
        let Some((start, end)) = timing.split_once("-->") else {
            continue;
        };
        if end.contains("-->") {
            continue;
        }
        cues.push(Cue {
            index,
            start: time(start)?,
            end: time(end)?,
            lines: rows
                .by_ref()
                .take_while(|line| !line.trim().is_empty())
                .map(str::to_owned)
                .collect(),
        });
    }
    Ok(cues)
}

pub fn serialize(cues: &[Cue]) -> String {
    let mut ordered: Vec<_> = cues.iter().collect();
    ordered.sort_by_key(|cue| cue.index);
    let mut text = String::new();
    let stamp = |ms| format!("{},{:03}", clock(ms), ms % 1000);
    for cue in ordered {
        text.push_str(&format!(
            "{}\n{} --> {}\n",
            cue.index,
            stamp(cue.start),
            stamp(cue.end)
        ));
        for line in &cue.lines {
            text.push_str(line);
            text.push('\n');
        }
        text.push('\n');
    }
    super::native_newlines(text)
}

pub fn read(path: &Path) -> Result<Vec<Cue>> {
    let bytes = fs::read(path).map_err(|e| file_error(path, e))?;
    parse(&decode_text(&bytes))
}

fn file_error(path: &Path, error: std::io::Error) -> anyhow::Error {
    let absolute = std::path::absolute(path).unwrap_or_else(|_| path.to_owned());
    if error.kind() == std::io::ErrorKind::NotFound {
        if absolute.parent().is_some_and(|dir| !dir.is_dir()) {
            return anyhow!(
                "Could not find a part of the path '{}'.",
                absolute.display()
            );
        }
        return anyhow!("Could not find file '{}'.", absolute.display());
    }
    error.into()
}

pub fn decode_text(bytes: &[u8]) -> String {
    if bytes.starts_with(&[255, 254, 0, 0]) || bytes.starts_with(&[0, 0, 254, 255]) {
        let decode = if bytes[0] == 255 {
            u32::from_le_bytes
        } else {
            u32::from_be_bytes
        };
        bytes[4..]
            .as_chunks::<4>()
            .0
            .iter()
            .map(|chunk| char::from_u32(decode(*chunk)).unwrap_or(char::REPLACEMENT_CHARACTER))
            .collect()
    } else if bytes.starts_with(&[255, 254]) || bytes.starts_with(&[254, 255]) {
        let decode = if bytes[0] == 255 {
            u16::from_le_bytes
        } else {
            u16::from_be_bytes
        };
        String::from_utf16_lossy(
            &bytes[2..]
                .as_chunks::<2>()
                .0
                .iter()
                .map(|chunk| decode(*chunk))
                .collect::<Vec<_>>(),
        )
    } else {
        String::from_utf8_lossy(bytes).into_owned()
    }
}

pub(super) fn save(path: &Path, cues: &[Cue]) -> Result<()> {
    fs::write(path, format!("\u{feff}{}", serialize(cues))).map_err(|error| file_error(path, error))
}
