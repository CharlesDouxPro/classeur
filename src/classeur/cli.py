"""Ligne de commande : `classeur sandbox create`, `scan`, `plan`, `apply`, `undo`."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table
from rich.tree import Tree

from classeur import pipeline, plan as plan_mod, sandbox as sandbox_mod
from classeur.safety import UnsafePathError, require_sandbox
from classeur.scan import load_records, scan as scan_root

app = typer.Typer(help="Range les fichiers d'un dossier par sens, entièrement en local.", no_args_is_help=True)
sandbox_app = typer.Typer(help="Bac à sable de test : le seul endroit où classeur écrit.", no_args_is_help=True)
app.add_typer(sandbox_app, name="sandbox")
console = Console()

DEFAULT_SANDBOX = Path("sandbox")
RootArg = typer.Argument(DEFAULT_SANDBOX, help="Le bac à sable (par défaut ./sandbox).")


def _root(root: Path) -> Path:
    try:
        return require_sandbox(root)
    except UnsafePathError as e:
        console.print(f"[red]Refusé :[/red] {e}")
        raise typer.Exit(2) from e


# --------------------------------------------------------------------------
# Bac à sable
# --------------------------------------------------------------------------


@sandbox_app.command("create")
def sandbox_create(
    path: Path = typer.Option(DEFAULT_SANDBOX, "--path", help="Où créer le bac à sable."),
    force: bool = typer.Option(False, "--force", help="Recrée un bac à sable existant."),
    vide: bool = typer.Option(False, "--vide", help="Sans documents fictifs (pour y importer de vrais fichiers)."),
) -> None:
    """Crée un faux dossier en désordre fait de documents fictifs (ou vide)."""
    try:
        root = sandbox_mod.create(path, force=force, corpus=not vide)
    except UnsafePathError as e:
        console.print(f"[red]Refusé :[/red] {e}")
        raise typer.Exit(2) from e
    count = sum(1 for p in root.rglob("*") if p.is_file())
    console.print(f"Bac à sable prêt : [bold]{root}[/bold] ({count} fichiers)")


@sandbox_app.command("import")
def sandbox_import(
    source: Path = typer.Argument(..., help="Dossier à échantillonner (lu seulement, jamais modifié)."),
    path: Path = typer.Option(DEFAULT_SANDBOX, "--path", help="Le bac à sable."),
    limit: int = typer.Option(50, help="Nombre maximum de fichiers copiés."),
    recursif: bool = typer.Option(False, "--recursif", help="Inclut les sous-dossiers (projets et applications exclus)."),
    graine: int = typer.Option(sandbox_mod.DEFAULT_SEED, help="Graine du tirage : la même graine refait le même échantillon."),
) -> None:
    """Copie un échantillon tiré au hasard de vrais fichiers dans le bac à sable (copie seule)."""
    root = _root(path)
    copied = sandbox_mod.import_copies(source, root, limit=limit, recursive=recursif, seed=graine)
    console.print(f"{len(copied)} fichiers copiés dans {root / 'importés'} ; la source n'a pas été modifiée.")


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------


@app.command()
def scan(
    root: Path = RootArg,
    fiches: str = typer.Option("heuristic", help="Moteur des fiches : heuristic | llm."),
    ner: str = typer.Option("none", help="Entités : none | gliner."),
    force: bool = typer.Option(False, "--force", help="Refait toutes les fiches (prompt ou modèle changé)."),
) -> None:
    """Lit chaque fichier (texte natif, OCR si besoin) et établit sa fiche."""
    root = _root(root)
    runner, backend = pipeline.fiche_runner(fiches, ner)
    with console.status("Lecture des fichiers…") as status:
        records, ignored = scan_root(
            root,
            understand=runner,
            backend_name=backend,
            progress=lambda p: status.update(f"Lecture : {p}"),
            force=force,
        )
    console.print(f"{len(records)} fichiers indexés, {len(ignored)} éléments laissés en place.")
    for path in ignored:
        console.print(f"  [dim]laissé en place : {path.relative_to(root)}[/dim]")
    _print_fiches(records)


@app.command()
def show(root: Path = RootArg) -> None:
    """Affiche les fiches de l'index."""
    _print_fiches(load_records(_root(root)))


