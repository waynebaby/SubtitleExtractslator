//! Reserve the manifest, all listed sources and already allocated destinations.
//! A path can be missing today and become an input after an earlier job writes it.
use std::{collections::HashSet, fs, io, path::Path};

#[derive(Default)]
pub(super) struct Reserved {
    paths: HashSet<String>,
    files: HashSet<(u64, u64)>,
}

#[cfg(unix)]
fn identity(path: &Path) -> io::Result<(u64, u64)> {
    use std::os::unix::fs::MetadataExt;
    let metadata = fs::metadata(path)?;
    Ok((metadata.dev(), metadata.ino()))
}

#[cfg(windows)]
fn identity(path: &Path) -> io::Result<(u64, u64)> {
    let info = winapi_util::file::information(winapi_util::Handle::from_path_any(path)?)?;
    Ok((info.volume_serial_number(), info.file_index()))
}

fn path_key(path: &Path) -> String {
    // Resolve the directory separately so an absent source is still protected
    // if the user specified the same directory through a different alias.
    let resolved = fs::canonicalize(path).or_else(|_| {
        let absolute = std::path::absolute(path)?;
        if let (Some(dir), Some(name)) = (absolute.parent(), absolute.file_name()) {
            if let Ok(parent) = fs::canonicalize(dir) {
                return Ok::<_, io::Error>(parent.join(name));
            }
        }
        Ok(absolute)
    });
    resolved
        .as_deref()
        .unwrap_or(path)
        .to_string_lossy()
        .to_lowercase()
}

impl Reserved {
    pub(super) fn protect(&mut self, path: &Path) {
        self.paths.insert(path_key(path));
        if let Ok(id) = identity(path) {
            self.files.insert(id);
            return;
        }
        // A dangling chain can become readable after a previous job writes.
        // Resolve targets from each link's own directory. Keep cycle detection
        // case-sensitive even though output names are reserved case-insensitively.
        let mut link = path.to_owned();
        let mut seen = HashSet::new();
        for _ in 0..64 {
            let Ok(target) = fs::read_link(&link) else {
                break;
            };
            let next = link.with_file_name(target);
            if !seen.insert(link) {
                break;
            }
            self.paths.insert(path_key(&next));
            link = next;
        }
    }

    pub(super) fn claim(&mut self, path: &Path) -> io::Result<bool> {
        let key = path_key(path);
        if self.paths.contains(&key) {
            return Ok(false);
        }
        match fs::symlink_metadata(path) {
            Ok(m) if m.is_symlink() => return Ok(false),
            Ok(_) => {
                if !self.files.insert(identity(path)?) {
                    return Ok(false);
                }
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => {}
            Err(e) => return Err(e),
        }
        self.paths.insert(key);
        Ok(true)
    }
}
