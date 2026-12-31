//! An upload from a `multipart/form-data` body, kept on disk and never whole in memory.
//!
//! Only a plain form is read, and only an upload Python is certain to accept is taken. Every
//! `Stop::Forward` sends the same bytes to Python, which answers with its own checks and texts.

use std::{
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    path::{Path, PathBuf},
    time::Duration,
};

use crate::{Stop, files::Storage};

const UNSURE: Stop = Stop::Forward("an upload that Python may read otherwise");
const PIECE: usize = 64 * 1024;
/// The first bytes of a file, as many as Python looks at.
const HEAD: usize = 64;
const HEADERS: usize = 8 * 1024;
const TEXT: usize = 64 * 1024;
const PARTS: usize = 16;

/// A file that is removed when nobody has kept it.
#[derive(Debug)]
pub struct Temp(PathBuf);

impl Temp {
    /// A new file in `dir`, which is made if it is not there.
    pub fn create(dir: &Path) -> io::Result<(Self, File)> {
        fs::create_dir_all(dir)?;
        let path = dir.join(uuid::Uuid::new_v4().simple().to_string());
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
        let file = options.open(&path)?;
        Ok((Self(path), file))
    }

    #[must_use]
    pub fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for Temp {
    fn drop(&mut self) {
        if let Err(error) = fs::remove_file(&self.0) {
            tracing::warn!(%error, "a temporary file of an upload is left behind");
        }
    }
}

/// Where uploads wait while they are read: beside the files, so that they can be linked into place.
#[must_use]
pub fn spool(storage: &Storage) -> PathBuf {
    Path::new(&storage.data_dir).join(".rust-uploads")
}

/// Remove what a server that was killed left in the spool. No upload takes this long. Blocking.
pub fn sweep(dir: &Path) {
    const OLD: Duration = Duration::from_secs(24 * 60 * 60);
    let Ok(entries) = fs::read_dir(dir) else { return };
    for entry in entries.flatten() {
        // Not followed: a link is never one of ours.
        let Ok(meta) = entry.metadata() else { continue };
        let old = meta.modified().is_ok_and(|at| at.elapsed().is_ok_and(|age| age > OLD));
        let ours = entry.file_name().to_str().is_some_and(|name| uuid::Uuid::try_parse(name).is_ok());
        if meta.is_file()
            && old
            && ours
            && let Err(error) = fs::remove_file(entry.path())
        {
            tracing::warn!(%error, "an old temporary file of an upload cannot be removed");
        }
    }
}

/// The one file of a form, and its text fields.
#[derive(Debug)]
pub struct Upload {
    /// As the caller names it: never a path to be trusted.
    pub filename: String,
    pub content_type: Option<String>,
    pub size: u64,
    pub head: Vec<u8>,
    fields: Vec<(String, String)>,
    file: Temp,
}

/// A file put into place for a change. It is removed again unless the change is committed.
#[derive(Debug)]
pub struct Placed {
    path: PathBuf,
    keep: bool,
}

impl Placed {
    /// From now on the file stays, whatever happens to this value.
    pub fn keep(&mut self) {
        self.keep = true;
    }

    /// The change is certain not to be in the database.
    pub fn remove(&mut self) {
        self.keep = false;
    }
}

impl Drop for Placed {
    fn drop(&mut self) {
        if !self.keep
            && let Err(error) = fs::remove_file(&self.path)
        {
            tracing::warn!(%error, "the file of an undone upload is left behind");
        }
    }
}

impl Upload {
    /// A text field of the form.
    #[must_use]
    pub fn field(&self, name: &str) -> Option<&str> {
        self.fields.iter().rev().find(|(key, _)| key == name).map(|(_, value)| value.as_str())
    }

