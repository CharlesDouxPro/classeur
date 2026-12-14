//! Premier passage : l'arborescence lue une fois, en parallèle, et gardée en mémoire.
//!
//! Le parcours et `is_code_tree` y relisent ensuite tout ce qu'il leur faut sans retoucher au
//! disque, sauf pour le début des scripts et des fichiers à flairer.

use std::cmp::Ordering;
use std::ffi::{OsStr, OsString};
use std::fs;
use std::path::Path;
use std::sync::{Arc, OnceLock};

use rayon::prelude::*;

use crate::rules;

/// Ce que `lstat` dit d'une entrée.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Kind {
    Dir,
    File,
    Symlink,
    /// File nommée, prise, périphérique… ou type illisible.
    Other,
}

/// Un dossier lu : ses entrées, triées comme `sorted()` en Python.
#[derive(Debug, Default)]
pub(crate) struct Dir {
    /// Faux si le dossier n'a pas pu être lu jusqu'au bout (`os.walk` le saute alors).
    pub readable: bool,
    pub entries: Vec<Entry>,
}

#[derive(Debug)]
pub(crate) struct Entry {
    pub name: OsString,
    pub kind: Kind,
    /// Un dossier, lien suivi : ce que `os.walk` range dans `dirnames` et `Path.is_dir()`. Un
    /// lien vers un dossier fermé n'en est pas un (l'ancien parcours Python y plantait).
    pub to_dir: bool,
    /// Le contenu, pour un vrai dossier où le parcours ou `is_code_tree` peut descendre.
    pub dir: Option<Dir>,
    /// Le début du script, lu au plus une fois.
    pub head: OnceLock<Head>,
}

/// Le début d'un script : ses « ../ », et son texte tant que le cache a de la place.
#[derive(Debug)]
pub(crate) struct Head {
    pub climbs: usize,
    pub text: Option<Arc<str>>,
}

impl Entry {
    pub fn bytes(&self) -> &[u8] {
        self.name.as_encoded_bytes()
    }

    /// Le nom, s'il est de l'Unicode valide (les autres ne sont jamais cités par un script).
    pub fn text(&self) -> Option<&str> {
        self.name.to_str()
    }

    /// Le nom lisible : des octets invalides deviennent « � », qui ne ressemble à aucune règle.
    pub fn lossy(&self) -> std::borrow::Cow<'_, str> {
        self.name.to_string_lossy()
    }

    pub fn is_hidden(&self) -> bool {
        self.bytes().starts_with(b".")
    }
}

impl Dir {
    fn unreadable() -> Self {
        Dir {
            readable: false,
            entries: Vec::new(),
        }
    }
}

/// Lit *path* et tout ce qui est en dessous, sauf ce qu'aucune règle ne regarde : dossiers cachés,
/// liens (jamais suivis), `node_modules` et consorts, et, si *top*, les paquets (`.app`…)
/// directement sous *path*, que le parcours laisse entiers sans les ouvrir.
pub(crate) fn read(path: &Path, top: bool) -> Dir {
    let Some(mut entries) = list(path) else {
        return Dir::unreadable();
    };
    entries.sort_by(|a, b| python_order(&a.name, &b.name));
    entries
        .par_iter_mut()
        .filter(|entry| descends(entry, top))
        .for_each(|entry| {
            entry.dir = Some(read(&path.join(&entry.name), false));
        });
    Dir {
        readable: true,
        entries,
    }
}

/// Les entrées de *path*, ou rien s'il ne se lit pas jusqu'au bout. Le dossier est refermé avant
/// qu'on descende : pas un descripteur ouvert par niveau.
fn list(path: &Path) -> Option<Vec<Entry>> {
    let mut entries = Vec::new();
    for item in fs::read_dir(path).ok()? {
        let item = item.ok()?;
        let kind = match item.file_type() {
            Ok(t) if t.is_symlink() => Kind::Symlink,
            Ok(t) if t.is_dir() => Kind::Dir,
            Ok(t) if t.is_file() => Kind::File,
            _ => Kind::Other,
        };
        let to_dir = match kind {
            Kind::Dir => true,
            Kind::Symlink => fs::metadata(item.path()).is_ok_and(|meta| meta.is_dir()),
            _ => false,
        };
        entries.push(Entry {
            name: item.file_name(),
            kind,
            to_dir,
            dir: None,
            head: OnceLock::new(),
        });
    }
    Some(entries)
}

