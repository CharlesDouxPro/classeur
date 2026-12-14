//! Les empreintes SHA-256, en parallèle, reprises telles quelles quand un fichier n'a pas bougé.
//!
//! Un fichier « n'a pas bougé » si sa taille, ses dates de modification et de changement d'état,
//! son inode et son disque sont ceux qu'on connaît : la date de changement d'état (`ctime`)
//! trahit aussi une réécriture qui a remis l'ancienne date de modification (`cp -p`, `rsync -t`).

use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};

use rayon::prelude::*;
use sha2::{Digest, Sha256};

const CHUNK_BYTES: usize = 256 * 1024;

/// De quoi voir si un fichier a bougé.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Stamp {
    pub size: u64,
    pub mtime_ns: i64,
    pub ctime_ns: i64,
    pub inode: u64,
    pub dev: u64,
}

/// Un fichier : son état, et l'empreinte de son contenu.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Hashed {
    pub stamp: Stamp,
    pub sha256: String,
}

/// Un fichier qui n'a pas pu être lu.
#[derive(Debug)]
pub struct Failure {
    pub path: PathBuf,
    pub error: io::Error,
}

/// L'état et l'empreinte de chaque fichier de *paths*, dans l'ordre. `known[i]` est ce qu'on
/// savait de `paths[i]` : son empreinte est reprise si l'état n'a pas changé, sans relire.
///
/// L'erreur rendue est celle du premier fichier illisible, dans l'ordre de *paths*.
pub fn stat_and_hash(paths: &[PathBuf], known: &[Option<Hashed>]) -> Result<Vec<Hashed>, Failure> {
    assert_eq!(
        paths.len(),
        known.len(),
        "un état connu (ou rien) par fichier"
    );
    let results: Vec<io::Result<Hashed>> = crate::on_disk_threads(|| {
        paths
            .par_iter()
            .zip(known)
            .map(|(path, known)| stat_or_hash(path, known.as_ref()))
            .collect()
    });
    results
        .into_iter()
        .zip(paths)
        .map(|(result, path)| {
            result.map_err(|error| Failure {
                path: path.clone(),
                error,
            })
        })
        .collect()
}

/// L'état de *path* (le lien suivi).
pub fn stamp(path: &Path) -> io::Result<Stamp> {
    Ok(stamp_of(&fs::metadata(path)?))
}

fn stat_or_hash(path: &Path, known: Option<&Hashed>) -> io::Result<Hashed> {
    let stamp = stamp(path)?;
    if let Some(known) = known.filter(|known| known.stamp == stamp) {
        return Ok(known.clone());
    }
    hash(path)
}

/// Lit *path* et rend son empreinte, avec l'état pris sur le fichier ouvert : si le fichier
/// change pendant la lecture, l'état enregistré est l'ancien, et il sera relu la prochaine fois.
pub fn hash(path: &Path) -> io::Result<Hashed> {
    let mut file = crate::open_regular(path)?;
    let stamp = stamp_of(&file.metadata()?);
    let mut digest = Sha256::new();
    let mut chunk = vec![0; CHUNK_BYTES];
    loop {
        match file.read(&mut chunk) {
            Ok(0) => break,
            Ok(read) => digest.update(&chunk[..read]),
            Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
            Err(error) => return Err(error),
        }
    }
    Ok(Hashed {
        stamp,
        sha256: format!("{:x}", digest.finalize()),
    })
}

#[cfg(unix)]
fn stamp_of(meta: &fs::Metadata) -> Stamp {
    use std::os::unix::fs::MetadataExt;
    const NS: i64 = 1_000_000_000;
    Stamp {
        size: meta.len(),
        // une date hors de 1678–2262 (archive, clé FAT) sature au lieu de déborder
        mtime_ns: meta
            .mtime()
            .saturating_mul(NS)
            .saturating_add(meta.mtime_nsec()),
        ctime_ns: meta
            .ctime()
            .saturating_mul(NS)
            .saturating_add(meta.ctime_nsec()),
        inode: meta.ino(),
        dev: meta.dev(),
    }
}

/// Sans inode stable dans la bibliothèque standard (Windows) : taille et dates seulement, la date
/// de création tenant lieu de `ctime`, comme `st_ctime` en Python sous Windows. Un fichier réécrit
/// en gardant sa taille et sa date de modification y garde donc son ancienne empreinte, comme
/// avec l'ancien code Python ; le parcours, lui, ne fait jamais confiance à un état sans inode.
#[cfg(not(unix))]
fn stamp_of(meta: &fs::Metadata) -> Stamp {
    use std::time::{SystemTime, UNIX_EPOCH};
    let nanos = |time: io::Result<SystemTime>| {
        let since = time
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .unwrap_or_default();
        i64::try_from(since.as_nanos()).unwrap_or(i64::MAX)
    };
    Stamp {
        size: meta.len(),
        mtime_ns: nanos(meta.modified()),
        ctime_ns: nanos(meta.created()),
        inode: 0,
        dev: 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ABC: &str = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";

    #[test]
    fn hashes_the_content() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("a.txt");
        fs::write(&path, "abc").unwrap();
        let hashed = stat_and_hash(&[path], &[None]).unwrap();
        assert_eq!(hashed[0].sha256, ABC);
        assert_eq!(hashed[0].stamp.size, 3);
    }

    #[test]
    fn an_unchanged_file_is_not_read_again() {
        let tmp = tempfile::tempdir().unwrap();
        let path = tmp.path().join("a.txt");
        fs::write(&path, "abc").unwrap();
        let first = hash(&path).unwrap();
        let known = Hashed {
            sha256: "déjà connue".into(),
            ..first
        };

        let again = stat_and_hash(std::slice::from_ref(&path), &[Some(known.clone())]).unwrap();
        assert_eq!(again[0], known);

        fs::write(&path, "abd").unwrap(); // même taille, contenu et dates changés
        let changed = stat_and_hash(&[path], &[Some(known)]).unwrap();
        assert_ne!(changed[0].sha256, "déjà connue");
        assert_ne!(changed[0].sha256, ABC);
    }

    #[test]
    fn the_first_unreadable_file_is_reported() {
        let tmp = tempfile::tempdir().unwrap();
        let good = tmp.path().join("a.txt");
        fs::write(&good, "abc").unwrap();
        let paths = [
            good,
            tmp.path().join("absent-1"),
            tmp.path().join("absent-2"),
        ];
        let failure = stat_and_hash(&paths, &[None, None, None]).unwrap_err();
        assert_eq!(failure.path, paths[1]);
        assert_eq!(failure.error.kind(), io::ErrorKind::NotFound);
    }
}
