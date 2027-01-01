//! Stored files as the Python server keeps and sends them.
//!
//! Python states where its files are (`storage` in its export). Whatever is not plain (another
//! backend, a link, a path out of the root, a file that is not there) is left to Python.

use std::{
    fs::File,
    io::{self, Read, Seek, SeekFrom},
    path::{Component, Path, PathBuf},
    pin::Pin,
    time::{SystemTime, UNIX_EPOCH},
};

use futures_util::{Stream, stream};
use http::{HeaderMap, HeaderName, HeaderValue, StatusCode, header};
use md5::{Digest, Md5};
use serde::Deserialize;
use time::OffsetDateTime;
use unicode_normalization::{UnicodeNormalization, char::canonical_combining_class};

use crate::{Ctx, Stop};

/// The file in the data directory that proves that both servers see the same one.
const MARKER: &str = ".oe-storage-id";
/// As in `FileResponse` of Starlette.
const CHUNK: usize = 64 * 1024;
/// Directories below a data root that every project shares, as `SHARED_BLOB_DIRS` of Python.
const SHARED: &[&[&str]] = &[
    &["dwg_uploads"],
    &["takeoff_documents"],
    &["uploads", "demo"],
    &["uploads", "_shared"],
    &["uploads", "punchlist", "photos"],
    &["uploads", "property_dev", "portal", "kyc"],
];

/// Where Python keeps files, see `backend/app/core/storage_export.py`.
#[derive(Debug, Clone, Deserialize)]
pub struct Storage {
    /// `local` or `s3`, for what goes through `get_storage_backend()`.
    pub backend: String,
    /// `resolve_data_dir()`.
    pub data_dir: String,
    /// The working directory's `uploads`, which older releases wrote to.
    pub cwd_uploads: String,
    /// `safe_data_roots()`.
    pub roots: Vec<String>,
    /// What [`MARKER`] in the data directory holds.
    pub marker: String,
    /// Where `upload_limits.json` is.
    pub limits_file: String,
    /// `max_request_body_bytes`, 0 for none.
    pub ceiling: u64,
    /// The public demo takes no upload.
    pub block_uploads: bool,
}

/// The storage of this installation, when this server is certain to see the same files.
pub fn storage(ctx: &Ctx) -> Result<&Storage, Stop> {
    let storage = ctx.state.settings.storage.as_ref().ok_or(Stop::Forward("Python has not told where files are"))?;
    let seen = std::fs::read_to_string(Path::new(&storage.data_dir).join(MARKER));
    if storage.marker.is_empty() || !seen.is_ok_and(|seen| seen.trim() == storage.marker) {
        return Err(Stop::Forward("the data directory of Python is not seen here"));
    }
    Ok(storage)
}

impl Storage {
    /// `module_uploads_dir(*parts)`: where writes go.
    #[must_use]
    pub fn uploads(&self) -> PathBuf {
        Path::new(&self.data_dir).join("uploads")
    }

    /// `upload_read_roots()`: the uploads of the data directory, then those of earlier releases.
    #[must_use]
    pub fn upload_roots(&self) -> [PathBuf; 2] {
        [self.uploads(), PathBuf::from(&self.cwd_uploads)]
    }

    /// `find_existing_upload(relative)`: the file of a stored path below the upload roots.
    pub fn upload(&self, relative: &str) -> Result<PathBuf, Stop> {
        first(&self.upload_roots(), relative)
    }

    /// The blob of a storage key, for a route that reads through `get_storage_backend()`.
    pub fn blob(&self, key: &str) -> Result<PathBuf, Stop> {
        if self.backend != "local" {
            return Err(Stop::Forward("files that are not on this machine"));
        }
        let roots: Vec<PathBuf> = std::iter::once(&self.data_dir).chain(&self.roots).map(PathBuf::from).collect();
        first(&roots, key)
    }

    /// The first step of `_resolve_photo_blob`: the file of an absolute path below a data root and in a
    /// directory of the project. A file that has moved since is looked for by Python.
    pub fn as_stored(&self, raw: &str, project: &str) -> Result<PathBuf, Stop> {
        let roots: Vec<PathBuf> = self.roots.iter().map(PathBuf::from).collect();
        absolute(&roots, Path::new(raw), project)
    }

