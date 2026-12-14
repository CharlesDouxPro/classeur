from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import classeur_core
import pytest

from classeur import extract as extract_mod
from classeur import scan as scan_mod
from classeur.embed import TfidfEmbedder, document_text
from classeur.organize import Placement, organize
from classeur.plan import Move, Plan, apply, build, undo
from classeur.safety import STATE_DIR
from classeur.scan import SECRET_RULES_KEY, STAMP_COLUMNS, Index, Record, scan
from classeur.understand import heuristic

from .conftest import needs_inode, snapshot


def _plan(sandbox: Path) -> tuple[list[Record], list[Placement], Plan]:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    vectors = TfidfEmbedder().embed([document_text(r) for r in records])
    placements = organize(records, vectors)
    return records, placements, build(sandbox, records, placements)


def _folder_of(records: list[Record], placements: list[Placement], path: str) -> str:
    return next(p.folder for r, p in zip(records, placements) if r.path == path)


def test_groups_documents_by_meaning(sandbox: Path) -> None:
    records, placements, _ = _plan(sandbox)
    energy = {_folder_of(records, placements, p) for p in ("facture.pdf", "facture(1).pdf", "vieux trucs/facture_old.pdf")}
    atlas = {_folder_of(records, placements, p) for p in ("CR reunion 12-03.docx", "export.xlsx", "notes.md", "cahier_des_charges.pdf")}
    photos = {_folder_of(records, placements, f"IMG_{n}.jpg") for n in (2041, 2042, 2043)}
    assert len(energy) == 1 and "Électra Énergie" in energy.pop()
    assert atlas == {"Projet Atlas"}
    assert photos == {"Photos"}


def test_names_files_from_their_content(sandbox: Path) -> None:
    records, placements, _ = _plan(sandbox)
    names = {r.path: p.name for r, p in zip(records, placements)}
    assert names["facture.pdf"] == "2025-01-15 Facture Électra Énergie.pdf"
    assert names["telechargement"].endswith(".pdf")  # extension retrouvée
    assert names["document.pdf"] == "2025-01 Bulletin de paie Orion Conseil.pdf"
    assert "Camille Martin" not in names["releve.pdf"]  # le propriétaire ne nomme rien


def test_plan_moves_nothing(sandbox: Path) -> None:
    before = snapshot(sandbox)
    _plan(sandbox)
    assert snapshot(sandbox) == before


def test_apply_then_undo_restores_everything(sandbox: Path) -> None:
    before = snapshot(sandbox)
    dirs_before = sorted(str(p.relative_to(sandbox)) for p in sandbox.rglob("*") if p.is_dir() and ".classeur" not in p.parts)
    _, _, the_plan = _plan(sandbox)

    report = apply(sandbox, the_plan)
    assert report.moved == len(the_plan.moves) > 0
    after = snapshot(sandbox)
    assert sorted(after.values()) == sorted(before.values())  # mêmes contenus, rien perdu
    assert after != before
    assert not (sandbox / "vieux trucs").exists()  # dossier vidé par le rangement

    assert undo(sandbox).restored == report.moved
    assert snapshot(sandbox) == before
    dirs_after = sorted(str(p.relative_to(sandbox)) for p in sandbox.rglob("*") if p.is_dir() and ".classeur" not in p.parts)
    assert dirs_after == dirs_before


def test_apply_skips_files_changed_since_plan(sandbox: Path) -> None:
    _, _, the_plan = _plan(sandbox)
    (sandbox / "notes.md").write_text("modifié entre-temps")
    report = apply(sandbox, the_plan)
    assert any("notes.md" in line and "modifié" in line for line in report.skipped)
    assert (sandbox / "notes.md").read_text() == "modifié entre-temps"


def test_apply_never_overwrites(sandbox: Path) -> None:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    sha = {r.path: r.sha256 for r in records}
    plan = Plan(str(sandbox), "now", [Move("facture.pdf", "notes.md", sha["facture.pdf"], "facture")])
    before = snapshot(sandbox)
    report = apply(sandbox, plan)
    assert report.moved == 0
    assert snapshot(sandbox) == before


def test_apply_handles_swaps(sandbox: Path) -> None:
    records, _ = scan(sandbox, understand=heuristic, backend_name="h")
    sha = {r.path: r.sha256 for r in records}
    plan = Plan(
        str(sandbox),
        "now",
        [Move("crepes.md", "notes.md", sha["crepes.md"], "x"), Move("notes.md", "crepes.md", sha["notes.md"], "x")],
    )
    before = snapshot(sandbox)
    assert apply(sandbox, plan).moved == 2
    assert snapshot(sandbox)["notes.md"] == before["crepes.md"]
    undo(sandbox)
    assert snapshot(sandbox) == before


def test_apply_refuses_plan_made_for_another_folder(sandbox: Path, tmp_path: Path) -> None:
    plan = Plan(str(tmp_path / "ailleurs"), "now", [])
    with pytest.raises(ValueError):
        apply(sandbox, plan)


