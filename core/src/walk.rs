//! Le parcours d'un dossier : les fichiers à ranger, et ce qui reste en place.
//!
//! Même résultat, dans le même ordre, que l'ancien `scan.walk` en Python (`os.walk` trié) :
//! - fichiers et dossiers cachés : sautés sans être signalés ;
//! - laissés en place : liens, catalogues Lightroom, identifiants, paquets, projets de code
//!   (`is_code_tree`), scripts qui citent un voisin et ce voisin, pages web et leur dossier ;
//! - une différence voulue : les fichiers spéciaux (files nommées, prises, périphériques) restent
//!   aussi en place. L'ancien parcours les rendait, et les ouvrir pouvait bloquer pour toujours.
//!
//! La différence est dans la façon : l'arborescence est lue une fois ([`crate::tree`]), le
//! début de chaque script aussi, et les dossiers sont traités en parallèle. L'ancien parcours
//! relisait tout le sous-arbre, et chaque script, pour chaque dossier visité. Un fichier déjà
//! analysé qui n'a pas bougé n'est pas rouvert pour y chercher des identifiants.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, OnceLock};

use rayon::prelude::*;

use crate::hash::{self, Stamp};
use crate::rules::{self, ATOMIC_FILE_SUFFIXES, Mentions, SAVED_PAGE_SUFFIXES};
use crate::tree::{self, Dir, Entry, Head, Kind};

/// Au-delà, le début des scripts n'est plus gardé : il est relu si un autre dossier en a besoin.
const HEAD_CACHE_BYTES: usize = 256 * 1024 * 1024;

/// L'état des fichiers analysés au passage précédent. Leur contenu n'avait pas l'air
/// d'identifiants, sinon ils n'auraient pas été analysés : un fichier dont l'état est l'un de
/// ceux-là (même inode, même disque, même taille, mêmes dates) n'est pas rouvert, même déplacé.
/// Sans inode (Windows), un fichier est toujours rouvert.
pub type Known = HashSet<Stamp>;

/// Ce que le parcours trouve : les fichiers à analyser, et ce qu'il laisse en place.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Walked {
    pub files: Vec<PathBuf>,
    pub ignored: Vec<PathBuf>,
    /// L'état de chaque fichier de *files*, pris avant d'y flairer des identifiants (rien s'il
    /// n'a pas pu être lu). C'est le seul que l'index peut retenir comme « sans identifiants » :
    /// un fichier réécrit après coup aura un autre état, et sera flairé à nouveau.
    pub stamps: Vec<Option<Stamp>>,
}

/// Parcourt *root* : (fichiers à analyser, éléments laissés en place), dans l'ordre de Python.
pub fn walk(root: &Path, known: &Known) -> Walked {
    crate::on_disk_threads(|| {
        let tree = tree::read(root, true);
        Walker::new(known).visit(root, &tree)
    })
}

/// Vrai pour un dossier à garder entier : paquet macOS, bibliothèque, projet de code.
pub fn is_atomic_dir(path: &Path) -> bool {
    let name = path
        .file_name()
        .map(|name| name.as_encoded_bytes())
        .unwrap_or_default();
    if rules::is_atomic_name(name) {
        return true;
    }
    let known = Known::new();
    crate::on_disk_threads(|| Walker::new(&known).is_code_tree(path, &tree::read(path, false)))
}

struct Walker<'k> {
    known: &'k Known,
    /// Octets de début de script gardés en mémoire.
    cached: AtomicUsize,
}

impl<'k> Walker<'k> {
    fn new(known: &'k Known) -> Self {
        Walker {
            known,
            cached: AtomicUsize::new(0),
        }
    }