@app.command()
def plan(
    root: Path = RootArg,
    embedder: str = typer.Option("tfidf", "--embed", help="Embeddings : tfidf | st | st:<modèle>."),
    seuil: float | None = typer.Option(None, help="Distance cosinus de regroupement des documents."),
    seuil_parent: float | None = typer.Option(None, help="Distance de regroupement des dossiers."),
    noms: str = typer.Option("heuristic", help="Noms des dossiers thématiques : heuristic | llm."),
) -> None:
    """Propose une arborescence et des noms ; n'écrit que le plan."""
    root = _root(root)
    records = load_records(root)
    try:
        with console.status("Embeddings, regroupement et nommage…"):
            placements, the_plan = pipeline.propose(root, records, embedder, noms, seuil, seuil_parent)
    except pipeline.IncompleteIndexError as e:
        console.print(f"[yellow]{e}[/yellow]")
        raise typer.Exit(1) from e
    path = the_plan.save(root)
    _print_tree(root, records, placements)
    console.print(
        f"\n{len(the_plan.moves)} déplacements proposés, enregistrés dans {path.relative_to(root.parent)}."
        "\nRien n'a bougé. Pour appliquer : [bold]classeur apply[/bold]"
    )


@app.command()
def apply(
    root: Path = RootArg,
    yes: bool = typer.Option(False, "--yes", "-y", help="Ne pas demander confirmation."),
) -> None:
    """Applique le dernier plan, avec un journal pour pouvoir annuler."""
    root = _root(root)
    try:
        the_plan = plan_mod.Plan.load(root)
    except FileNotFoundError as e:
        console.print(f"[yellow]{e}[/yellow]")
        raise typer.Exit(1) from e
    if not yes and not typer.confirm(f"Déplacer {len(the_plan.moves)} fichiers dans {root} ?"):
        raise typer.Exit(0)
    run = plan_mod.import_files if the_plan.source else plan_mod.apply  # arrivants d'un autre dossier
    report = run(root, the_plan)
    console.print(f"{report.moved} fichiers rangés.")
    for line in report.skipped:
        console.print(f"  [yellow]ignoré[/yellow] {line}")
    if report.journal:
        console.print(f"Journal : {report.journal.name}. Pour revenir en arrière : [bold]classeur undo[/bold]")


@app.command()
def undo(root: Path = RootArg) -> None:
    """Annule le dernier rangement appliqué."""
    root = _root(root)
    report = plan_mod.undo(root)
    if report.journal is None:
        console.print("Rien à annuler.")
        return
    console.print(f"{report.restored} fichiers remis à leur place.")
    for reason in report.left:
        console.print(f"  resté en place : {reason}")
    if report.left:
        console.print("Libère ces places, puis relance `classeur undo` : le journal est gardé.")


@app.command()
def demo(path: Path = typer.Option(DEFAULT_SANDBOX, "--path")) -> None:
    """Recrée le bac à sable, le lit et propose un rangement."""
    sandbox_create(path=path, force=True, vide=False)
    scan(root=path, fiches="heuristic", ner="none", force=False)
    plan(root=path, embedder="tfidf", seuil=None, seuil_parent=None, noms="heuristic")


# --------------------------------------------------------------------------
# Affichage
# --------------------------------------------------------------------------


def _print_fiches(records) -> None:
    table = Table(show_lines=False, header_style="bold")
    for column in ("Fichier", "Type", "Date", "Entités", "Lu par"):
        table.add_column(column, overflow="fold")
    for record in records:
        fiche = record.fiche or {}
        table.add_row(
            record.path,
            fiche.get("doc_type", "?"),
            fiche.get("date") or "",
            ", ".join(fiche.get("entities", [])),
            record.extraction.get("method", ""),
        )
    console.print(table)


def _print_tree(root: Path, records, placements) -> None:
    folders: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for record, placement in zip(records, placements, strict=True):
        folders[placement.folder].append((placement.name, record.path))
    tree = Tree(f"[bold]{root.name}/[/bold]")
    nodes: dict[str, Tree] = {"": tree}
    for folder in sorted(folders):
        node = tree
        parts = Path(folder).parts
        for depth in range(len(parts)):
            key = "/".join(parts[: depth + 1])
            if key not in nodes:
                nodes[key] = node.add(f"[bold blue]{parts[depth]}/[/bold blue]")
            node = nodes[key]
        for name, old in sorted(folders[folder]):
            suffix = "" if Path(old).name == name else f"  [dim]← {old}[/dim]"
            node.add(f"{name}{suffix}")
    console.print(tree)


if __name__ == "__main__":
    app()
