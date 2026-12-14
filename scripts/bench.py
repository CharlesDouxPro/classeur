"""Mesure la vitesse de classeur sur des corpus générés : parcours, lecture, relecture, regroupement.

    uv run python scripts/bench.py                       # 60 lots de documents, arbre de 50 000 fichiers
    uv run python scripts/bench.py --lots 10 --arbre 0   # plus court
    uv run python scripts/bench.py --json mesures.json   # pour comparer avant / après

Tout est créé dans un dossier temporaire (bacs à sable), puis effacé : jamais de vrais fichiers.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from classeur import embed, organize, pipeline, sandbox
from classeur import scan as scan_mod
from classeur.workspace import Workspace

DOCUMENTS = (".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md", ".jpg", ".png", "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lots", type=int, default=60, help="copies du corpus de démonstration (26 documents chacune)")
    parser.add_argument("--arbre", type=int, default=50_000, help="petits fichiers pour mesurer parcours et empreintes")
    parser.add_argument("--groupes", type=int, default=10_000, help="documents pour mesurer le regroupement seul")
    parser.add_argument("--json", type=Path, help="enregistre les mesures dans ce fichier")
    args = parser.parse_args()

    base = Path(tempfile.mkdtemp(prefix="classeur-bench-"))
    results: dict[str, Any] = {}
    try:
        records = _documents(base, args.lots, results) if args.lots else []
        if args.arbre:
            _tree(base, args.arbre, results)
        if args.groupes and records:
            _grouping(records, args.groupes, results)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for name, value in results.items():
        print(f"{name:42} {value}")
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


def _documents(base: Path, lots: int, results: dict[str, Any]) -> list[scan_mod.Record]:
    """*lots* copies du corpus de démonstration, chaque fichier rendu unique (sinon le cache le relirait pas)."""
    template = sandbox.create(base / "modele")
    root = sandbox.create(base / "documents", corpus=False)
    sources = [p for p in sorted(template.rglob("*")) if p.is_file() and _is_document(p, template)]
    for lot in range(lots):
        for source in sources:
            target = root / f"lot-{lot:03d}" / source.relative_to(template)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes() + _unique_tail(source, lot))
    _settle()
    runner, backend = pipeline.fiche_runner("heuristic")

    files, _ = _timed(results, "documents : parcours", lambda: scan_mod.walk(root))
    cold = f"documents : lecture à froid ({len(files)} fichiers)"
    records, _ = _timed(results, cold, lambda: scan_mod.scan(root, runner, backend))
    results["documents : ms par fichier"] = round(results[cold] * 1000 / len(files), 1)
    results["documents : erreurs de lecture"] = sum(1 for r in records if r.extraction.get("error"))
    _timed(results, "documents : relecture (rien n'a changé)", lambda: scan_mod.scan(root, runner, backend))
    _timed(results, "documents : regroupement et plan", lambda: pipeline.propose(root, records))
    return records


def _tree(base: Path, count: int, results: dict[str, Any]) -> None:
    """*count* petits fichiers texte, 100 par dossier, sur 3 niveaux."""
    root = sandbox.create(base / "arbre", corpus=False)
    for i in range(count):
        folder = root / f"a{i // 10_000:02d}" / f"b{i // 1_000 % 10:02d}" / f"c{i // 100 % 10:02d}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"note-{i:06d}.txt").write_text(f"Note numéro {i}\n" * 8, encoding="utf-8")
    _settle()
    runner, backend = pipeline.fiche_runner("heuristic")
    _timed(results, f"arbre : parcours ({count} fichiers)", lambda: scan_mod.walk(root))
    _timed(results, "arbre : lecture à froid", lambda: scan_mod.scan(root, runner, backend))
    _timed(results, "arbre : relecture (rien n'a changé)", lambda: scan_mod.scan(root, runner, backend))
    workspace = Workspace(root)
    _timed(results, "arbre : espace de travail, premier suivi", workspace.check)
    _timed(results, "arbre : espace de travail, revérification", workspace.check)
    (root / "a00" / "b00").rename(root / "a00" / "b00 renommé")
    _timed(results, "arbre : espace de travail, dossier renommé", workspace.check)


def _grouping(records: list[scan_mod.Record], count: int, results: dict[str, Any]) -> None:
    """Embeddings TF-IDF et regroupement de *count* documents : les textes du corpus, répétés (« pièce12 »
    ne fait pas un mot), donc beaucoup de distances à égalité.

    Dans un processus à part, pour mesurer la mémoire réelle ajoutée par le regroupement : celle du
    cœur natif échappe à tracemalloc.
    """
    texts = [f"{embed.document_text(records[i % len(records)])} pièce{i}" for i in range(count)]
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        embed_s, group_s, extra_mb = pool.submit(_group, texts).result()
    results[f"regroupement : embeddings ({count} documents)"] = embed_s
    results["regroupement : groupes"] = group_s
    results["regroupement : mémoire ajoutée (Mo)"] = extra_mb


def _group(texts: list[str]) -> tuple[float, float, int | None]:
    """(secondes d'embeddings, secondes de regroupement, Mo de mémoire réelle ajoutés au pic)."""
    start = time.perf_counter()
    vectors = embed.get_embedder("tfidf").embed(texts)
    embedded = time.perf_counter()
    before = _peak_rss()
    organize.cluster(vectors, organize.THRESHOLDS["tfidf"][0])
    grouped = time.perf_counter()
    after = _peak_rss()
    extra = None if before is None or after is None else round((after - before) / 1e6)
    return round(embedded - start, 3), round(grouped - embedded, 3), extra


def _peak_rss() -> int | None:
    """Le pic de mémoire réelle du processus, en octets (rien sous Windows)."""
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024  # Linux : en Ko


def _settle() -> None:
    """Attend que les fichiers créés à l'instant ne soient plus « trop récents » pour l'index
    (`scan.RACY_WINDOW_NS`) : un vrai classeur n'est pas écrit juste avant d'être analysé."""
    time.sleep(scan_mod.RACY_WINDOW_NS / 1e9)


def _timed(results: dict[str, Any], name: str, action: Callable[[], Any]) -> Any:
    start = time.perf_counter()
    value = action()
    results[name] = round(time.perf_counter() - start, 3)
    return value


def _is_document(path: Path, root: Path) -> bool:
    parts = path.relative_to(root).parts
    return not any(p.startswith(".") for p in parts) and "mon-site" not in parts and path.suffix.lower() in DOCUMENTS


def _unique_tail(path: Path, lot: int) -> bytes:
    """Quelques octets en fin de fichier : ignorés par les lecteurs, mais l'empreinte change."""
    if path.suffix.lower() in (".txt", ".md"):
        return f"\nlot {lot}\n".encode()
    return f"\n%lot {lot}\n".encode() if path.suffix.lower() in (".pdf", "") else lot.to_bytes(4, "big")


if __name__ == "__main__":
    main()