    /// Put the file at `dir/name` for the change that is under way. The name has to be new: nothing
    /// is ever written over. Hand the result to [`crate::Written::keeping`].
    ///
    /// The file is there before the commit, as with Python, so that a row never names a file that is
    /// missing. Without a commit it is removed again.
    pub async fn place(&self, dir: &Path, name: &str) -> Result<Placed, Stop> {
        const FAILED: Stop = Stop::Forward("the file could not be stored");
        if name.is_empty() || name.starts_with('.') || name.contains(['/', '\\', ':', '\0']) || name.len() > 255 {
            return Err(Stop::Forward("an unusual file name"));
        }
        let (from, dir, path) = (self.file.path().to_owned(), dir.to_owned(), dir.join(name));
        // Writing a large file out takes a while, so not on a thread that serves requests.
        let placed = tokio::task::spawn_blocking(move || link(&from, &dir, path));
        placed.await.map_err(|_| FAILED)?.map_err(|_| FAILED)
    }
}

/// From the moment the file is in place, every way out but a commit takes it away again.
fn link(from: &Path, dir: &Path, path: PathBuf) -> io::Result<Placed> {
    fs::create_dir_all(dir)?;
    // The bytes reach the disk before a row names them.
    OpenOptions::new().write(true).open(from)?.sync_all()?;
    fs::hard_link(from, &path)?;
    let placed = Placed { path, keep: false };
    // `0o644` as the files Python copies, for a web server or a backup that reads them.
    #[cfg(unix)]
    fs::set_permissions(&placed.path, std::os::unix::fs::PermissionsExt::from_mode(0o644))?;
    Ok(placed)
}

/// The boundary of a `multipart/form-data` content type, in its plain form.
#[must_use]
pub fn boundary(content_type: &str) -> Option<&str> {
    let (kind, rest) = content_type.split_once(';')?;
    let boundary = rest.trim().strip_prefix("boundary=")?;
    let boundary = boundary.strip_prefix('"').and_then(|inner| inner.strip_suffix('"')).unwrap_or(boundary);
    let fine = (1..=70).contains(&boundary.len())
        && boundary.bytes().all(|b| b.is_ascii_alphanumeric() || b"'()+_,-./:=?".contains(&b));
    (kind.trim().eq_ignore_ascii_case("multipart/form-data") && fine).then_some(boundary)
}

struct Scanner<R> {
    from: R,
    held: Vec<u8>,
}

impl<R: Read> Scanner<R> {
    fn fill(&mut self) -> Result<bool, Stop> {
        let at = self.held.len();
        self.held.resize(at + PIECE, 0);
        let got = self.from.read(&mut self.held[at..]).map_err(|_| UNSURE)?;
        self.held.truncate(at + got);
        Ok(got > 0)
    }

    /// Everything up to `end` goes to `sink`, and `end` is taken away.
    fn until(&mut self, end: &[u8], mut sink: impl FnMut(&[u8]) -> Result<(), Stop>) -> Result<(), Stop> {
        loop {
            if let Some(at) = self.held.windows(end.len()).position(|part| part == end) {
                sink(&self.held[..at])?;
                self.held.drain(..at + end.len());
                return Ok(());
            }
            let safe = self.held.len().saturating_sub(end.len() - 1);
            sink(&self.held[..safe])?;
            self.held.drain(..safe);
            if !self.fill()? {
                return Err(UNSURE);
            }
        }
    }

    fn short(&mut self, end: &[u8], most: usize) -> Result<Vec<u8>, Stop> {
        let mut all = Vec::new();
        self.until(end, |part| {
            all.extend_from_slice(part);
            if all.len() > most { Err(UNSURE) } else { Ok(()) }
        })?;
        Ok(all)
    }

