"""Le chemin commun à la ligne de commande et à l'application : fiches, puis plan.

`fiche_runner` choisit le moteur des fiches (règles ou LLM local, GLiNER en option),
`propose` calcule les embeddings, regroupe, nomme et construit le plan ; `place_arrivals`
fait de même pour des fichiers qui entrent dans un classeur déjà rangé. Rien n'écrit :
l'appelant enregistre le plan (`Plan.save`).
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

from classeur import arrivals as arrivals_mod
from classeur import embed as embed_mod
from classeur import llm, organize, understand
from classeur import plan as plan_mod
from classeur.organize import Placement
from classeur.scan import Record

Understand = Callable[[list[Record]], list[dict[str, Any]]]


class IncompleteIndexError(RuntimeError):
    """L'index n'a pas encore de fiche pour chaque fichier."""


def fiche_runner(fiches: str = "heuristic", ner: str = "none") -> tuple[Understand, str]:
    """Le moteur des fiches et son nom dans l'index (« heuristic+none », « llm+gliner »…)."""
    runner = understand.heuristic if fiches == "heuristic" else understand.llm()
    if ner == "gliner":
        runner = understand.with_gliner(runner)
    return runner, f"{fiches}+{ner}"


def propose(
    root: Path,
    records: list[Record],
    embedder: str = "tfidf",
    noms: str = "heuristic",
    seuil: float | None = None,
    seuil_parent: float | None = None,
) -> tuple[list[Placement], plan_mod.Plan]:
    """Regroupe et nomme les fichiers indexés ; rend leurs places et le plan (non enregistré)."""
    placements = _organize(records, embedder, noms, seuil, seuil_parent)
    return placements, plan_mod.build(root, records, placements)


def place_arrivals(
    present: list[Record], arrivals: list[Record], embedder: str = "tfidf", noms: str = "heuristic"
) -> list[arrivals_mod.Arrival]:
    """La place de chaque arrivant dans le classeur *present*, regroupés tous ensemble."""
    if not arrivals:
        return []
    placements = _organize([*present, *arrivals], embedder, noms)
    return arrivals_mod.place(present, arrivals, placements)


def _organize(
    records: list[Record],
    embedder: str,
    noms: str,
    seuil: float | None = None,
    seuil_parent: float | None = None,
) -> list[Placement]:
    if not records or any(r.fiche is None for r in records):
        raise IncompleteIndexError("Index incomplet : lance d'abord `classeur scan`.")
    model = embed_mod.get_embedder(embedder)
    vectors = model.embed([embed_mod.document_text(r) for r in records])
    default = organize.THRESHOLDS["st" if embedder.startswith("st") else "tfidf"]
    thresholds = (seuil or default[0], seuil_parent or default[1])
    namer = understand.llm_group_namer() if noms == "llm" else None
    return organize.organize(records, vectors, thresholds, namer=namer)


def models_installed() -> bool:
    """Vrai si les modèles locaux (embeddings et LLM) sont installés : `uv sync --extra models`.

    Faux aussi quand `CLASSEUR_LLM` nomme un moteur inconnu : l'analyse avec modèles
    dirait alors pourquoi.
    """
    try:
        engine_module = "mlx_lm" if llm.engine_name() == "mlx" else "llama_cpp"
    except ValueError:
        return False
    return all(importlib.util.find_spec(name) is not None for name in ("sentence_transformers", engine_module))
