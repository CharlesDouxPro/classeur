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

pub mod hash;
pub mod rules;
mod tree;
pub mod walk;

#[cfg(feature = "python")]
mod python;

use std::sync::OnceLock;
use std::thread;

use rayon::{ThreadPool, ThreadPoolBuilder};

/// Ouvrir des fichiers en parallèle cesse d'aller plus vite au-delà de quelques fils, puis
/// ralentit (le noyau les sérialise) : 20 000 petits fichiers en 0,25 s avec 4 à 8 fils, en 0,47 s
/// avec 16, sur un Mac M4 Max.
const DISK_THREADS_MAX: usize = 8;

/// Fait *work* avec au plus [`DISK_THREADS_MAX`] fils : pour tout ce qui ouvre des fichiers.
pub(crate) fn on_disk_threads<R: Send>(work: impl FnOnce() -> R + Send) -> R {
    static POOL: OnceLock<Option<ThreadPool>> = OnceLock::new();
    let pool = POOL.get_or_init(|| {
        let cores = thread::available_parallelism().map_or(1, |n| n.get());
        ThreadPoolBuilder::new()
            .num_threads(cores.min(DISK_THREADS_MAX))
            .thread_name(|i| format!("classeur-disque-{i}"))
            .build()
            .ok()
    });
    match pool {
        Some(pool) => pool.install(work),
        None => work(),
    }
}