    fn visit(&self, path: &Path, dir: &Dir) -> Walked {
        let mut found = Walked::default();
        let subdirs = dir.entries.iter().filter(|e| e.to_dir && !e.is_hidden());
        let (dirs, _): (Vec<&Entry>, Vec<()>) = split(path, subdirs, &mut found.ignored, |e| {
            (!self.stays_whole(&path.join(&e.name), e)).then_some(())
        })
        .into_iter()
        .unzip();
        let loose = dir.entries.iter().filter(|e| !e.to_dir && !e.is_hidden());
        let (files, stamps): (Vec<&Entry>, Vec<Option<Stamp>>) =
            split(path, loose, &mut found.ignored, |e| {
                self.check(&path.join(&e.name), e) // rien : laissé en place, jamais lu ni indexé
            })
            .into_iter()
            .unzip();

        let (tied_files, tied_dirs) = self.tied(path, &files, &dirs);
        found.ignored.extend(joined(path, &dirs, &tied_dirs, true));
        found
            .ignored
            .extend(joined(path, &files, &tied_files, true));
        for ((entry, stamp), tied) in files.iter().zip(stamps).zip(&tied_files) {
            if !tied {
                found.files.push(path.join(&entry.name));
                found.stamps.push(stamp);
            }
        }

        let kept: Vec<&Entry> = dirs
            .iter()
            .zip(&tied_dirs)
            .filter(|(_, t)| !**t)
            .map(|(e, _)| *e)
            .collect();
        let below: Vec<Walked> = kept
            .par_iter()
            .filter_map(|e| {
                e.dir
                    .as_ref()
                    .map(|sub| self.visit(&path.join(&e.name), sub))
            })
            .collect();
        for walked in below {
            found.files.extend(walked.files);
            found.ignored.extend(walked.ignored);
            found.stamps.extend(walked.stamps);
        }
        found
    }

    /// Rien pour un fichier laissé en place sans être lu : lien, fichier spécial, catalogue
    /// Lightroom, identifiants. Sinon, son état pris avant de le flairer ([`Walked::stamps`]) ;
    /// un fichier déjà analysé dans cet état n'est pas rouvert.
    fn check(&self, path: &Path, entry: &Entry) -> Option<Option<Stamp>> {
        let name = entry.bytes();
        if entry.kind != Kind::File
            || ATOMIC_FILE_SUFFIXES
                .iter()
                .any(|end| name.ends_with(end.as_bytes()))
            || rules::has_secret_name(path)
        {
            return None;
        }
        let stamp = hash::stamp(path).ok();
        let unchanged = stamp.is_some_and(|now| now.inode != 0 && self.known.contains(&now));
        if !unchanged && rules::has_secret_content(path) {
            return None;
        }
        Some(stamp)
    }

    /// Un sous-dossier à laisser entier : lien, paquet, `node_modules`, projet de code.
    fn stays_whole(&self, path: &Path, entry: &Entry) -> bool {
        if entry.kind == Kind::Symlink || rules::is_atomic_name(entry.bytes()) {
            return true;
        }
        entry
            .dir
            .as_ref()
            .is_none_or(|dir| self.is_code_tree(path, dir))
    }

    /// La racine d'une arborescence de code, à garder entière : un fichier de projet à sa
    /// racine, ou un script d'un sous-dossier qui cite un élément de cette racine
    /// (`data/mesures.csv`, `import outils`) ou y remonte (`../`).
    fn is_code_tree(&self, path: &Path, dir: &Dir) -> bool {
        if !dir.readable {
            return true; // illisible : on n'y touche pas
        }
        if dir
            .entries
            .iter()
            .any(|e| rules::is_project_marker(e.bytes()))
        {
            return true;
        }
        let mut scripts = Vec::new();
        scripts_below(path, dir, 0, &mut scripts);
        let children = OnceLock::new();
        scripts.par_iter().any(|(script, entry, depth)| {
            let (climbs, text) = self.script(script, entry);
            climbs >= *depth || children.get_or_init(|| children_of(dir)).cites_any(&text)
        })
    }

