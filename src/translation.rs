//! A translation task owns its health window, its input and its ordered result slots.
mod azure;
mod health;
mod provider;
mod srt;
#[cfg(test)]
mod tests;

use std::{
    env,
    path::Path,
    sync::{
        atomic::{AtomicUsize, Ordering},
        OnceLock,
    },
    thread,
};

use anyhow::{ensure, Result};
use serde_json::{json, Value};

use crate::log;
pub(crate) use health::check_ocr as endpoint_health;
pub(crate) use provider::OcrAuth;
#[cfg(test)]
use srt::parse;
use srt::save;
pub use srt::{decode_text, read, serialize, Cue};

fn native_newlines(text: String) -> String {
    if cfg!(windows) {
        text.replace("\r\n", "\n").replace('\n', "\r\n")
    } else {
        text
    }
}

struct Unit<'a> {
    group: usize,
    first: usize,
    last: usize,
    body: &'a [Cue],
    prompt_order: Vec<usize>,
    context: &'a [Cue],
    body_groups: usize,
}

fn units(ordered: &[Cue], group_size: usize, body_size: usize) -> Vec<Unit<'_>> {
    let groups = ordered.len().div_ceil(group_size);
    ordered
        .chunks(group_size * body_size)
        .enumerate()
        .map(|(i, body)| {
            let group = 1 + i * body_size;
            let first = group.saturating_sub(1).max(1);
            let last = (group + body_size).min(groups);
            let context =
                &ordered[(first - 1) * group_size..(last * group_size).min(ordered.len())];
            // Prompt positions are stable by subtitle index, while the body is
            // chronological. Keep the permutation even for duplicate indices.
            let mut prompt_order: Vec<_> = (0..body.len()).collect();
            prompt_order.sort_by_key(|&i| body[i].index);
            Unit {
                prompt_order,
                group,
                first,
                last,
                body,
                context,
                body_groups: body.len().div_ceil(group_size),
            }
        })
        .collect()
}

fn symbols(groups: impl IntoIterator<Item = usize>) -> String {
    fn token(mut index: usize, out: &mut String) {
        if index == 0 {
            return;
        }
        index -= 1;
        token(index / 26, out);
        out.push((b'a' + (index % 26) as u8) as char);
    }
    let mut out = String::new();
    for group in groups {
        token(group, &mut out);
    }
    if out.is_empty() {
        out.push('-');
    }
    out
}