def test_rescan_rereads_files_when_the_extractor_changes(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[str] = []
    scan(sandbox, progress=read.append)
    count = len(read)
    read.clear()

    scan(sandbox, progress=read.append)
    assert read == []  # même extracteur : l'index suffit

    monkeypatch.setattr(extract_mod, "EXTRACTOR_VERSION", extract_mod.EXTRACTOR_VERSION + 1)
    scan(sandbox, progress=read.append)
    assert len(read) == count  # extracteur corrigé : tout est relu


@pytest.mark.usefixtures("settled")
def test_rescan_of_an_untouched_folder_neither_hashes_nor_rewrites(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan(sandbox)
    known: list[int] = []
    hash_files = classeur_core.stat_and_hash

    def spying(paths, states):
        known.append(sum(state is not None for state in states))
        return hash_files(paths, states)

    written: list[str] = []
    monkeypatch.setattr(classeur_core, "stat_and_hash", spying)
    monkeypatch.setattr(Index, "upsert", lambda self, record, stamped=None: written.append(record.path))

    records, _ = scan(sandbox)

    assert known == [len(records)]  # chaque empreinte reprise de l'état connu, sans relire
    assert written == []  # rien n'a bougé : l'index n'est pas réécrit


@pytest.mark.usefixtures("settled")
@needs_inode
def test_the_files_of_a_renamed_folder_are_not_hashed_again(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Renommer un dossier ne touche pas ses fichiers : leur état se retrouve par l'inode."""
    scan(sandbox)
    (sandbox / "vieux trucs").rename(sandbox / "archives")
    reused: list[tuple[int, int]] = []
    hash_files = classeur_core.stat_and_hash

    def spying(paths, states):
        result = hash_files(paths, states)
        reused.append((sum(s is not None and tuple(s) == tuple(n) for s, n in zip(states, result)), len(result)))
        return result

    monkeypatch.setattr(classeur_core, "stat_and_hash", spying)

    scan(sandbox)

    [(known, total)] = reused
    assert known == total  # les fichiers d'« archives » compris


@pytest.mark.usefixtures("settled")
def test_the_walk_skips_known_files_only_under_the_same_secret_rule(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    records, _ = scan(sandbox)
    given: list[int | None] = []
    native_walk = classeur_core.walk

    def spying(root, known=None):
        given.append(None if known is None else len(known))
        return native_walk(root, known)

    monkeypatch.setattr(classeur_core, "walk", spying)
    scan(sandbox)
    with closing(sqlite3.connect(sandbox / STATE_DIR / "index.db")) as db:
        db.execute("update meta set value = 'règle précédente' where key = ?", (SECRET_RULES_KEY,))
        db.commit()
    scan(sandbox)
    scan(sandbox)

    # connus avec la même règle, puis tout est flairé à nouveau, puis la règle est de nouveau la bonne
    assert given == [len(records), None, len(records)]


@pytest.mark.usefixtures("settled")
def test_an_index_from_a_previous_version_is_upgraded_without_rereading(sandbox: Path) -> None:
    scan(sandbox)
    with closing(sqlite3.connect(sandbox / STATE_DIR / "index.db")) as db:
        for column in STAMP_COLUMNS:
            db.execute(f"alter table files drop column {column}")
        db.commit()
    read: list[str] = []

    scan(sandbox, progress=read.append)

    assert read == []  # reconnus par leur empreinte, comme avant
    with closing(sqlite3.connect(sandbox / STATE_DIR / "index.db")) as db:
        assert db.execute("select count(*) from files where mtime_ns is null").fetchone() == (0,)


def test_a_file_just_modified_keeps_no_state(sandbox: Path) -> None:
    scan(sandbox)  # tout vient d'être copié dans le bac à sable

    with closing(sqlite3.connect(sandbox / STATE_DIR / "index.db")) as db:
        assert db.execute("select count(*) from files where mtime_ns is not null").fetchone() == (0,)


def test_a_file_changed_during_the_scan_is_sniffed_again_next_time(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # disque dont l'horloge retarde (partage réseau) : les dates ne disent rien de récent, seul
    # l'état pris avant le flair protège
    monkeypatch.setattr(scan_mod, "RACY_WINDOW_NS", -(10**18))
    records, _ = scan(sandbox)
    target = sandbox / next(r.path for r in records if r.path.endswith((".md", ".txt")))
    hash_files = classeur_core.stat_and_hash

    def rewritten_meanwhile(paths, states):  # entre le flair du parcours et l'empreinte
        target.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n", encoding="utf-8")
        monkeypatch.setattr(classeur_core, "stat_and_hash", hash_files)
        return hash_files(paths, states)

    monkeypatch.setattr(classeur_core, "stat_and_hash", rewritten_meanwhile)
    scan(sandbox)
    _, ignored = scan(sandbox)

    assert target in ignored  # son nouvel état n'a pas été retenu comme « sans identifiants »


def test_a_file_rewritten_with_its_old_date_is_read_again(sandbox: Path) -> None:
    records, _ = scan(sandbox)
    old = next(r for r in records if r.path.endswith((".md", ".txt")))
    path = sandbox / old.path
    before = path.stat()
    data = path.read_bytes()
    path.write_bytes(data[:-1] + (b"Y" if data.endswith(b"X") else b"X"))  # même taille
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))  # comme `cp -p` ou `rsync -t`

    again, _ = scan(sandbox)

    assert next(r for r in again if r.path == old.path).sha256 != old.sha256


def test_rescan_after_apply_reuses_the_index(sandbox: Path) -> None:
    _, _, the_plan = _plan(sandbox)
    apply(sandbox, the_plan)
    calls: list[int] = []

    def counting(records):
        calls.append(len(records))
        return heuristic(records)

    scan(sandbox, understand=counting, backend_name="h")
    assert calls == []  # fichiers déplacés mais identiques : rien à relire
