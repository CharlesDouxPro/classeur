//! Le module Python `classeur_core`. Le GIL est rendu pendant tout le travail sur le disque.

use std::path::PathBuf;

use pyo3::exceptions::{PyOSError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyTuple;

use crate::hash::{self, Failure, Hashed, Stamp};
use crate::{rules, walk};

/// (taille, mtime_ns, ctime_ns, inode, appareil, sha256), comme l'index les garde : SQLite ne
/// garde que des entiers signés, l'inode et l'appareil y passent tels quels, bit à bit.
type PyHashed = (u64, i64, i64, i64, i64, String);

/// (taille, mtime_ns, ctime_ns, inode, appareil) : l'état d'un fichier, comme l'index le garde.
type PyStamp = (u64, i64, i64, i64, i64);

/// (fichiers à analyser, éléments laissés en place, état de chaque fichier pris avant de le flairer,
/// ou None), dans l'ordre de l'ancien parcours Python. *known* : l'état des fichiers analysés au dernier passage, qui ne sont pas rouverts s'ils n'ont
/// pas changé (voir `walk::Known`).
#[pyfunction]
#[pyo3(name = "walk", signature = (root, known = None))]
fn py_walk(
    py: Python<'_>,
    root: PathBuf,
    known: Option<Vec<PyStamp>>,
) -> (Vec<PathBuf>, Vec<PathBuf>, Vec<Option<PyStamp>>) {
    let known: walk::Known = known
        .unwrap_or_default()
        .into_iter()
        .map(stamp_from_py)
        .collect();
    let walked = py.detach(|| walk::walk(&root, &known));
    let stamps = walked
        .stamps
        .into_iter()
        .map(|s| s.map(stamp_to_py))
        .collect();
    (walked.files, walked.ignored, stamps)
}

/// Vrai pour un dossier à garder entier : paquet macOS, bibliothèque, projet de code.
#[pyfunction]
#[pyo3(name = "is_atomic_dir")]
fn py_is_atomic_dir(py: Python<'_>, path: PathBuf) -> bool {
    py.detach(|| walk::is_atomic_dir(&path))
}

/// Vrai pour un fichier qui ressemble à des identifiants, d'après son nom ou ses premiers octets.
#[pyfunction]
#[pyo3(name = "looks_secret")]
fn py_looks_secret(py: Python<'_>, path: PathBuf) -> bool {
    py.detach(|| rules::looks_secret(&path))
}

/// L'état et l'empreinte de chaque fichier ; `known[i]` (ou None) est ce qu'on savait de
/// `paths[i]`, repris sans relire si l'état n'a pas changé. OSError pour un fichier illisible.
#[pyfunction]
#[pyo3(name = "stat_and_hash")]
fn py_stat_and_hash(
    py: Python<'_>,
    paths: Vec<PathBuf>,
    known: Vec<Option<PyHashed>>,
) -> PyResult<Vec<PyHashed>> {
    if paths.len() != known.len() {
        return Err(PyValueError::new_err(
            "stat_and_hash : un état connu (ou None) par chemin",
        ));
    }
    let known: Vec<Option<Hashed>> = known.into_iter().map(|k| k.map(from_py)).collect();
    let hashed = py
        .detach(|| hash::stat_and_hash(&paths, &known))
        .map_err(os_error)?;
    Ok(hashed.into_iter().map(to_py).collect())
}

fn from_py((size, mtime_ns, ctime_ns, inode, dev, sha256): PyHashed) -> Hashed {
    Hashed {
        stamp: stamp_from_py((size, mtime_ns, ctime_ns, inode, dev)),
        sha256,
    }
}

fn stamp_from_py((size, mtime_ns, ctime_ns, inode, dev): PyStamp) -> Stamp {
    Stamp {
        size,
        mtime_ns,
        ctime_ns,
        inode: inode.cast_unsigned(),
        dev: dev.cast_unsigned(),
    }
}

fn to_py(Hashed { stamp, sha256 }: Hashed) -> PyHashed {
    let (size, mtime_ns, ctime_ns, inode, dev) = stamp_to_py(stamp);
    (size, mtime_ns, ctime_ns, inode, dev, sha256)
}

fn stamp_to_py(stamp: Stamp) -> PyStamp {
    (
        stamp.size,
        stamp.mtime_ns,
        stamp.ctime_ns,
        stamp.inode.cast_signed(),
        stamp.dev.cast_signed(),
    )
}

/// L'erreur telle que Python la lève (`FileNotFoundError`, `PermissionError`…), avec le chemin.
fn os_error(Failure { path, error }: Failure) -> PyErr {
    let Some(errno) = error.raw_os_error() else {
        return PyErr::from(error);
    };
    let message = error.to_string();
    let strerror = message
        .split(" (os error")
        .next()
        .unwrap_or(&message)
        .to_owned();
    PyOSError::new_err((errno, strerror, path))
}

#[pymodule]
fn classeur_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(py_walk, m)?)?;
    m.add_function(wrap_pyfunction!(py_is_atomic_dir, m)?)?;
    m.add_function(wrap_pyfunction!(py_looks_secret, m)?)?;
    m.add_function(wrap_pyfunction!(py_stat_and_hash, m)?)?;
    let tuples: [(&str, &[&str]); 6] = [
        ("CODE_EXTENSIONS", rules::CODE_EXTENSIONS),
        ("ATOMIC_DIR_SUFFIXES", rules::ATOMIC_DIR_SUFFIXES),
        ("ATOMIC_DIR_NAMES", rules::ATOMIC_DIR_NAMES),
        ("ATOMIC_DIR_MARKERS", rules::ATOMIC_DIR_MARKERS),
        ("ATOMIC_FILE_SUFFIXES", rules::ATOMIC_FILE_SUFFIXES),
        ("SAVED_PAGE_SUFFIXES", rules::SAVED_PAGE_SUFFIXES),
    ];
    for (name, values) in tuples {
        m.add(name, PyTuple::new(m.py(), values.iter().copied())?)?;
    }
    m.add("MARKER", rules::MARKER)?;
    m.add("STATE_DIR", rules::STATE_DIR)?;
    m.add("SCRIPT_HEAD_BYTES", rules::SCRIPT_HEAD_BYTES)?;
    m.add("SECRET_SNIFF_BYTES", rules::SECRET_SNIFF_BYTES)?;
    m.add("SECRET_CONTENT_RULES", rules::secret_content_rules())?;
    Ok(())
}
