"""Les plans ne changent pas quand on accélère : mêmes dossiers, mêmes noms, mêmes fichiers laissés.

Les références de `tests/fixtures/parity/` ont été produites par le code d'avant les
accélérations (parcours en Rust, lecture en parallèle, regroupement sans matrice dense).
Pour les refaire, volontairement : `CLASSEUR_REFAIRE_REFERENCES=1 uv run pytest tests/test_parity.py`.
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from classeur import ocr, organize, pipeline
from classeur import scan as scan_mod
from classeur.scan import scan

REFERENCES = Path(__file__).parent / "fixtures" / "parity"
REMAKE = os.environ.get("CLASSEUR_REFAIRE_REFERENCES") == "1"


def _plan_of(root: Path) -> dict[str, object]:
    runner, backend = pipeline.fiche_runner("heuristic")
    records, ignored = scan(root, understand=runner, backend_name=backend)
    placements, _ = pipeline.propose(root, records)
    return {
        "placements": {r.path: f"{p.folder}/{p.name}" for r, p in zip(records, placements, strict=True)},
        "ignored": sorted(p.relative_to(root).as_posix() for p in ignored),
    }


def _check(name: str, plan: dict[str, object]) -> None:
    reference = REFERENCES / f"{name}.json"
    if REMAKE:
        reference.parent.mkdir(parents=True, exist_ok=True)
        reference.write_text(json.dumps(plan, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    expected = json.loads(reference.read_text(encoding="utf-8"))
    assert plan["ignored"] == expected["ignored"]
    changed = {
        path: (expected["placements"].get(path), place)
        for path, place in plan["placements"].items()
        if expected["placements"].get(path) != place
    }
    assert not changed, f"plan différent de la référence : {changed}"
    assert set(plan["placements"]) == set(expected["placements"])


@pytest.mark.parametrize("parallel", [False, True], ids=["un-processus", "en-parallele"])
def test_the_demo_plan_is_unchanged_without_ocr(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, parallel: bool
) -> None:
    monkeypatch.setenv("CLASSEUR_OCR", "none")  # le même résultat sur les trois systèmes
    _reading_mode(monkeypatch, parallel)
    _check("bac-sans-ocr", _plan_of(sandbox))


@pytest.mark.skipif(not ocr.available() or ocr.engine_name() != "vision", reason="OCR Apple Vision seulement")
@pytest.mark.parametrize("parallel", [False, True], ids=["un-processus", "en-parallele"])
def test_the_demo_plan_is_unchanged_with_vision(sandbox: Path, monkeypatch: pytest.MonkeyPatch, parallel: bool) -> None:
    _reading_mode(monkeypatch, parallel)
    _check("bac-vision", _plan_of(sandbox))


def test_parallel_reading_reports_each_file_once_and_keeps_the_order(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLASSEUR_OCR", "none")
    _reading_mode(monkeypatch, parallel=True)
    read: list[str] = []

    records, _ = scan_mod.scan(sandbox, progress=read.append)
    again, _ = scan_mod.scan(sandbox, progress=read.append)

    walked = [p.relative_to(sandbox).as_posix() for p in scan_mod.walk(sandbox)[0]]
    assert [r.path for r in records] == walked == [r.path for r in again]
    assert sorted(read) == sorted(walked)  # une fois chacun, et rien à relire la seconde fois


def test_stopping_a_parallel_reading_does_not_wait_for_the_whole_queue(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quitter l'appli en pleine analyse : Python finit ce qui est confié aux lecteurs, pas plus."""
    monkeypatch.setenv("CLASSEUR_OCR", "none")
    _reading_mode(monkeypatch, parallel=True)
    submitted: list[Path] = []

    class Counting(ProcessPoolExecutor):
        def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
            submitted.append(args[0])
            return super().submit(fn, *args, **kwargs)

    monkeypatch.setattr(scan_mod, "ProcessPoolExecutor", Counting)
    files = scan_mod.walk(sandbox)[0] * 20

    reading = scan_mod._read_all(files, sandbox, None)
    next(reading)
    reading.close()

    assert len(submitted) <= scan_mod._readers(len(files)) * scan_mod.QUEUED_PER_READER < len(files)


def _reading_mode(monkeypatch: pytest.MonkeyPatch, parallel: bool) -> None:
    """Force la lecture dans un seul processus, ou dans plusieurs même pour un petit bac."""
    monkeypatch.setattr(scan_mod, "PARALLEL_MIN_FILES", 1 if parallel else 10**9)
    monkeypatch.setattr(scan_mod, "FILES_PER_READER", 1)
    assert (scan_mod._readers(31) > 1) is parallel


@pytest.mark.parametrize("seed", range(6))
def test_grouping_matches_the_reference_algorithm(seed: int) -> None:
    """`organize.cluster` rend les mêmes groupes que le regroupement moyen de scikit-learn."""
    from sklearn.cluster import AgglomerativeClustering

    vectors = _documents(np.random.default_rng(seed))
    threshold = organize.THRESHOLDS["tfidf"][0]

    expected = AgglomerativeClustering(
        n_clusters=None, metric="cosine", linkage="average", distance_threshold=threshold
    ).fit_predict(vectors)
    labels = organize.cluster(vectors, threshold)

    assert _partition(labels) == _partition(expected)
    assert 3 < len(set(expected)) < len(vectors) // 2  # le jeu de test forme bien des groupes


def _documents(rng: np.random.Generator, count: int = 300, dims: int = 400) -> np.ndarray:
    """Des vecteurs creux façon TF-IDF : un sujet principal, parfois un second, un peu de bruit."""
    topics = np.zeros((12, dims))
    for topic in topics:
        topic[rng.choice(dims, 25, replace=False)] = rng.random(25)
    rows = []
    for _ in range(count):
        main, other = rng.integers(len(topics), size=2)
        noise = (rng.random(dims) < 0.03) * rng.random(dims)
        rows.append(topics[main] + rng.random() * 0.6 * topics[other] + 0.5 * noise)
    vectors = np.vstack(rows)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def _partition(labels: np.ndarray) -> set[frozenset[int]]:
    groups: dict[int, set[int]] = {}
    for i, label in enumerate(labels):
        groups.setdefault(int(label), set()).add(i)
    return {frozenset(g) for g in groups.values()}
