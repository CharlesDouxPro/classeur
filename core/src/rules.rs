//! Les règles du parcours, fichier par fichier : noms, identifiants, scripts et ce qu'ils citent.
//!
//! Elles reprennent à l'identique celles de l'ancien parcours Python (`scan.py`, `safety.py`),
//! jusqu'aux classes de caractères : en Python, `\s` compte aussi `\x1c`–`\x1f`, et `\w` (donc
//! `\b`) suit lettres et chiffres Unicode, d'où les classes `PY_*` ci-dessous.

use std::io::Read;
use std::path::Path;
use std::sync::{LazyLock, OnceLock};

use aho_corasick::{AhoCorasick, MatchKind};
use regex::Regex;
use regex::bytes::Regex as BytesRegex;
use sha2::{Digest, Sha256};

/// Dossiers à garder entiers d'après la fin de leur nom : paquets macOS, bibliothèques.
pub const ATOMIC_DIR_SUFFIXES: &[&str] = &[
    ".app",
    ".photoslibrary",
    ".lrdata",
    ".fcpbundle",
    ".logicx",
    ".xcodeproj",
];
pub const ATOMIC_DIR_NAMES: &[&str] = &["node_modules", "__pycache__", "venv", ".venv"];
/// Fichiers qui signent un projet de code, même sans un seul fichier source à côté.
pub const ATOMIC_DIR_MARKERS: &[&str] = &[
    ".git",
    "package.json",
    "pyproject.toml",
    "setup.py",
    "requirements.txt",
    "Pipfile",
    "environment.yml",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Gemfile",
    "composer.json",
    "Makefile",
    "CMakeLists.txt",
    "Dockerfile",
    "tsconfig.json",
    "Package.swift",
    "pubspec.yaml",
];
pub const ATOMIC_FILE_SUFFIXES: &[&str] = &[".lrcat"];
pub const CODE_EXTENSIONS: &[&str] = &[
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".sh", ".sql", ".rb", ".go", ".rs", ".java",
    ".kt", ".swift", ".c", ".cpp", ".h", ".hpp", ".cs", ".php", ".r", ".ipynb",
];
/// Fichiers qui pointent vers leurs voisins par des chemins relatifs : scripts et pages web.
const PAGE_EXTENSIONS: &[&str] = &[".html", ".htm"];
const JS_EXTENSIONS: &[&str] = &[".js", ".mjs", ".ts", ".tsx", ".jsx"];
/// Le dossier qu'un navigateur crée à côté d'une page enregistrée (« page.html » + « page_files »).
pub const SAVED_PAGE_SUFFIXES: &[&str] = &["_files", "-Dateien", "_fichiers"];
pub const MARKER: &str = ".classeur-sandbox";
pub const STATE_DIR: &str = ".classeur";
/// Assez pour voir les imports et les fichiers qu'un script ouvre.
pub const SCRIPT_HEAD_BYTES: u64 = 64 * 1024;
pub const SECRET_SNIFF_BYTES: u64 = 16 * 1024;

const PY_SPACE: &str = r"[\s\x1c-\x1f]";
const PY_WORD: &str = r"[\p{L}\p{N}_]";
const PY_NOT_WORD: &str = r"(?:[^\p{L}\p{N}_]|\z)";

/// Fichiers d'identifiants : classeur ne les lit pas, ne les copie pas, ne les déplace pas.
/// Pas de « .key » : c'est aussi l'extension des présentations Keynote.
static SECRET_NAME: LazyLock<Regex> = LazyLock::new(|| {
    let pattern = [
        r"(?i)backup[-_ ]?codes?|recovery[-_ ]?codes?|codes?[-_ ]de[-_ ]secours|client[-_]secret",
        &format!(r"|credentials?|secrets?{PY_NOT_WORD}|passwords?|mots?[-_ ]de[-_ ]passe"),
        // `$` de Python accepte aussi un saut de ligne final
        r"|^id_(rsa|dsa|ecdsa|ed25519)|\.(pem|p12|pfx|kdbx|ovpn)\n?\z|^\.env",
    ]
    .concat();
    Regex::new(&pattern).expect("motif des noms d'identifiants")
});

const SECRET_CONTENT_PATTERN: &str = concat!(
    r#"(?-u)-----BEGIN [A-Z ]*PRIVATE KEY-----|"client_secret"\s*:|aws_secret_access_key"#,
    r"|\bsk-[A-Za-z0-9_-]{20,}|\bghp_[A-Za-z0-9]{30,}|\bxox[abprs]-[A-Za-z0-9-]{10,}",
    r"|\bhf_[A-Za-z0-9]{30,}",
);