    /// Where Python looks for a stored path, in its order.
    fn bases(&self) -> Vec<PathBuf> {
        let uploads = self.upload_roots();
        let parents = uploads.iter().filter_map(|root| root.parent().map(Path::to_path_buf));
        uploads.iter().cloned().chain(parents).chain(self.roots.iter().map(PathBuf::from)).collect()
    }

    /// `project_stored_file(raw, project)`: the file a row of the project names, relative or
    /// absolute, only from a directory of that project or one every project shares.
    pub fn of_project(&self, raw: &str, project: &str) -> Result<PathBuf, Stop> {
        // The uploads in use come first, so that an older copy is not served in their place.
        let bases = self.bases();
        let stored = Path::new(raw);
        if stored.is_absolute() {
            return absolute(&bases, stored, project);
        }
        if !plain(raw) {
            return Err(Stop::Forward("a stored path that is not plain"));
        }
        for base in &bases {
            let file = base.join(stored);
            if file.is_file() {
                // Python looks on for a file of the project; where the first is not one, it decides.
                let relative = self.roots.iter().find_map(|root| file.strip_prefix(root).ok()?.to_str());
                return match relative.is_some_and(|relative| in_scope(relative, project)) {
                    true => first(std::slice::from_ref(base), raw),
                    false => Err(Stop::Forward("a file that may not be the project's")),
                };
            }
        }
        Err(Stop::Forward("no such file here"))
    }
}

/// The file of an absolute path, from the first base below which it is the project's.
fn absolute(bases: &[PathBuf], stored: &Path, project: &str) -> Result<PathBuf, Stop> {
    for base in bases {
        let Some(relative) = stored.strip_prefix(base).ok().and_then(Path::to_str) else { continue };
        if in_scope(relative, project) {
            return first(std::slice::from_ref(base), relative);
        }
    }
    Err(Stop::Forward("a stored path outside the data directories"))
}

fn in_scope(relative: &str, project: &str) -> bool {
    let parts: Vec<String> = relative.split('/').map(str::to_lowercase).collect();
    let dirs = &parts[..parts.len().saturating_sub(1)];
    let own = project.to_lowercase();
    dirs.contains(&own)
        || SHARED.iter().any(|shared| dirs.len() >= shared.len() && dirs.iter().zip(*shared).all(|(a, b)| a == b))
}

/// A relative path that names a file below a root and nothing else: no `..`, no drive, no backslash,
/// no hidden name.
fn plain(relative: &str) -> bool {
    !relative.is_empty()
        && !relative.contains(['\\', ':', '\0'])
        && !relative.starts_with('/')
        && !relative.ends_with('/')
        && Path::new(relative).components().all(|part| matches!(part, Component::Normal(_)))
        && relative.split('/').all(|part| !part.starts_with('.'))
}

/// The first root that holds the file. A link below a root, and a file that is nowhere, is for Python.
fn first(roots: &[PathBuf], relative: &str) -> Result<PathBuf, Stop> {
    if !plain(relative) {
        return Err(Stop::Forward("a stored path that is not plain"));
    }
    for root in roots {
        let Ok(root) = root.canonicalize() else { continue };
        let named = root.join(relative);
        let Ok(found) = named.canonicalize() else { continue };
        if found != named {
            return Err(Stop::Forward("a link in a stored path"));
        }
        if found.is_file() {
            return Ok(found);
        }
    }
    Err(Stop::Forward("no such file here"))
}

/// Python's `guess_type` for the endings every system agrees on.
#[must_use]
pub fn media_type(name: &str) -> Option<&'static str> {
    let (_, ending) = name.rsplit_once('.')?;
    Some(match ending.to_ascii_lowercase().as_str() {
        "pdf" => "application/pdf",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "svg" => "image/svg+xml",
        "tif" | "tiff" => "image/tiff",
        "txt" => "text/plain",
        "csv" => "text/csv",
        "json" => "application/json",
        "zip" => "application/zip",
        "mp4" => "video/mp4",
        _ => return None,
    })
}

