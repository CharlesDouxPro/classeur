from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from classeur import sandbox as sandbox_mod
from classeur.embed import TfidfEmbedder, document_text
from classeur.organize import organize
from classeur.plan import apply, build
from classeur.safety import (
    MARKER,
    STATE_DIR,
    UnsafePathError,
    ensure_inside,
    looks_secret,
    require_sandbox,
)
from classeur.scan import scan
from classeur.understand import heuristic

from .conftest import snapshot


def _symlink_or_skip(target: Path, link: Path) -> None:
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("liens symboliques interdits ici (Windows sans mode développeur)")


def test_refuses_folder_without_marker(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(UnsafePathError, match="pas un bac à sable"):
        require_sandbox(tmp_path)


def test_refuses_home_even_with_marker() -> None:
    with pytest.raises(UnsafePathError):
        require_sandbox(Path.home())


def test_refuses_paths_escaping_the_sandbox(sandbox: Path) -> None:
    with pytest.raises(UnsafePathError):
        ensure_inside(sandbox, sandbox / ".." / "ailleurs.txt")
    with pytest.raises(UnsafePathError):
        ensure_inside(sandbox, sandbox / ".classeur" / "index.db")
    with pytest.raises(UnsafePathError):
        ensure_inside(sandbox, sandbox / MARKER)


def test_refuses_symlink_pointing_outside(sandbox: Path, tmp_path: Path) -> None:
    outside = tmp_path / "dehors.txt"
    outside.write_text("à moi")
    _symlink_or_skip(outside, sandbox / "lien.txt")
    with pytest.raises(UnsafePathError):
        ensure_inside(sandbox, sandbox / "lien.txt")


def test_create_never_deletes_a_regular_folder(tmp_path: Path) -> None:
    mine = tmp_path / "mes-documents"
    mine.mkdir()
    (mine / "important.txt").write_text("ne pas toucher")
    with pytest.raises(UnsafePathError):
        sandbox_mod.create(mine, force=True)
    assert (mine / "important.txt").read_text() == "ne pas toucher"


def test_full_run_leaves_outside_files_untouched(sandbox: Path, tmp_path: Path) -> None:
    """Scan, plan et apply dans le bac à sable : un dossier voisin et un lien restent intacts."""
    outside = tmp_path / "mes-fichiers"
    outside.mkdir()
    (outside / "facture.pdf").write_bytes((sandbox / "facture.pdf").read_bytes())
    _symlink_or_skip(outside, sandbox / "raccourci")
    before = snapshot(outside)
    mtime = (outside / "facture.pdf").stat().st_mtime

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")
    assert sandbox / "raccourci" in ignored
    vectors = TfidfEmbedder().embed([document_text(r) for r in records])
    apply(sandbox, build(sandbox, records, organize(records, vectors)))

    assert snapshot(outside) == before
    assert (outside / "facture.pdf").stat().st_mtime == mtime
    assert (sandbox / "raccourci").is_symlink()


def _messy_source(root: Path) -> Path:
    """Un faux Téléchargements : fichiers en vrac, une archive, un caché, un sous-dossier, un projet."""
    source = root / "source"
    (source / "sous").mkdir(parents=True)
    (source / "projet").mkdir()
    (source / "projet" / "package.json").write_text("{}")
    (source / "projet" / "index.txt").write_text("code")
    for i in range(8):
        (source / f"f{i}.txt").write_text(f"fichier {i}")
        (source / "sous" / f"s{i}.txt").write_text(f"sous-fichier {i}")
    with zipfile.ZipFile(source / "archive.zip", "w") as z:
        z.writestr("dedans.txt", "dans l'archive")
    (source / ".cache").write_text("caché")
    return source


def test_import_copies_without_touching_source(sandbox: Path, tmp_path: Path) -> None:
    source = _messy_source(tmp_path)
    before = snapshot(source)

    copied = sandbox_mod.import_copies(source, sandbox, limit=3)

    assert len(copied) == 3
    assert all(p.is_relative_to(sandbox) for p in copied)
    assert snapshot(source) == before


def test_import_samples_readable_top_level_files_reproducibly(sandbox: Path, tmp_path: Path) -> None:
    source = _messy_source(tmp_path)

    first = sandbox_mod.import_copies(source, sandbox, limit=5)
    names = sorted(p.name for p in first)
    for p in first:
        p.unlink()
    again = sandbox_mod.import_copies(source, sandbox, limit=5)

    assert all(p.parent == sandbox / "importés" / "source" for p in first)  # premier niveau seulement
    assert all(p.name.startswith("f") for p in first)  # ni l'archive, ni le caché
    assert names != [f"f{i}.txt" for i in range(5)]  # un tirage, pas les premiers par ordre alphabétique
    assert sorted(p.name for p in again) == names  # même graine, même tirage


def test_import_recursive_skips_projects(sandbox: Path, tmp_path: Path) -> None:
    source = _messy_source(tmp_path)

    copied = sandbox_mod.import_copies(source, sandbox, limit=100, recursive=True)

    assert len(copied) == 16  # 8 en vrac + 8 dans « sous », rien du projet
    assert not any("projet" in p.parts for p in copied)


FAKE_KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nAAAAfaux\n"  # coupé pour ne pas ressembler à une vraie clé


@pytest.mark.parametrize(
    ("name", "content", "secret"),
    [
        ("Backup-codes-camille.txt", "1234 5678", True),
        ("client_secret_123.apps.googleusercontent.com.json", "{}", True),
        ("id_ed25519", FAKE_KEY, True),
        ("notes.txt", FAKE_KEY, True),
        ("config.json", '{"installed": {"client_secret": "xyz"}}', True),
        ("serveur.pem", "x", True),
        ("facture.txt", "Total : 42 €", False),
        ("tokenizer.json", '{"model": "bpe"}', False),
    ],
)
def test_looks_secret(tmp_path: Path, name: str, content: str, secret: bool) -> None:
    path = tmp_path / name
    path.write_text(content)
    assert looks_secret(path) is secret


def test_scan_leaves_secret_files_in_place_and_unread(sandbox: Path) -> None:
    (sandbox / "Backup-codes-camille.txt").write_text("CODES DE SECOURS 1234 5678")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert sandbox / "Backup-codes-camille.txt" in ignored
    assert not any("Backup" in r.path for r in records)
    assert b"1234 5678" not in (sandbox / STATE_DIR / "index.db").read_bytes()


def test_code_tree_without_marker_is_left_whole(sandbox: Path) -> None:
    project = sandbox / "analyse"
    (project / "src").mkdir(parents=True)
    (project / "data").mkdir()
    (project / "src" / "main.py").write_text("open('../data/mesures.csv')")
    (project / "data" / "mesures.csv").write_text("a,b\n1,2\n")
    (project / "rapport.md").write_text("# Rapport d'analyse")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert project in ignored
    assert not any(r.path.startswith("analyse/") for r in records)


def test_folder_with_a_project_file_is_left_whole(sandbox: Path) -> None:
    project = sandbox / "outil"
    project.mkdir()
    (project / "requirements.txt").write_text("pandas\n")
    (project / "notes.md").write_text("# Notes")

    _, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert project in ignored


def test_loose_script_stays_with_the_files_it_uses(sandbox: Path) -> None:
    (sandbox / "prep.py").write_text("import outils\nimport pandas as pd\npd.read_csv('ventes.csv')\n")
    (sandbox / "outils.py").write_text("def f():\n    return 1\n")
    (sandbox / "ventes.csv").write_text("mois,total\njanvier,10\n")
    (sandbox / "seul.py").write_text("print('rien autour')\n")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert {sandbox / "prep.py", sandbox / "outils.py", sandbox / "ventes.csv"} <= set(ignored)
    assert "seul.py" in {r.path for r in records}  # script autonome : il peut être rangé


def test_messy_folder_with_a_stray_script_is_still_sorted(sandbox: Path) -> None:
    messy = sandbox / "vrac"
    messy.mkdir()
    for i in range(6):
        (messy / f"note{i}.md").write_text(f"# Note {i}")
    (messy / "convertir.py").write_text("print('autonome')\n")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert messy not in ignored
    assert {f"vrac/note{i}.md" for i in range(6)} | {"vrac/convertir.py"} <= {r.path for r in records}


def test_script_keeps_the_subfolder_it_reads(sandbox: Path) -> None:
    (sandbox / "data").mkdir()
    (sandbox / "data" / "mesures.csv").write_text("a,b\n1,2\n")
    (sandbox / "analyse.py").write_text("import pandas as pd\npd.read_csv('data/mesures.csv')\n")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert {sandbox / "data", sandbox / "analyse.py"} <= set(ignored)
    assert not any(r.path.startswith("data/") for r in records)


def test_only_the_project_inside_a_plain_folder_is_left_whole(sandbox: Path) -> None:
    archive = sandbox / "importés" / "Downloads"
    (archive / "projet" / "src").mkdir(parents=True)
    (archive / "projet" / "package.json").write_text("{}")
    (archive / "projet" / "src" / "index.js").write_text("require('./api')")
    (archive / "convertir.py").write_text("import os\nprint(os.path.expanduser('~/Downloads/'))\n")
    (archive / "facture.txt").write_text("Facture Électra Énergie, total 42 €")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert archive / "projet" in ignored
    assert sandbox / "importés" not in ignored and archive not in ignored
    assert {"importés/Downloads/convertir.py", "importés/Downloads/facture.txt"} <= {r.path for r in records}


def test_import_never_copies_secret_files(sandbox: Path, tmp_path: Path) -> None:
    source = _messy_source(tmp_path)
    (source / "Backup-codes-camille.txt").write_text("1234 5678")
    (source / "cle.txt").write_text(FAKE_KEY)

    copied = sandbox_mod.import_copies(source, sandbox, limit=100)

    assert {p.name for p in copied} == {f"f{i}.txt" for i in range(8)}


def test_create_empty_sandbox_holds_only_the_marker(tmp_path: Path) -> None:
    root = sandbox_mod.create(tmp_path / "vide", corpus=False)

    assert [p.name for p in root.iterdir()] == [MARKER]


def test_import_refuses_nested_folders(sandbox: Path) -> None:
    with pytest.raises(UnsafePathError):
        sandbox_mod.import_copies(sandbox.parent, sandbox)


def test_linked_loose_scripts_stay_put_without_freezing_their_folder(sandbox: Path) -> None:
    folder = sandbox / "Downloads"
    folder.mkdir()
    (folder / "exercices.ts").write_text("// lancer d'abord : python setup_data.py\n")
    (folder / "setup_data.py").write_text("print('données')\n")
    (folder / "facture.txt").write_text("Facture Électra Énergie, total 42 €")

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert folder not in ignored
    assert {folder / "exercices.ts", folder / "setup_data.py"} <= set(ignored)
    assert "Downloads/facture.txt" in {r.path for r in records}


def test_saved_web_page_stays_with_its_files_folder(sandbox: Path) -> None:
    (sandbox / "page_files").mkdir()
    (sandbox / "page_files" / "app.js").write_text("console.log(1)")
    (sandbox / "page.html").write_text('<script src="page_files/app.js"></script>')
    (sandbox / "autre_files").mkdir()
    (sandbox / "autre_files" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (sandbox / "autre.htm").write_text("<p>" + "x" * 70_000 + "</p>")  # lien hors de l'en-tête lu

    records, ignored = scan(sandbox, understand=heuristic, backend_name="h")

    assert {sandbox / "page.html", sandbox / "page_files"} <= set(ignored)
    assert {sandbox / "autre.htm", sandbox / "autre_files"} <= set(ignored)
    assert not any(r.path.endswith((".js", "logo.png")) for r in records)
