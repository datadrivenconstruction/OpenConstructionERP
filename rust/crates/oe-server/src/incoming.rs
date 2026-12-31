//! The body of an upload: spooled to disk while it is read here, and played again to Python when
//! this server leaves the request to it after all.

use std::{
    fs::File,
    io::{self, Read, Write},
    path::Path,
    sync::Once,
};

use axum::body::{Body, Bytes};
use futures_util::{StreamExt, stream};
use http_body_util::BodyExt;
use oe_core::{
    Stop, Upload,
    upload::{self, Temp},
};

const PIECE: usize = 64 * 1024;
const LOST: Stop = Stop::Forward("the upload could not be stored");

pub struct Incoming {
    /// What is on disk already, and how much of it is certain to be there.
    spooled: Option<(Temp, u64)>,
    /// Read from the caller and not on disk.
    pending: Bytes,
    /// What the caller has still to send.
    left: Option<Body>,
    /// The caller has gone while sending.
    pub cut: bool,
}

impl Incoming {
    pub fn new(body: Body) -> Self {
        Self { spooled: None, pending: Bytes::new(), left: Some(body), cut: false }
    }

    /// Nothing of the body has been taken from the caller.
    pub fn unread(&self) -> bool {
        self.spooled.is_none()
    }

    /// The body that is still unread.
    pub fn rest(self) -> Body {
        self.left.unwrap_or_else(Body::empty)
    }

    /// Write the whole body to a file in `dir`, a piece at a time.
    async fn spool(&mut self, dir: &Path) -> Result<(), Stop> {
        static SWEPT: Once = Once::new();
        if !SWEPT.is_completed() {
            let spool = dir.to_owned();
            tokio::task::spawn_blocking(move || SWEPT.call_once(|| upload::sweep(&spool)));
        }
        let (temp, mut file) = Temp::create(dir).map_err(|_| LOST)?;
        self.spooled = Some((temp, 0));
        while let Some(body) = self.left.as_mut() {
            let Some(frame) = body.frame().await else { break };
            let Ok(frame) = frame else {
                self.cut = true;
                return Err(Stop::Forward("the request was cut short"));
            };
            let Ok(piece) = frame.into_data() else { continue };
            self.pending = piece.clone();
            let written = tokio::task::spawn_blocking(move || file.write_all(&piece).map(|()| (file, piece.len())));
            let (back, length) = written.await.map_err(|_| LOST)?.map_err(|_| LOST)?;
            file = back;
            self.pending = Bytes::new();
            if let Some((_, all)) = self.spooled.as_mut() {
                *all += length as u64;
            }
        }
        self.left = None;
        Ok(())
    }

    /// Spool the body and read its form. The form is kept in `dir` as well.
    pub async fn form(&mut self, dir: &Path, boundary: &str, field: &'static str) -> Result<Upload, Stop> {
        self.spool(dir).await?;
        let path = self.spooled.as_ref().ok_or(LOST)?.0.path().to_owned();
        let (dir, boundary) = (dir.to_owned(), boundary.to_owned());
        let read = tokio::task::spawn_blocking(move || {
            upload::read_form(File::open(path).map_err(|_| LOST)?, &boundary, field, &dir)
        });
        read.await.map_err(|_| LOST)?
    }

    /// The body as the caller sent it. The temporary file is gone when this returns, its bytes are
    /// read from the handle that is held open.
    pub fn again(self) -> io::Result<Body> {
        let Self { spooled, pending, left, .. } = self;
        let Some((temp, length)) = spooled else { return Ok(left.unwrap_or_else(Body::empty)) };
        let file = File::open(temp.path())?;
        let first = stream::unfold(Some(file.take(length)), |file| async move {
            let mut file = file?;
            let read = tokio::task::spawn_blocking(move || {
                let mut piece = vec![0; PIECE];
                let got = file.read(&mut piece)?;
                piece.truncate(got);
                Ok::<_, io::Error>((piece, file))
            });
            match read.await.map_err(io::Error::other).and_then(|read| read) {
                Ok((piece, _)) if piece.is_empty() => None,
                Ok((piece, file)) => Some((Ok(Bytes::from(piece)), Some(file))),
                Err(error) => Some((Err(error), None)),
            }
        });
        let middle = stream::iter((!pending.is_empty()).then(|| Ok(pending)));
        let last = left.unwrap_or_else(Body::empty).into_data_stream();
        let last = last.map(|piece| piece.map_err(io::Error::other));
        Ok(Body::from_stream(first.chain(middle).chain(last)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn python_gets_the_same_bytes_again() {
        let dir = std::env::temp_dir().join(format!("oe-incoming-{}", uuid::Uuid::new_v4()));
        let sent = vec![7_u8; 3 * PIECE + 5];
        let mut incoming = Incoming::new(Body::from(sent.clone()));
        assert!(incoming.form(&dir, "none", "file").await.is_err());
        let again = incoming.again().unwrap().collect().await.unwrap().to_bytes();
        assert_eq!(again.as_ref(), sent.as_slice());
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 0);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