static SECRET_CONTENT: LazyLock<BytesRegex> = LazyLock::new(|| {
    BytesRegex::new(SECRET_CONTENT_PATTERN).expect("motif des contenus d'identifiants")
});

/// Une empreinte de la règle qui flaire les identifiants dans un contenu : un index tenu avec
/// une autre règle ne dit plus quels fichiers n'en ont pas, et tout est flairé à nouveau.
pub fn secret_content_rules() -> String {
    let digest = Sha256::digest(format!("{SECRET_CONTENT_PATTERN}\n{SECRET_SNIFF_BYTES}"));
    format!("{digest:x}")[..16].to_owned()
}

static CLIMB: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?:\.\./)+").expect("motif « ../ »"));

/// Le nom de *path*, lisible (des octets invalides deviennent « � »), vide pour « . » ou « / ».
pub fn name_of(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default()
}

/// Vrai pour un fichier qui ressemble à des identifiants, d'après son nom ou ses premiers octets.
pub fn looks_secret(path: &Path) -> bool {
    has_secret_name(path) || has_secret_content(path)
}

/// Vrai pour un nom de fichier d'identifiants (`id_rsa`, `client_secret….json`, `.env`…).
pub fn has_secret_name(path: &Path) -> bool {
    SECRET_NAME.is_match(&name_of(path))
}

/// Vrai pour un fichier dont les premiers octets contiennent une clé ou un jeton, ou qu'on
/// n'a pas pu lire pour s'en assurer : dans le doute, il reste en place sans être lu.
pub fn has_secret_content(path: &Path) -> bool {
    read_head(path, SECRET_SNIFF_BYTES).is_none_or(|head| SECRET_CONTENT.is_match(&head))
}

/// Le début d'un script, décodé en UTF-8 en sautant les octets invalides (`errors="ignore"`).
pub fn script_head(path: &Path) -> String {
    let Some(raw) = read_head(path, SCRIPT_HEAD_BYTES) else {
        return String::new();
    };
    let mut text = String::with_capacity(raw.len());
    for chunk in raw.utf8_chunks() {
        text.push_str(chunk.valid());
    }
    text
}

/// Les premiers octets d'un fichier ordinaire (le lien suivi) ; rien pour une file nommée, que
/// l'ouvrir bloquerait, ni pour un dossier ou un fichier illisible.
fn read_head(path: &Path, limit: u64) -> Option<Vec<u8>> {
    let mut head = Vec::new();
    crate::open_regular(path)
        .ok()?
        .take(limit)
        .read_to_end(&mut head)
        .ok()?;
    Some(head)
}

/// Le plus grand nombre de « ../ » enchaînés dans le texte.
pub fn climbs(text: &str) -> usize {
    CLIMB
        .find_iter(text)
        .map(|found| found.len() / 3)
        .max()
        .unwrap_or(0)
}

/// L'extension, comme `PurePath.suffix` : rien pour « .bashrc » ni « nom. ».
pub fn suffix(name: &str) -> &str {
    match name.rfind('.') {
        Some(i) if i > 0 && i + 1 < name.len() => &name[i..],
        _ => "",
    }
}

/// Le nom sans l'extension, comme `PurePath.stem`.
pub fn stem(name: &str) -> &str {
    match name.rfind('.') {
        Some(i) if i > 0 && i + 1 < name.len() => &name[..i],
        _ => name,
    }
}

/// Vrai pour un script ou une page, d'après la fin du nom (`name.lower().endswith(...)`).
pub fn is_linking_name(name: &str) -> bool {
    let lower = name.to_lowercase();
    CODE_EXTENSIONS
        .iter()
        .chain(PAGE_EXTENSIONS)
        .any(|ext| lower.ends_with(ext))
}

/// Vrai pour un script ou une page, d'après l'extension (`suffix.lower() in ...`).
pub fn has_linking_suffix(name: &str) -> bool {
    let ext = suffix(name).to_lowercase();
    CODE_EXTENSIONS
        .iter()
        .chain(PAGE_EXTENSIONS)
        .any(|known| *known == ext)
}

pub fn is_page(name: &str) -> bool {
    PAGE_EXTENSIONS.contains(&suffix(name).to_lowercase().as_str())
}