impl Unit<'_> {
    fn hint(&self) -> String {
        let ids = (self.first..=self.last)
            .map(|i| i.to_string())
            .collect::<Vec<_>>()
            .join(",");
        format!("main={}; window=[{ids}]", self.group)
    }

    fn sides(&self) -> (Vec<String>, Vec<String>) {
        let min = self.body.iter().map(|c| c.index).min().unwrap();
        let max = self.body.iter().map(|c| c.index).max().unwrap();
        let mut adjacent: Vec<_> = self
            .context
            .iter()
            .filter(|c| c.index < min || c.index > max)
            .collect();
        adjacent.sort_by_key(|c| c.index);
        let lines = |before| {
            adjacent
                .iter()
                .filter(|c| (c.index < min) == before)
                .map(|c| c.flatten())
                .filter(|s| !s.is_empty())
                .collect()
        };
        (lines(true), lines(false))
    }

    fn qualified(&self) -> bool {
        let (before, after) = self.sides();
        [before, after].iter().all(|lines| {
            !lines.is_empty() && !(lines.len() == 1 && lines[0].eq_ignore_ascii_case("(none)"))
        })
    }

    fn guide(&self) -> String {
        let (before, after) = self.sides();
        let numbered = self
            .prompt_order
            .iter()
            .enumerate()
            .map(|(i, &pos)| format!("[{}]\t{}", i + 1, self.body[pos].flatten()))
            .collect();
        let mut guide = String::from("<translation_context>\n  <instructions>\n    Read all sections for context. Translate only content in <main_section>.\n  </instructions>\n");
        for (tag, lines) in [
            ("previous_context", before),
            ("main_section", numbered),
            ("following_context", after),
        ] {
            guide.push_str(&format!("  <{tag}>\n"));
            if lines.is_empty() {
                guide.push_str("    (none)\n");
            }
            for line in lines {
                guide.push_str(&format!("    {line}\n"));
            }
            guide.push_str(&format!("  </{tag}>\n"));
        }
        guide.push_str("</translation_context>");
        native_newlines(guide)
    }

    fn rebuild(&self, texts: Vec<String>) -> Result<Vec<Cue>> {
        ensure!(
            self.body.len() == texts.len(),
            "Translation changed cue count."
        );
        let mut chronological = vec![String::new(); texts.len()];
        for (&pos, text) in self.prompt_order.iter().zip(texts) {
            chronological[pos] = text;
        }
        Ok(self
            .body
            .iter()
            .zip(chronological)
            .map(|(source, text)| Cue {
                index: source.index,
                start: source.start,
                end: source.end,
                lines: wrap(&text),
            })
            .collect())
    }

    fn process(&self, client: &provider::Provider) -> Result<(Value, Vec<Cue>)> {
        let body = self.group..self.group + self.body_groups;
        let side = symbols((self.first..=self.last).filter(|i| !body.contains(i)));
        let main = symbols(body);
        let all = symbols(self.first..=self.last);
        log(
            "workflow",
            &format!("翻译组 {main} 上下文 {side} 意译 {all} 逐行翻译 {main}"),
        );
        let guide = self.guide();
        let hint = self.hint();
        log(
            "translate",
            &format!(
                "Translate group {}. Context window={hint} cues={}",
                self.group,
                self.body.len()
            ),
        );
        let texts = client.translate(self, &guide, &hint)?;
        let cues = self.rebuild(texts)?;
        let result = json!({
            "GroupIndex":self.group,
            "ParaphraseSummary":guide,
            "ParaphraseHistory":hint,
            "Cues":cues
        });
        Ok((result, cues))
    }
}

fn cells(c: char) -> usize {
    // C# counts UTF-16 code units. Keep supplementary characters together.
    match c as u32 {
        0x1100..=0x115f
        | 0x2e80..=0xa4cf
        | 0xac00..=0xd7a3
        | 0xf900..=0xfaff
        | 0xfe10..=0xfe19
        | 0xfe30..=0xfe6f
        | 0xff01..=0xff60
        | 0xffe0..=0xffe6 => 2,
        _ => c.len_utf16(),
    }
}

fn width(text: &str) -> usize {
    text.chars().map(cells).sum()
}

fn wrap(text: &str) -> Vec<String> {
    let mut lines = Vec::new();
    let mut current = String::new();
    let mut used = 0;
    for word in text.split_whitespace() {
        let n = width(word);
        if used > 0 && used + 1 + n > 32 {
            lines.push(std::mem::take(&mut current));
            used = 0;
        }
        if n > 32 {
            for c in word.chars() {
                if used + cells(c) > 32 {
                    lines.push(std::mem::take(&mut current));
                    used = 0;
                }
                current.push(c);
                used += cells(c);
            }
            lines.push(std::mem::take(&mut current));
            used = 0;
        } else {
            if used > 0 {
                current.push(' ');
                used += 1;
            }
            current.push_str(word);
            used += n;
        }
    }
    if !current.is_empty() || lines.is_empty() {
        lines.push(current);
    }
    lines
}

fn int(name: &str) -> Option<i32> {
    env::var(name).ok()?.trim().parse().ok()
}

fn positive(name: &str, default: i32) -> i32 {
    int(name).filter(|v| *v > 0).unwrap_or(default)
}

