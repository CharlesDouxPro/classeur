"""Les plans ne changent pas quand on accélère : mêmes dossiers, mêmes noms, mêmes fichiers laissés.

Les références de `tests/fixtures/parity/` ont été produites par le code d'avant les
accélérations (parcours en Rust, lecture en parallèle, regroupement sans matrice dense).
Pour les refaire, volontairement : `CLASSEUR_REFAIRE_REFERENCES=1 uv run pytest tests/test_parity.py`.
"""

from __future__ import annotations

import json
import os
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy import sparse
from sklearn.cluster import AgglomerativeClustering

from classeur import ocr, organize, pipeline
from classeur import scan as scan_mod
from classeur.embed import TfidfEmbedder
from classeur.scan import scan

REFERENCES = Path(__file__).parent / "fixtures" / "parity"
REMAKE = os.environ.get("CLASSEUR_REFAIRE_REFERENCES") == "1"
CORES_FOR_TWO_READERS = 4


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
    """Force la lecture dans un seul processus, ou dans plusieurs même pour un petit bac.

    classeur lit avec la moitié des cœurs : une machine à 3 cœurs (le Mac de la CI) n'aurait
    qu'un lecteur ; on lui en prête assez pour en avoir deux.
    """
    monkeypatch.setattr(scan_mod, "PARALLEL_MIN_FILES", 1 if parallel else 10**9)
    monkeypatch.setattr(scan_mod, "FILES_PER_READER", 1)
    cores = max(CORES_FOR_TWO_READERS, os.cpu_count() or 0)
    monkeypatch.setattr(scan_mod.os, "cpu_count", lambda: cores)
    assert (scan_mod._readers(31) > 1) is parallel


@pytest.mark.parametrize("seed", range(6))
def test_grouping_matches_the_reference_algorithm(seed: int) -> None:
    """`organize.cluster` rend les mêmes groupes que le regroupement moyen de scikit-learn."""
    vectors = _documents(np.random.default_rng(seed))
    threshold = organize.THRESHOLDS["tfidf"][0]

    expected = _reference(vectors, threshold)

    assert _partition(organize.cluster(vectors, threshold)) == expected
    assert _partition(organize.cluster(sparse.csr_matrix(vectors), threshold)) == expected
    assert 3 < len(expected) < len(vectors) // 2  # le jeu de test forme bien des groupes


@pytest.mark.parametrize("seed", range(8))
def test_grouping_of_real_tfidf_vectors_matches_at_every_threshold(seed: int) -> None:
    """Sur un vrai TF-IDF de textes tirés au hasard, avec des documents en double (distances nulles,
    donc à égalité), en creux comme en dense, aux seuils des deux embedders."""
    vectors = TfidfEmbedder().embed(_texts(random.Random(seed), 250))
    dense = vectors.toarray()
    dense = dense[np.any(dense, axis=1)]  # scikit-learn refuse les vecteurs nuls
    for threshold in (*organize.THRESHOLDS["tfidf"], *organize.THRESHOLDS["st"], 0.3):
        expected = _reference(dense, threshold)
        assert _partition(organize.cluster(sparse.csr_matrix(dense), threshold)) == expected, threshold
        assert _partition(organize.cluster(dense, threshold)) == expected, threshold


def test_tfidf_vectors_stay_sparse() -> None:
    vectors = TfidfEmbedder().embed(_texts(random.Random(0), 50))

    assert sparse.issparse(vectors)  # jamais documents × vocabulaire en dense : des Go à 10 000


def test_a_document_without_any_kept_word_stays_alone() -> None:
    """scikit-learn refusait tout le regroupement dès qu'un vecteur était nul."""
    vectors = sparse.csr_matrix(np.array([[1.0, 0.0], [0.0, 0.0], [0.9, 0.1], [0.0, 0.0]]))

    assert _partition(organize.cluster(vectors, 0.85)) == {frozenset({0, 2}), frozenset({1}), frozenset({3})}


def test_grouping_leaves_the_vectors_untouched() -> None:
    vectors = sparse.csr_matrix((np.array([1.0, 2.0, 1.0]), np.array([2, 1, 0]), np.array([0, 2, 3])), shape=(2, 3))
    before = (vectors.data.copy(), vectors.indices.copy())  # colonnes non triées, comme venues d'ailleurs

    organize.cluster(vectors, 0.5)

    assert np.array_equal(vectors.data, before[0]) and np.array_equal(vectors.indices, before[1])


def test_fewer_than_two_documents_make_one_group_each() -> None:
    assert list(organize.cluster(np.zeros((0, 3)), 0.5)) == []
    assert list(organize.cluster(np.ones((1, 3)), 0.5)) == [0]


def _reference(vectors: np.ndarray, threshold: float) -> set[frozenset[int]]:
    model = AgglomerativeClustering(n_clusters=None, metric="cosine", linkage="average", distance_threshold=threshold)
    return _partition(model.fit_predict(vectors))


WORDS = [f"mot{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}" for i in range(400)]


def _texts(rng: random.Random, count: int) -> list[str]:
    """Des textes à thèmes (vocabulaire de Zipf), dont 15 % de doubles."""
    texts: list[str] = []
    for _ in range(count):
        if texts and rng.random() < 0.15:
            texts.append(rng.choice(texts))
            continue
        theme = rng.randrange(8)
        size = rng.randint(3, 40)
        texts.append(" ".join(WORDS[min(int(rng.paretovariate(1.2)) * 8 + theme, len(WORDS) - 1)] for _ in range(size)))
    return texts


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