/// Vrai pour `node_modules`, `venv`… (sur les octets du nom).
pub fn is_tool_dir(name: &[u8]) -> bool {
    ATOMIC_DIR_NAMES.iter().any(|tool| tool.as_bytes() == name)
}

/// Vrai pour un paquet macOS ou une bibliothèque : `.app`, `.photoslibrary`…
pub fn is_bundle(name: &[u8]) -> bool {
    ATOMIC_DIR_SUFFIXES
        .iter()
        .any(|end| name.ends_with(end.as_bytes()))
}

/// Vrai pour un dossier à garder entier d'après son seul nom.
pub fn is_atomic_name(name: &[u8]) -> bool {
    is_tool_dir(name) || is_bundle(name)
}

/// Vrai pour un élément qui signe un projet de code à la racine d'un dossier : un fichier de
/// projet (`.git` compris), ou un `node_modules`, `venv`… visible (`.venv`, caché, ne compte pas).
pub fn is_project_marker(name: &[u8]) -> bool {
    ATOMIC_DIR_MARKERS
        .iter()
        .any(|marker| marker.as_bytes() == name)
        || (!name.starts_with(b".") && is_tool_dir(name))
}

/// Ce qu'un texte cite parmi des voisins, comme `_mentions` en Python :
/// - un dossier : `"data/…"`, `'./api'`, `import outils` ;
/// - un fichier : son nom tel quel, `import module` (.py), `from './api'` (.js, .ts…).
///
/// Chaque citation contient le nom (dossier) ou le nom sans extension (fichier) : un seul
/// passage Aho-Corasick trouve les voisins possibles, puis le motif exact de chacun tranche.
pub struct Mentions {
    targets: Vec<Target>,
    finder: Option<AhoCorasick>,
}

struct Target {
    name: String,
    is_dir: bool,
    pattern: OnceLock<Option<Regex>>,
}

impl Mentions {
    /// *targets* : (nom, est un dossier) ; les rangs rendus sont ceux de cette liste.
    pub fn new<'a>(targets: impl IntoIterator<Item = (&'a str, bool)>) -> Self {
        let targets: Vec<Target> = targets
            .into_iter()
            .map(|(name, is_dir)| Target {
                name: name.to_owned(),
                is_dir,
                pattern: OnceLock::new(),
            })
            .collect();
        let keys = targets.iter().map(|t| {
            if t.is_dir {
                t.name.as_str()
            } else {
                stem(&t.name)
            }
        });
        let finder = (!targets.is_empty()).then(|| {
            AhoCorasick::builder()
                .match_kind(MatchKind::Standard)
                .build(keys)
                .expect("des noms de fichiers forment toujours un automate")
        });
        Mentions { targets, finder }
    }

    /// Vrai si *text* cite au moins un voisin.
    pub fn cites_any(&self, text: &str) -> bool {
        self.scan(text, true).next().is_some()
    }

    /// Les rangs des voisins cités par *text*, dans l'ordre.
    pub fn cited(&self, text: &str) -> Vec<usize> {
        let mut found: Vec<usize> = self.scan(text, false).collect();
        found.sort_unstable();
        found
    }

    fn scan<'s>(&'s self, text: &'s str, first_only: bool) -> impl Iterator<Item = usize> + 's {
        let mut checked = vec![false; self.targets.len()];
        let mut done = false;
        self.finder
            .iter()
            .flat_map(move |finder| finder.find_overlapping_iter(text))
            .filter_map(move |hit| {
                let rank = hit.pattern().as_usize();
                if done || checked[rank] {
                    return None;
                }
                checked[rank] = true;
                let cited = self.targets[rank].is_cited_by(text);
                done = cited && first_only;
                cited.then_some(rank)
            })
    }
}

impl Target {
    fn is_cited_by(&self, text: &str) -> bool {
        if !self.is_dir && text.contains(&self.name) {
            return true;
        }
        self.pattern
            .get_or_init(|| self.build_pattern())
            .as_ref()
            .is_some_and(|re| re.is_match(text))
    }