/// `urllib.parse.quote`; `keep` is what stays beside letters, digits and `_.-~`.
fn quote(text: &str, keep: &[u8]) -> String {
    text.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"_.-~".contains(&b) || keep.contains(&b) {
                char::from(b).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

/// `attachment_disposition` of `app/core/content_disposition.py`.
#[must_use]
pub fn disposition(name: &str, inline: bool) -> String {
    let ascii: String = name
        .nfkd()
        .filter(|c| canonical_combining_class(*c) == 0)
        .map(|c| if c.is_ascii() && !c.is_ascii_control() && !r#"<>:"/\|?*"#.contains(c) { c } else { '_' })
        .collect();
    let ascii = ascii.trim();
    let ascii = if ascii.chars().any(|c| c.is_ascii_alphanumeric()) { ascii } else { "download" };
    let kind = if inline { "inline" } else { "attachment" };
    format!("{kind}; filename=\"{ascii}\"; filename*=UTF-8''{}", quote(name, b""))
}

/// What `FileResponse(filename=name)` writes, which is another form than [`disposition`].
#[must_use]
pub fn filename_disposition(name: &str) -> String {
    let quoted = quote(name, b"/");
    if quoted == name {
        format!("attachment; filename=\"{name}\"")
    } else {
        format!("attachment; filename*=utf-8''{quoted}")
    }
}

/// An answer that is a file or a download, from a route added with `Module::download`.
pub struct Download {
    source: Source,
    media_type: String,
    headers: Vec<(HeaderName, HeaderValue)>,
}

enum Source {
    /// Sent as Starlette's `FileResponse` sends it: length, tag, ranges.
    File(PathBuf),
    /// `Response(content=...)`: with a length, compressed like any answer.
    Whole(Vec<u8>),
    /// `StreamingResponse`: without a length.
    Streamed(Vec<u8>),
    /// `StreamingResponse` of a stored file with its length: no tag, no ranges.
    Blob(PathBuf),
}

/// The bytes of an answer as they are sent.
pub enum Payload {
    Whole(Vec<u8>),
    Stream(Pin<Box<dyn Stream<Item = io::Result<Vec<u8>>> + Send>>),
}

/// A download as it goes out.
pub struct Sent {
    pub status: StatusCode,
    pub headers: HeaderMap,
    pub payload: Payload,
    /// Whether the server may compress it, as Python does with an answer of known length.
    pub compresses: bool,
}

/// Whether Python compresses an answer of this content type.
#[must_use]
pub fn compressible(content_type: &[u8]) -> bool {
    let kind = content_type.split(|byte| *byte == b';').next().unwrap_or_default().trim_ascii().to_ascii_lowercase();
    matches!(
        kind.as_slice(),
        [b't', b'e', b'x', b't', b'/', ..]
            | b"application/json"
            | b"application/javascript"
            | b"application/xml"
            | b"application/manifest+json"
            | b"application/x-ndjson"
            | b"image/svg+xml"
    )
}

impl Download {
    fn of(source: Source, media_type: &str) -> Self {
        Self { source, media_type: media_type.to_owned(), headers: Vec::new() }
    }

    /// `FileResponse(path, media_type=...)`. A `text/...` type gets `; charset=utf-8` by itself.
    #[must_use]
    pub fn file(path: PathBuf, media_type: &str) -> Self {
        Self::of(Source::File(path), media_type)
    }

    /// `Response(content=..., media_type=...)`.
    #[must_use]
    pub fn whole(body: Vec<u8>, media_type: &str) -> Self {
        Self::of(Source::Whole(body), media_type)
    }

    /// `StreamingResponse(iter([...]), media_type=...)`.
    #[must_use]
    pub fn streamed(body: Vec<u8>, media_type: &str) -> Self {
        Self::of(Source::Streamed(body), media_type)
    }

    /// `StreamingResponse` of the bytes of a stored file, with `Content-Length`.
    #[must_use]
    pub fn blob(path: PathBuf, media_type: &str) -> Self {
        Self::of(Source::Blob(path), media_type)
    }

    /// A header of the route, such as `Content-Disposition` or `Cache-Control`.
    pub fn header(mut self, name: HeaderName, value: &str) -> Result<Self, Stop> {
        let value = HeaderValue::from_str(value).map_err(|_| Stop::Forward("an unusual header"))?;
        self.headers.push((name, value));
        Ok(self)
    }

    /// `asked` are the headers of the request. More than one range, a range Python refuses and a
    /// file that would be compressed are for Python.
    pub fn send(self, asked: &HeaderMap, gzip: bool) -> Result<Sent, Stop> {
        let Self { source, media_type, headers: own } = self;
        let mut kind = media_type;
        if kind.starts_with("text/") && !kind.to_ascii_lowercase().contains("charset=") {
            kind.push_str("; charset=utf-8");
        }
        let compresses = compressible(kind.as_bytes());
        let mut headers = HeaderMap::new();
        headers.insert(header::CONTENT_TYPE, value(&kind)?);
        headers.extend(own);
        let (path, plain) = match source {
            Source::Whole(body) => {
                return Ok(Sent { status: StatusCode::OK, headers, payload: Payload::Whole(body), compresses });
            }
            Source::Streamed(body) => {
                let payload = Payload::Stream(Box::pin(stream::iter([Ok(body)])));
                return Ok(Sent { status: StatusCode::OK, headers, payload, compresses: false });
            }
            Source::File(path) => (path, false),
            Source::Blob(path) => (path, true),
        };
        let lost = |_| Stop::Forward("a file that cannot be read");
        let mut file = open(&path).map_err(lost)?;
        let meta = file.metadata().map_err(lost)?;
        if !meta.is_file() {
            return Err(Stop::Forward("not a file"));
        }
        let size = meta.len();
        if gzip && compresses && size >= 1024 {
            return Err(Stop::Forward("a file that Python compresses"));
        }
        if plain {
            headers.insert(header::CONTENT_LENGTH, size.into());
            let payload = Payload::Stream(pieces(file, size));
            return Ok(Sent { status: StatusCode::OK, headers, payload, compresses: false });
        }
        let (tag, modified) = stamps(meta.modified().map_err(lost)?, size)?;
        headers.insert(header::ACCEPT_RANGES, HeaderValue::from_static("bytes"));
        headers.insert(header::LAST_MODIFIED, value(&modified)?);
        headers.insert(header::ETAG, value(&tag)?);
        let (mut status, mut start, mut length) = (StatusCode::OK, 0, size);
        let unchanged = |sent: &HeaderValue| *sent == *modified.as_str() || *sent == *tag.as_str();
        if let Some(range) = asked.get(header::RANGE)
            && asked.get(header::IF_RANGE).is_none_or(unchanged)
        {
            let (first, end) = range
                .to_str()
                .ok()
                .and_then(|range| one_range(range, size))
                .ok_or(Stop::Forward("a range that Python answers"))?;
            (status, start, length) = (StatusCode::PARTIAL_CONTENT, first, end - first);
            headers.insert(header::CONTENT_RANGE, value(&format!("bytes {first}-{}/{size}", end - 1))?);
        }
        headers.insert(header::CONTENT_LENGTH, length.into());
        file.seek(SeekFrom::Start(start)).map_err(lost)?;
        Ok(Sent { status, headers, payload: Payload::Stream(pieces(file, length)), compresses: false })
    }
}

fn value(text: &str) -> Result<HeaderValue, Stop> {
    HeaderValue::from_str(text).map_err(|_| Stop::Forward("an unusual header"))
}

/// Open a file whose path has been checked. A link put in its place since then is not followed.
fn open(path: &Path) -> io::Result<File> {
    if std::fs::symlink_metadata(path)?.file_type().is_symlink() {
        return Err(io::Error::from(io::ErrorKind::InvalidInput));
    }
    File::open(path)
}

/// The bytes of a file, a piece at a time.
fn pieces(file: File, length: u64) -> Pin<Box<dyn Stream<Item = io::Result<Vec<u8>>> + Send>> {
    Box::pin(stream::unfold(Some((file, length)), |state| async move {
        let (mut file, left) = state.filter(|(_, left)| *left > 0)?;
        let read = tokio::task::spawn_blocking(move || {
            let mut piece = vec![0; usize::try_from(left).map_or(CHUNK, |left| left.min(CHUNK))];
            let got = file.read(&mut piece)?;
            if got == 0 {
                return Err(io::Error::from(io::ErrorKind::UnexpectedEof));
            }
            piece.truncate(got);
            Ok((piece, file))
        });
        match read.await.map_err(io::Error::other).and_then(|read| read) {
            Ok((piece, file)) => {
                let left = left - piece.len() as u64;
                Some((Ok(piece), Some((file, left))))
            }
            // The stream ends with the error, so that the caller sees a cut answer.
            Err(error) => Some((Err(error), None)),
        }
    }))
}

/// `ETag` and `Last-Modified` of `FileResponse`: the md5 of `str(st_mtime) + "-" + str(st_size)`.
fn stamps(modified: SystemTime, size: u64) -> Result<(String, String), Stop> {
    let odd = Stop::Forward("an unusual time of a file");
    let since = modified.duration_since(UNIX_EPOCH).map_err(|_| Stop::Forward("an unusual time of a file"))?;
    // As CPython makes `st_mtime`; `{:?}` writes such a number as Python does.
    let mtime = since.as_secs() as f64 + f64::from(since.subsec_nanos()) * 1e-9;
    let digest = Md5::digest(format!("{mtime:?}-{size}"));
    let tag: String = digest.iter().map(|byte| format!("{byte:02x}")).collect();
    // `formatdate` rounds to microseconds first.
    let rounded = (mtime.fract() * 1e6).round_ties_even() >= 1e6;
    let seconds = mtime.trunc() as i64 + i64::from(rounded);
    let at = OffsetDateTime::from_unix_timestamp(seconds).map_err(|_| odd)?;
    let weekday = at.weekday().to_string();
    let month = at.month().to_string();
    let date = format!(
        "{}, {:02} {} {:04} {:02}:{:02}:{:02} GMT",
        &weekday[..3],
        at.day(),
        &month[..3],
        at.year(),
        at.hour(),
        at.minute(),
        at.second()
    );
    Ok((format!("\"{tag}\""), date))
}

/// The one range of a plain `Range` header as `(start, end)`, `end` excluded. `None` for every
/// other form, which includes each one Python refuses.
fn one_range(header: &str, size: u64) -> Option<(u64, u64)> {
    let (first, last) = header.strip_prefix("bytes=")?.split_once('-')?;
    let number = |text: &str| {
        (text.len() < 19 && !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit()))
            .then(|| text.parse::<u64>().ok())
            .flatten()
    };
    let (start, end) = match (first.is_empty(), last.is_empty()) {
        (true, false) => (size.saturating_sub(number(last)?), size),
        (false, true) => (number(first)?, size),
        (false, false) => {
            let last = number(last)?;
            (number(first)?, if last < size { last + 1 } else { size })
        }
        (true, true) => return None,
    };
    (start < size && start < end).then_some((start, end))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_plain_paths_name_a_file() {
        assert!(plain("correspondence/attachments/a__b c.pdf"));
        for bad in ["", "/etc/passwd", "a/../b", "..", "a\\b", "C:/x", "a/.hidden", "./a", "a/", "a\0"] {
            assert!(!plain(bad), "{bad:?}");
        }
    }

    #[test]
    fn a_project_sees_its_own_and_the_shared_directories() {
        assert!(in_scope("uploads/P1/x.pdf", "p1"));
        assert!(in_scope("uploads/punchlist/photos/x.jpg", "p1"));
        assert!(!in_scope("uploads/p2/x.pdf", "p1"));
        assert!(!in_scope("p1", "p1"));
    }

    #[cfg(unix)]
    #[test]
    fn a_link_and_a_way_out_are_not_served() {
        let root = std::env::temp_dir().join(format!("oe-files-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(root.join("in")).unwrap();
        std::fs::write(root.join("secret"), "s").unwrap();
        std::fs::write(root.join("in/file"), "f").unwrap();
        std::os::unix::fs::symlink(root.join("secret"), root.join("in/link")).unwrap();
        let roots = [root.join("in")];
        assert!(first(&roots, "file").is_ok());
        for bad in ["link", "../secret", "gone"] {
            assert!(first(&roots, bad).is_err(), "{bad}");
        }
        std::fs::remove_dir_all(root).unwrap();
    }

    #[cfg(unix)]
    fn stated(data: &Path, cwd: &Path) -> Storage {
        let text = |path: &Path| path.to_str().unwrap().to_owned();
        Storage {
            backend: "local".into(),
            data_dir: text(data),
            cwd_uploads: text(&cwd.join("uploads")),
            roots: vec![text(data)],
            marker: String::new(),
            limits_file: String::new(),
            ceiling: 0,
            block_uploads: false,
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_stored_file_comes_from_the_uploads_in_use() {
        let root = std::env::temp_dir().join(format!("oe-files-{}", uuid::Uuid::new_v4()));
        let (data, cwd) = (root.join("data"), root.join("cwd"));
        for base in [&data, &cwd] {
            std::fs::create_dir_all(base.join("uploads/p1")).unwrap();
            std::fs::write(base.join("uploads/p1/a.jpg"), "a").unwrap();
        }
        let root = root.canonicalize().unwrap();
        let (data, cwd) = (root.join("data"), root.join("cwd"));
        let storage = stated(&data, &cwd);
        let current = data.join("uploads/p1/a.jpg");
        assert_eq!(storage.of_project("p1/a.jpg", "p1").ok(), Some(current.clone()));
        assert!(storage.of_project("p1/a.jpg", "p2").is_err());
        let path = |file: &Path| file.to_str().unwrap().to_owned();
        assert_eq!(storage.as_stored(&path(&current), "p1").ok(), Some(current.clone()));
        assert!(storage.as_stored(&path(&current), "p2").is_err());
        let older = path(&cwd.join("uploads/p1/a.jpg"));
        assert!(storage.of_project(&older, "p1").is_ok());
        assert!(storage.as_stored(&older, "p1").is_err(), "not a data root");
        let around = path(&data.join("uploads/p1/../p1/a.jpg"));
        assert!(storage.as_stored(&around, "p1").is_err());
        std::fs::remove_dir_all(root).unwrap();
    }

    // The expected values come from the Python functions.
    #[test]
    fn names_as_python_writes_them() {
        for (name, ascii, encoded) in [
            ("Plan Süd (1).pdf", "Plan Sud (1).pdf", "Plan%20S%C3%BCd%20%281%29.pdf"),
            ("图纸.pdf", "__.pdf", "%E5%9B%BE%E7%BA%B8.pdf"),
            ("a\"b;c.txt", "a_b;c.txt", "a%22b%3Bc.txt"),
            ("ﬁle½.csv", "file1_2.csv", "%EF%AC%81le%C2%BD.csv"),
        ] {
            let expected = format!("attachment; filename=\"{ascii}\"; filename*=UTF-8''{encoded}");
            assert_eq!(disposition(name, false), expected);
        }
        assert_eq!(filename_disposition("a.pdf"), "attachment; filename=\"a.pdf\"");
        assert_eq!(filename_disposition("a b.pdf"), "attachment; filename*=utf-8''a%20b.pdf");
    }

    #[test]
    fn tags_and_dates_as_python_writes_them() {
        for (secs, nanos, size, date, tag) in [
            (1_767_225_600, 0, 5, "Thu, 01 Jan 2026 00:00:00 GMT", "c4c3fce7023ef61ff13079a506782510"),
            (
                1_767_225_600,
                123_456_789,
                1_048_576,
                "Thu, 01 Jan 2026 00:00:00 GMT",
                "a5dcdaf3ac139789687024a8e2904d0c",
            ),
            (1_700_000_000, 999_999_999, 0, "Tue, 14 Nov 2023 22:13:21 GMT", "d5c01c141751b5d6042799d46a5ebcb5"),
        ] {
            let stamped = stamps(UNIX_EPOCH + std::time::Duration::new(secs, nanos), size).unwrap();
            assert_eq!(stamped, (format!("\"{tag}\""), date.to_owned()));
        }
    }

    #[test]
    fn one_plain_range() {
        for (header, range) in [
            ("bytes=0-3", Some((0, 4))),
            ("bytes=4-", Some((4, 10))),
            ("bytes=-3", Some((7, 10))),
            ("bytes=-30", Some((0, 10))),
            ("bytes=2-99", Some((2, 10))),
            ("bytes=10-", None),
            ("bytes=5-4", None),
            ("bytes=0-1,3-4", None),
            ("bytes=-", None),
            ("items=0-1", None),
        ] {
            assert_eq!(one_range(header, 10), range, "{header}");
        }
    }
}