    /// Les fichiers de *files* et de *dirs* qui restent ensemble, en place :
    /// les scripts qui citent un voisin ou remontent (`../`), ces voisins, les pages enregistrées
    /// et leur dossier.
    fn tied(&self, path: &Path, files: &[&Entry], dirs: &[&Entry]) -> (Vec<bool>, Vec<bool>) {
        let mut tied_files = vec![false; files.len()];
        let mut tied_dirs = vec![false; dirs.len()];
        for (file, dir) in saved_pages(files, dirs) {
            tied_files[file] = true;
            tied_dirs[dir] = true;
        }
        let scripts: Vec<usize> = (0..files.len())
            .filter(|&i| rules::has_linking_suffix(&files[i].lossy()))
            .collect();
        if scripts.is_empty() {
            return (tied_files, tied_dirs);
        }
        // les voisins, fichiers puis dossiers ; un nom qui n'est pas de l'Unicode n'est jamais cité
        let neighbours: Vec<(usize, &str, bool)> = files
            .iter()
            .chain(dirs)
            .enumerate()
            .filter_map(|(rank, e)| e.text().map(|name| (rank, name, e.to_dir)))
            .collect();
        let mentions = Mentions::new(neighbours.iter().map(|&(_, name, is_dir)| (name, is_dir)));
        let uses: Vec<Option<Vec<usize>>> = scripts
            .par_iter()
            .map(|&i| {
                let (climbs, text) = self.script(&path.join(&files[i].name), files[i]);
                let used: Vec<usize> = mentions
                    .cited(&text)
                    .into_iter()
                    .map(|n| neighbours[n].0)
                    .filter(|&n| n != i)
                    .collect();
                (!used.is_empty() || climbs > 0).then_some(used) // « ../ » : il vise ce qui l'entoure
            })
            .collect();
        for (&script, used) in scripts.iter().zip(uses) {
            let Some(used) = used else { continue };
            tied_files[script] = true;
            for rank in used {
                match rank.checked_sub(files.len()) {
                    Some(dir) => tied_dirs[dir] = true,
                    None => tied_files[rank] = true,
                }
            }
        }
        (tied_files, tied_dirs)
    }

    /// Les « ../ » et le texte du début d'un script, lu une fois tant que le cache a de la place.
    fn script(&self, path: &Path, entry: &Entry) -> (usize, Arc<str>) {
        let mut fresh = None;
        let head = entry.head.get_or_init(|| {
            let text: Arc<str> = rules::script_head(path).into();
            let kept = self.reserve(text.len()).then(|| Arc::clone(&text));
            let climbs = rules::climbs(&text);
            fresh = Some(text);
            Head { climbs, text: kept }
        });
        let text = fresh
            .or_else(|| head.text.clone())
            .unwrap_or_else(|| rules::script_head(path).into());
        (head.climbs, text)
    }

    fn reserve(&self, bytes: usize) -> bool {
        self.cached
            .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |used| {
                used.checked_add(bytes)
                    .filter(|&total| total <= HEAD_CACHE_BYTES)
            })
            .is_ok()
    }
}

/// Trie *entries* : celles que *keep* écarte (rien) vont dans *ignored*, en chemin complet ; les
/// autres sont rendues dans l'ordre, avec ce que *keep* en dit. *keep* est évalué en parallèle.
fn split<'d, T: Send>(
    path: &Path,
    entries: impl Iterator<Item = &'d Entry>,
    ignored: &mut Vec<PathBuf>,
    keep: impl Fn(&Entry) -> Option<T> + Sync,
) -> Vec<(&'d Entry, T)> {
    let entries: Vec<&Entry> = entries.collect();
    let verdicts: Vec<Option<T>> = entries.par_iter().map(|e| keep(e)).collect();
    let mut kept = Vec::new();
    for (entry, verdict) in entries.into_iter().zip(verdicts) {
        match verdict {
            Some(value) => kept.push((entry, value)),
            None => ignored.push(path.join(&entry.name)),
        }
    }
    kept
}

/// Les chemins des *entries* dont la marque dans *tied* vaut *wanted*.
fn joined(path: &Path, entries: &[&Entry], tied: &[bool], wanted: bool) -> Vec<PathBuf> {
    entries
        .iter()
        .zip(tied)
        .filter(|(_, t)| **t == wanted)
        .map(|(e, _)| path.join(&e.name))
        .collect()
}

/// Les scripts sous *dir*, à partir d'un niveau en dessous, avec leur profondeur : ceux de *dir*
/// lui-même sont gardés avec leurs voisins fichier par fichier (`tied`).
fn scripts_below<'d>(
    path: &Path,
    dir: &'d Dir,
    depth: usize,
    out: &mut Vec<(PathBuf, &'d Entry, usize)>,
) {
    for entry in &dir.entries {
        if depth > 0 && !entry.to_dir && rules::is_linking_name(&entry.lossy()) {
            out.push((path.join(&entry.name), entry, depth));
        }
        if let Some(sub) = &entry.dir {
            scripts_below(&path.join(&entry.name), sub, depth + 1, out);
        }
    }
}