    fn build_pattern(&self) -> Option<Regex> {
        let pattern = if self.is_dir {
            // "data/x.csv", "./api", "../data", os.path.join("data", ...), import outils ;
            // pas "~/Downloads/" ni "/home/x/data/", qui sont des chemins absolus
            let name = regex::escape(&self.name);
            format!(
                r#"(?m)(?:['"]|\./){name}(?:/|['"])|^{PY_SPACE}*(?:from|import){PY_SPACE}+{name}{}"#,
                boundary_after(&self.name)
            )
        } else {
            let stem = stem(&self.name);
            let ext = suffix(&self.name).to_lowercase();
            if ext == ".py" {
                let escaped = regex::escape(stem);
                format!(
                    r"(?m)^{PY_SPACE}*(?:from|import){PY_SPACE}+{escaped}{}",
                    boundary_after(stem)
                )
            } else if JS_EXTENSIONS.contains(&ext.as_str()) {
                format!(r#"['"]\./{}(?:\.{PY_WORD}+)?['"]"#, regex::escape(stem))
            } else {
                return None;
            }
        };
        Some(Regex::new(&pattern).expect("motif de citation"))
    }
}

/// `\b` de Python juste après *text* : un caractère de l'autre sorte (ou la fin du texte).
fn boundary_after(text: &str) -> &'static str {
    match text.chars().last() {
        Some(last) if last.is_alphanumeric() || last == '_' => PY_NOT_WORD,
        _ => PY_WORD,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn suffix_and_stem_follow_pathlib() {
        assert_eq!((suffix("a.tar.gz"), stem("a.tar.gz")), (".gz", "a.tar"));
        assert_eq!((suffix(".bashrc"), stem(".bashrc")), ("", ".bashrc"));
        assert_eq!((suffix("nom."), stem("nom.")), ("", "nom."));
        assert_eq!((suffix("sans"), stem("sans")), ("", "sans"));
        assert_eq!((suffix("..py"), stem("..py")), (".py", "."));
    }

    #[test]
    fn a_file_that_cannot_be_read_is_taken_for_a_secret() {
        let dir = tempfile::tempdir().unwrap();
        assert!(has_secret_content(&dir.path().join("disparu.txt")));
        let plain = dir.path().join("note.txt");
        std::fs::write(&plain, "rien de secret").unwrap();
        assert!(!has_secret_content(&plain));
    }

    #[test]
    fn secret_names() {
        for name in [
            "github-recovery-codes.txt",
            "Backup Codes.pdf",
            "client_secret_123.json",
            "id_rsa",
            "cle.PEM",
            "cle.pem\n",
            ".env.local",
            "Mots de passe.xlsx",
            "secrets",
            "my_secret.txt",
        ] {
            assert!(SECRET_NAME.is_match(name), "{name}");
        }
        for name in ["secretariat.pdf", "facture.pdf", "cle.pem.txt", "my-id_rsa"] {
            assert!(!SECRET_NAME.is_match(name), "{name}");
        }
    }

    #[test]
    fn secret_contents() {
        assert_eq!(secret_content_rules().len(), 16);
        assert!(SECRET_CONTENT.is_match(b"x\n-----BEGIN OPENSSH PRIVATE KEY-----\n"));
        assert!(SECRET_CONTENT.is_match(b"{\"client_secret\" : 1}"));
        assert!(SECRET_CONTENT.is_match(b"token=ghp_abcdefghijklmnopqrstuvwxyz0123456789"));
        assert!(!SECRET_CONTENT.is_match(b"task-abcdefghijklmnopqrstuvwxyz"));
    }

    #[test]
    fn climbs_counts_the_longest_run() {
        assert_eq!(climbs("open('../../data.csv') + '../x'"), 2);
        assert_eq!(climbs("rien"), 0);
    }

    #[test]
    fn mentions_follow_the_python_rules() {
        let neighbours = Mentions::new([
            ("data", true),
            ("outils.py", false),
            ("api.ts", false),
            ("notes.txt", false),
        ]);
        assert_eq!(neighbours.cited("pd.read_csv('data/x.csv')"), vec![0]);
        assert_eq!(
            neighbours.cited("~/data/ et /home/data/"),
            Vec::<usize>::new()
        );
        assert_eq!(
            neighbours.cited("  import outils\nfrom './api'"),
            vec![1, 2]
        );
        assert_eq!(neighbours.cited("import outils_bis"), Vec::<usize>::new());
        assert_eq!(neighbours.cited("open(\"notes.txt\")"), vec![3]);
        assert!(neighbours.cites_any("from data import x"));
    }

    #[test]
    fn word_boundaries_are_those_of_python() {
        let neighbours = Mentions::new([("café.py", false)]);
        assert!(neighbours.cites_any("import café\n"));
        assert!(!neighbours.cites_any("import cafés\n"));
        assert!(!neighbours.cites_any("import café²\n")); // « ² » est un chiffre pour Python
        let spaced = Mentions::new([("outils.py", false)]);
        assert!(spaced.cites_any("\x1cimport outils"));
    }
}