pub fn translate(
    input: &str,
    output: &str,
    lang: &str,
    cues: Option<i32>,
    body: Option<i32>,
    retry: Option<i32>,
) -> Result<Value> {
    ensure!(Path::new(input).extension().is_some_and(|ext| ext.eq_ignore_ascii_case("srt")),
         "translate only accepts subtitle input (*.srt). Use other tools for probe/search/extract first.");
    if !crate::is_mcp() {
        let cfg = provider::Settings::load(retry)?;
        health::check_translation(&cfg)?;
    }
    translate_task(input, output, lang, cues, body, retry, "translate")
}

/// RunWorkflowAsync starts with an extracted or adopted file, bypassing
/// TranslateAsync's extension and endpoint checks.
pub fn translate_unchecked(
    input: &str,
    output: &str,
    lang: &str,
    cues: Option<i32>,
    body: Option<i32>,
    retry: Option<i32>,
) -> Result<Value> {
    translate_task(input, output, lang, cues, body, retry, "workflow")
}

fn translate_task(
    input: &str,
    output: &str,
    lang: &str,
    cues: Option<i32>,
    body: Option<i32>,
    retry: Option<i32>,
    route: &str,
) -> Result<Value> {
    let mut source = read(Path::new(input))?;
    ensure!(!source.is_empty(), "Input contains no subtitle cues.");
    source.sort_by_key(|c| c.start);
    let group_size = cues
        .unwrap_or_else(|| positive("SUBTITLEEXTRACTSLATOR_CUES_PER_GROUP", 5))
        .clamp(1, 500) as usize;
    let body_size = body
        .unwrap_or_else(|| positive("SUBTITLEEXTRACTSLATOR_TRANSLATION_BODY_SIZE", 20))
        .clamp(1, 32) as usize;
    let degree = int("SUBTITLEEXTRACTSLATOR_TRANSLATION_PARALLELISM")
        .unwrap_or(4)
        .clamp(1, 32) as usize;
    let tasks = units(&source, group_size, body_size);
    let total = tasks.len();
    log("workflow", &format!("SRT loaded. cues={}", source.len()));
    log(
        "workflow",
        &format!("Grouping settings. cuesPerGroup={group_size} bodySize={body_size}"),
    );
    log("workflow", &format!(
        "Translation progress init. total={total} queued={total} running=0 completed=0 parallelism={degree}"
    ));
    let mut groups = Vec::with_capacity(total);
    let mut translated = Vec::with_capacity(source.len());
    {
        let client = provider::Provider::new(lang, retry, route)?;
        let next = AtomicUsize::new(0);
        let done = AtomicUsize::new(0);
        let results: Vec<_> = (0..total).map(|_| OnceLock::new()).collect();
        thread::scope(|scope| {
            for _ in 0..degree.min(total) {
                scope.spawn(|| loop {
                    let i = next.fetch_add(1, Ordering::Relaxed);
                    let Some(unit) = tasks.get(i) else { break; };
                    let started = i+1;
                    let count = done.load(Ordering::Relaxed);
                    let running = started.saturating_sub(count);
                    let queued = total-started;
                    log("workflow", &format!(
                        "Progress update. total={total} queued={queued} running={running} completed={count} started={started}/{total}"
                    ));
                    let result = unit.process(&client);
                    let status = if result.is_ok() { "done" } else { "failed" };
                    results[i].get_or_init(|| result);
                    let count = done.fetch_add(1, Ordering::Relaxed) + 1;
                    let issued = next.load(Ordering::Relaxed).min(total);
                    let running = issued.saturating_sub(count);
                    let queued = total-issued;
                    log("workflow", &format!(
                        "Progress update. total={total} queued={queued} running={running} completed={count} unit={started}/{total} status={status}"
                    ));
                });
            }
        });
        for result in results {
            let (group, cues) = result
                .into_inner()
                .expect("each worker fills its assigned slot")?;
            groups.push(group);
            translated.extend(cues);
        }
    }
    log(
        "workflow",
        &format!("Translation progress final. total={total} queued=0 running=0 completed={total}"),
    );
    save(Path::new(output), &translated)?;
    log("workflow", &format!("Output written: {output}"));
    Ok(Value::Array(groups))
}