/// Ce qu'un script plus bas peut citer de *dir* : ses éléments visibles.
fn children_of(dir: &Dir) -> Mentions {
    Mentions::new(
        dir.entries
            .iter()
            .filter(|e| !e.is_hidden())
            .filter_map(|e| e.text().map(|name| (name, e.to_dir))),
    )
}

/// « page.html » et son dossier « page_files », même si le lien est loin dans la page :
/// (rang dans *files*, rang dans *dirs*).
fn saved_pages(files: &[&Entry], dirs: &[&Entry]) -> Vec<(usize, usize)> {
    let mut pages: HashMap<&[u8], usize> = HashMap::new();
    for (i, file) in files.iter().enumerate() {
        if rules::is_page(&file.lossy()) {
            pages.insert(stem_bytes(file.bytes()), i); // comme un dict Python : la dernière gagne
        }
    }
    dirs.iter()
        .enumerate()
        .filter_map(|(j, dir)| {
            let stem = SAVED_PAGE_SUFFIXES
                .iter()
                .find_map(|end| dir.bytes().strip_suffix(end.as_bytes()))?;
            pages.get(stem).map(|&i| (i, j))
        })
        .collect()
}

/// `PurePath.stem`, sur les octets du nom.
fn stem_bytes(name: &[u8]) -> &[u8] {
    match name.iter().rposition(|&b| b == b'.') {
        Some(i) if i > 0 && i + 1 < name.len() => &name[..i],
        _ => name,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn walk(root: &Path) -> Walked {
        super::walk(root, &Known::new())
    }

    fn sandbox(files: &[(&str, &str)]) -> tempfile::TempDir {
        let tmp = tempfile::tempdir().unwrap();
        for (path, content) in files {
            let path = tmp.path().join(path);
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            fs::write(path, content).unwrap();
        }
        tmp
    }

    fn names(root: &Path, paths: &[PathBuf]) -> Vec<String> {
        paths
            .iter()
            .map(|p| p.strip_prefix(root).unwrap().to_string_lossy().into_owned())
            .collect()
    }

    #[test]
    fn a_script_stays_with_the_file_it_reads() {
        let tmp = sandbox(&[
            (
                "analyse.py",
                "import pandas as pd\npd.read_csv('ventes.csv')\n",
            ),
            ("ventes.csv", "a,b\n"),
            ("facture.pdf", "%PDF"),
        ]);
        let walked = walk(tmp.path());
        assert_eq!(names(tmp.path(), &walked.files), ["facture.pdf"]);
        assert_eq!(
            names(tmp.path(), &walked.ignored),
            ["analyse.py", "ventes.csv"]
        );
    }

    #[test]
    fn a_code_tree_without_marker_is_left_whole() {
        let tmp = sandbox(&[
            ("analyse/src/main.py", "open('../data/mesures.csv')\n"),
            ("analyse/data/mesures.csv", "1\n"),
            ("docs/projet/Cargo.toml", "[package]\n"),
            ("docs/lettre.pdf", "%PDF"),
        ]);
        let walked = walk(tmp.path());
        assert_eq!(names(tmp.path(), &walked.files), ["docs/lettre.pdf"]);
        assert_eq!(
            names(tmp.path(), &walked.ignored),
            ["analyse", "docs/projet"]
        );
        assert!(is_atomic_dir(&tmp.path().join("analyse")));
        assert!(!is_atomic_dir(&tmp.path().join("docs")));
    }

    #[test]
    fn a_script_further_down_that_cites_a_child_ties_the_folder() {
        let tmp = sandbox(&[
            ("etude/outils/calcul.py", "import donnees\n"),
            ("etude/donnees/x.csv", "1"),
        ]);
        assert_eq!(names(tmp.path(), &walk(tmp.path()).ignored), ["etude"]);
    }

    #[cfg(unix)]
    #[test]
    fn links_secrets_catalogs_and_hidden_files() {
        let tmp = sandbox(&[
            ("a.pdf", "%PDF"),
            ("cat.lrcat", "x"),
            ("id_rsa", "x"),
            ("notes.txt", "-----BEGIN OPENSSH PRIVATE KEY-----\n"),
            (".cache/b.pdf", "%PDF"),
            (".DS_Store", "x"),
            ("docs/c.pdf", "%PDF"),
        ]);
        let root = tmp.path();
        std::os::unix::fs::symlink(root.join("docs"), root.join("ldocs")).unwrap();
        std::os::unix::fs::symlink(root.join("a.pdf"), root.join("lien")).unwrap();
        let walked = walk(root);
        assert_eq!(names(root, &walked.files), ["a.pdf", "docs/c.pdf"]);
        assert_eq!(
            names(root, &walked.ignored),
            ["ldocs", "cat.lrcat", "id_rsa", "lien", "notes.txt"]
        );
    }

    #[test]
    fn a_saved_page_stays_with_its_folder() {
        let tmp = sandbox(&[
            ("page.html", "<html>"),
            ("page_files/x.png", "png"),
            ("autre.htm", "<html>"),
        ]);
        let walked = walk(tmp.path());
        assert_eq!(names(tmp.path(), &walked.files), ["autre.htm"]);
        assert_eq!(
            names(tmp.path(), &walked.ignored),
            ["page_files", "page.html"]
        );
    }

    #[cfg(unix)]
    #[test]
    fn a_named_pipe_is_not_opened() {
        let tmp = sandbox(&[("a.py", "print(1)\n")]);
        let status = std::process::Command::new("mkfifo")
            .arg(tmp.path().join("tube.py"))
            .status()
            .unwrap();
        assert!(status.success());
        let walked = walk(tmp.path());
        assert_eq!(names(tmp.path(), &walked.files), ["a.py"]);
        assert_eq!(
            names(tmp.path(), &walked.ignored),
            ["tube.py"],
            "laissée en place"
        );
    }

    #[test]
    fn each_file_comes_with_its_state_before_the_sniff() {
        let tmp = sandbox(&[("a.txt", "x"), ("b/c.txt", "yy")]);
        let walked = walk(tmp.path());
        let expected: Vec<Option<Stamp>> =
            walked.files.iter().map(|f| hash::stamp(f).ok()).collect();
        assert_eq!(walked.stamps, expected);
        assert_eq!(walked.stamps.len(), 2);
    }

    #[test]
    fn an_unreadable_root_gives_nothing() {
        let tmp = tempfile::tempdir().unwrap();
        assert_eq!(walk(&tmp.path().join("absent")), Walked::default());
        assert!(is_atomic_dir(&tmp.path().join("absent")));
    }

    #[test]
    fn a_known_file_that_has_not_changed_is_not_opened_again() {
        let secret = "-----BEGIN OPENSSH PRIVATE KEY-----\n";
        let tmp = sandbox(&[("docs/notes.txt", secret)]);
        let path = tmp.path().join("docs/notes.txt");
        let stamp = hash::stamp(&path).unwrap();
        // jamais vrai en pratique (un fichier à identifiants n'est pas analysé, donc pas connu) :
        // c'est ce qui montre que le fichier n'est pas rouvert
        let walked = super::walk(tmp.path(), &Known::from([stamp]));
        assert_eq!(names(tmp.path(), &walked.files), ["docs/notes.txt"]);

        fs::rename(tmp.path().join("docs"), tmp.path().join("archives")).unwrap();
        let walked = super::walk(tmp.path(), &Known::from([stamp]));
        assert_eq!(
            names(tmp.path(), &walked.files),
            ["archives/notes.txt"],
            "dossier renommé"
        );

        let changed = Stamp { size: 1, ..stamp };
        let walked = super::walk(tmp.path(), &Known::from([changed]));
        assert_eq!(names(tmp.path(), &walked.ignored), ["archives/notes.txt"]);
    }

    #[test]
    fn stems_follow_pathlib() {
        assert_eq!(stem_bytes(b"page.html"), b"page");
        assert_eq!(stem_bytes(b".html"), b".html");
        assert_eq!(stem_bytes(b"a.b.htm"), b"a.b");
    }
}