    fn exactly(&mut self, count: usize) -> Result<Vec<u8>, Stop> {
        while self.held.len() < count {
            if !self.fill()? {
                return Err(UNSURE);
            }
        }
        Ok(self.held.drain(..count).collect())
    }
}

/// `name` and `filename` of a `Content-Disposition` as browsers and HTTP clients write it.
fn names(line: &str) -> Option<(&str, Option<&str>)> {
    let rest = line.strip_prefix("form-data; name=\"")?;
    let (name, rest) = rest.split_once('"')?;
    let filename = match rest {
        "" => None,
        _ => Some(rest.strip_prefix("; filename=\"")?.strip_suffix('"')?),
    };
    let odd = |text: &str| text.chars().any(|c| c == '"' || c == '\\' || c.is_control());
    (!odd(name) && !filename.is_some_and(odd)).then_some((name, filename))
}

/// Read a form with exactly one file, in the field `file_field`. Blocking.
pub fn read_form(body: impl Read, boundary: &str, file_field: &str, dir: &Path) -> Result<Upload, Stop> {
    let mut scan = Scanner { from: body, held: Vec::new() };
    if scan.exactly(boundary.len() + 4)? != format!("--{boundary}\r\n").into_bytes() {
        return Err(UNSURE);
    }
    let end = format!("\r\n--{boundary}").into_bytes();
    let mut fields = Vec::new();
    let mut found = None;
    for _ in 0..PARTS {
        let headers = String::from_utf8(scan.short(b"\r\n\r\n", HEADERS)?).map_err(|_| UNSURE)?;
        let (mut disposition, mut content_type) = (None, None);
        for line in headers.split("\r\n") {
            let (name, value) = line.split_once(": ").ok_or(UNSURE)?;
            match name.to_ascii_lowercase().as_str() {
                "content-disposition" if disposition.is_none() => disposition = Some(value),
                "content-type" if content_type.is_none() => content_type = Some(value.to_owned()),
                _ => return Err(UNSURE),
            }
        }
        match names(disposition.ok_or(UNSURE)?).ok_or(UNSURE)? {
            (name, Some(filename)) if name == file_field && found.is_none() && !filename.is_empty() => {
                let failed = |_| Stop::Forward("the upload could not be stored");
                let (file, mut into) = Temp::create(dir).map_err(failed)?;
                let (mut size, mut head) = (0_u64, Vec::new());
                scan.until(&end, |part| {
                    size += part.len() as u64;
                    head.extend_from_slice(&part[..part.len().min(HEAD - head.len())]);
                    into.write_all(part).map_err(failed)
                })?;
                found = Some((filename.to_owned(), content_type, size, head, file));
            }
            (name, None) if name != file_field => {
                let text = scan.short(&end, TEXT)?;
                fields.push((name.to_owned(), String::from_utf8(text).map_err(|_| UNSURE)?));
            }
            _ => return Err(UNSURE),
        }
        match scan.exactly(2)?.as_slice() {
            b"\r\n" => {}
            b"--" => {
                let (filename, content_type, size, head, file) = found.ok_or(UNSURE)?;
                return Ok(Upload { filename, content_type, size, head, fields, file });
            }
            _ => return Err(UNSURE),
        }
    }
    Err(UNSURE)
}

/// `detect` of `app/core/file_signature.py`: what a file is by its first bytes.
#[must_use]
pub fn signature(head: &[u8]) -> Option<&'static str> {
    let skip = |set: &[u8]| &head[head.iter().position(|b| !set.contains(b)).unwrap_or(head.len())..];
    let stripped = skip(b"\x00\xef\xbb\xbf \t\r\n");
    let brand = head.get(8..12).unwrap_or_default();
    let is = |start: &[u8]| head.starts_with(start);
    Some(match () {
        () if head.is_empty() => return None,
        () if stripped.starts_with(b"%PDF-") => "pdf",
        () if is(b"\x89PNG\r\n\x1a\n") => "png",
        () if is(b"\xff\xd8\xff") => "jpeg",
        () if is(b"GIF87a") || is(b"GIF89a") => "gif",
        () if is(b"RIFF") && brand == b"WEBP" => "webp",
        () if head.get(4..8) == Some(b"ftyp")
            && [b"heic", b"heix", b"hevc", b"heim", b"hevx", b"heis", b"hevm"].iter().any(|one| brand == *one) =>
        {
            "heic"
        }
        () if head.get(4..8) == Some(b"ftyp")
            && [b"mif1", b"msf1", b"avif", b"avis"].iter().any(|one| brand == *one) =>
        {
            "heif"
        }
        () if is(b"II*\x00") || is(b"MM\x00*") => "tiff",
        () if is(b"PK\x03\x04") || is(b"PK\x05\x06") || is(b"PK\x07\x08") => "zip",
        () if is(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") => "ole",
        () if stripped.starts_with(b"ISO-10303-21") => "ifc",
        () if is(b"AC") && head.get(2..6).is_some_and(|v| v.iter().all(u8::is_ascii_digit)) => "dwg",
        () if skip(b" \t\r\n\xef\xbb\xbf").starts_with(b"0\n")
            || skip(b" \t\r\n\xef\xbb\xbf").starts_with(b"999\n") =>
        {
            "dxf"
        }
        () if is(b"glTF") => "glb",
        () if stripped.starts_with(b"<?xml")
            || stripped.starts_with(b"<") && stripped[..stripped.len().min(256)].contains(&b'>') =>
        {
            "xml"
        }
        () => return None,
    })
}

/// `read_limit(key)` of `app/core/upload_limits.py`: the administrator's limit, or `default`.
pub fn limit(storage: &Storage, key: &str, default: u64, least: u64) -> Result<u64, Stop> {
    let stored = match fs::read(&storage.limits_file) {
        Ok(text) => {
            serde_json::from_slice::<serde_json::Value>(&text).map_err(|_| Stop::Forward("unreadable upload limits"))?
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => serde_json::Value::Null,
        Err(_) => return Err(Stop::Forward("unreadable upload limits")),
    };
    let set = stored.get(key).and_then(serde_json::Value::as_u64).filter(|value| *value >= least);
    let most = 4 * 1024 * 1024 * 1024;
    let upper = if storage.ceiling > 0 { storage.ceiling.min(most) } else { most };
    Ok(set.unwrap_or(default).min(upper))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn form(parts: &[(&str, &[u8])]) -> Vec<u8> {
        let mut body = Vec::new();
        for (headers, data) in parts {
            body.extend_from_slice(format!("--xYz\r\n{headers}\r\n\r\n").as_bytes());
            body.extend_from_slice(data);
            body.extend_from_slice(b"\r\n");
        }
        body.extend_from_slice(b"--xYz--\r\n");
        body
    }

    const FILE: &str =
        "Content-Disposition: form-data; name=\"file\"; filename=\"a b.pdf\"\r\nContent-Type: application/pdf";

    #[tokio::test]
    async fn reads_a_file_larger_than_a_piece_and_leaves_nothing_behind() {
        let dir = std::env::temp_dir().join(format!("oe-upload-{}", uuid::Uuid::new_v4()));
        let data: Vec<u8> = b"%PDF-".iter().copied().chain((0..200_000_u32).map(|n| (n % 251) as u8)).collect();
        let body = form(&[("Content-Disposition: form-data; name=\"note\"", b"hi"), (FILE, &data)]);
        let upload = read_form(body.as_slice(), "xYz", "file", &dir).unwrap();
        assert_eq!((upload.filename.as_str(), upload.size, upload.field("note")), ("a b.pdf", 200_005, Some("hi")));
        assert_eq!(fs::read(upload.file.path()).unwrap(), data);
        let mut placed = upload.place(&dir.join("to"), "one").await.unwrap();
        assert!(upload.place(&dir.join("to"), "one").await.is_err(), "nothing is written over");
        for bad in ["../one", "a:b", ".one", ""] {
            assert!(upload.place(&dir.join("to"), bad).await.is_err(), "{bad}");
        }
        drop(upload.place(&dir.join("to"), "undone").await.unwrap());
        assert!(!dir.join("to/undone").exists(), "a file without a commit is taken away");
        placed.keep();
        drop((placed, upload));
        assert_eq!(fs::read(dir.join("to/one")).unwrap(), data);
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 1);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn an_unusual_form_is_left_to_python() {
        let dir = std::env::temp_dir().join(format!("oe-upload-{}", uuid::Uuid::new_v4()));
        for body in [
            form(&[("Content-Disposition: form-data; name=\"other\"", b"x")]),
            form(&[(FILE, b"1"), (FILE, b"2")]),
            form(&[("Content-Disposition: form-data; name=\"file\"; filename=\"a\\\"b\"", b"1")]),
            form(&[(FILE, b"1")])[..40].to_vec(),
        ] {
            assert!(read_form(body.as_slice(), "xYz", "file", &dir).is_err());
        }
        assert_eq!(fs::read_dir(&dir).map(Iterator::count).unwrap_or(0), 0);
        assert_eq!(boundary("multipart/form-data; boundary=xYz"), Some("xYz"));
        assert_eq!(boundary("application/json"), None);
    }

    #[test]
    fn knows_files_by_their_first_bytes() {
        assert_eq!(signature(b"\xef\xbb\xbf%PDF-1.7"), Some("pdf"));
        assert_eq!(signature(b"plain text"), None);
        assert_eq!(signature(b""), None);
        assert_eq!(signature(b"<a>"), Some("xml"));
    }
}