fn descends(entry: &Entry, top: bool) -> bool {
    if entry.kind != Kind::Dir || entry.is_hidden() {
        return false;
    }
    let name = entry.bytes();
    !(rules::is_tool_dir(name) || (top && rules::is_bundle(name)))
}

/// L'ordre de `sorted()` sur des noms Python : par point de code.
///
/// L'UTF-8 (et le WTF-8 de Windows) se trie comme ses points de code ; seuls diffèrent, sous
/// Unix, les noms aux octets invalides, que Python lit comme `\udc80`–`\udcff` (surrogateescape).
pub(crate) fn python_order(a: &OsStr, b: &OsStr) -> Ordering {
    #[cfg(unix)]
    if a.to_str().is_none() || b.to_str().is_none() {
        return code_points(a).cmp(code_points(b));
    }
    a.as_encoded_bytes().cmp(b.as_encoded_bytes())
}

#[cfg(unix)]
fn code_points(name: &OsStr) -> impl Iterator<Item = u32> + '_ {
    name.as_encoded_bytes().utf8_chunks().flat_map(|chunk| {
        let valid = chunk.valid().chars().map(u32::from);
        valid.chain(chunk.invalid().iter().map(|byte| 0xDC00 + u32::from(*byte)))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_sort_by_code_point() {
        let mut names: Vec<OsString> = ["é", "z", "Z", "a", "_", "10", "9"]
            .map(OsString::from)
            .into();
        names.sort_by(|a, b| python_order(a, b));
        assert_eq!(
            names,
            ["10", "9", "Z", "_", "a", "z", "é"].map(OsString::from)
        );
    }

    #[cfg(unix)]
    #[test]
    fn invalid_bytes_sort_like_surrogates() {
        use std::os::unix::ffi::OsStrExt;
        // Python : « é » (U+00E9) < « \udc80 » (U+DC80) < «  »
        let invalid = OsStr::from_bytes(b"\x80");
        assert_eq!(python_order(OsStr::new("é"), invalid), Ordering::Less);
        assert_eq!(
            python_order(invalid, OsStr::new("\u{e000}")),
            Ordering::Less
        );
    }

    #[test]
    fn reads_sorted_and_skips_what_no_rule_looks_at() {
        let tmp = tempfile::tempdir().unwrap();
        let root = tmp.path();
        for dir in [
            "b",
            "a/c",
            ".cache/x",
            "node_modules/y",
            "Outil.app/z",
            "d/Outil.app/z",
        ] {
            fs::create_dir_all(root.join(dir)).unwrap();
        }
        fs::write(root.join("f.txt"), "x").unwrap();

        let tree = read(root, true);

        let names: Vec<_> = tree
            .entries
            .iter()
            .map(|e| e.lossy().into_owned())
            .collect();
        assert_eq!(
            names,
            [
                ".cache",
                "Outil.app",
                "a",
                "b",
                "d",
                "f.txt",
                "node_modules"
            ]
        );
        let opened: Vec<_> = tree
            .entries
            .iter()
            .filter(|e| e.dir.is_some())
            .map(|e| e.lossy().into_owned())
            .collect();
        assert_eq!(opened, ["a", "b", "d"]);
        let d = tree
            .entries
            .iter()
            .find(|e| e.bytes() == b"d")
            .unwrap()
            .dir
            .as_ref()
            .unwrap();
        assert!(
            d.entries[0].dir.is_some(),
            "un paquet plus bas est lu : is_code_tree y regarde"
        );
    }

    #[test]
    fn an_unreadable_folder_is_marked() {
        let tmp = tempfile::tempdir().unwrap();
        assert!(!read(&tmp.path().join("absent"), true).readable);
        assert!(read(tmp.path(), true).readable);
    }
}
