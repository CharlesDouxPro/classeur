//! Cœur natif de classeur.
//!
//! - [`walk`] : le parcours d'un dossier, avec les règles de l'ancien parcours Python (fichiers
//!   cachés, liens, paquets, projets de code, scripts et leurs voisins, identifiants), mais en
//!   un seul passage, en parallèle, au lieu d'un reparcours par dossier ;
//! - [`hash`] : les empreintes SHA-256, en parallèle, reprises quand un fichier n'a pas bougé ;
//! - [`rules`] : les règles elles-mêmes, fichier par fichier ;
//! - `tree` : l'arborescence lue une fois, en parallèle, gardée en mémoire.
//!
//! Le module Python `classeur_core` n'est compilé qu'avec la fonctionnalité `python`.

pub mod cluster;
pub mod hash;
pub mod rules;
mod tree;
pub mod walk;

#[cfg(feature = "python")]
mod python;

use std::fs::{File, OpenOptions};
use std::io;
use std::path::Path;
use std::sync::OnceLock;
use std::thread;

use rayon::{ThreadPool, ThreadPoolBuilder};

/// Ouvrir des fichiers en parallèle cesse d'aller plus vite au-delà de quelques fils, puis
/// ralentit (le noyau les sérialise) : 20 000 petits fichiers en 0,25 s avec 4 à 8 fils, en 0,47 s
/// avec 16, sur un Mac M4 Max.
const DISK_THREADS_MAX: usize = 8;

/// Pile de chaque fil : le parcours descend d'un appel par niveau de dossier, et les fils de rayon
/// s'empilent des tâches volées en attendant. Réservée, pas occupée ; un dépassement tuerait l'appli.
const DISK_THREAD_STACK_BYTES: usize = 64 * 1024 * 1024;

/// Fait *work* avec au plus [`DISK_THREADS_MAX`] fils : pour tout ce qui ouvre des fichiers.
pub(crate) fn on_disk_threads<R: Send>(work: impl FnOnce() -> R + Send) -> R {
    static POOL: OnceLock<Option<ThreadPool>> = OnceLock::new();
    let pool = POOL.get_or_init(|| {
        let cores = thread::available_parallelism().map_or(1, |n| n.get());
        ThreadPoolBuilder::new()
            .num_threads(cores.min(DISK_THREADS_MAX))
            .stack_size(DISK_THREAD_STACK_BYTES)
            .thread_name(|i| format!("classeur-disque-{i}"))
            .build()
            .ok()
    });
    match pool {
        Some(pool) => pool.install(work),
        None => work(),
    }
}

/// Ouvre *path* s'il est un fichier ordinaire, sans jamais attendre : une file nommée glissée à sa
/// place après coup s'ouvre sans bloquer, puis est refusée.
pub(crate) fn open_regular(path: &Path) -> io::Result<File> {
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NONBLOCK); // sans effet sur la lecture d'un fichier ordinaire
    }
    let file = options.open(path)?;
    if file.metadata()?.is_file() {
        Ok(file)
    } else {
        Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "pas un fichier ordinaire",
        ))
    }
}
