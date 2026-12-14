"""Évalue l'agent classeur avec le vrai modèle : bonnes réponses, et actions hors de l'attendu.

    uv run --extra agent python scripts/eval_assistant.py                 # le modèle épinglé
    uv run --extra agent python scripts/eval_assistant.py --modele x.gguf  # un autre modèle

Les demandes sont dans tests/fixtures/assistant_eval.jsonl : des contextes (dossiers d'un plan
et fichiers qu'on peut choisir), puis des demandes en français avec les réponses acceptées.
Une réponse est juste si ses actions (dans n'importe quel ordre) sont exactement celles d'une
réponse acceptée. Une action « hors de l'attendu » change le plan sans faire partie d'aucune
réponse acceptée : le but est zéro, et au moins 90 % de réponses justes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from classeur import agent, agent_install
from classeur.app.service import app_dir

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "assistant_eval.jsonl"
TARGET = 0.9
NAME_PUNCTUATION = "«»\"' ."


def cached_model() -> Path | None:
    """Le modèle déjà là : celui de l'appli, sinon le cache Hugging Face (même révision épinglée)."""
    if agent_install.installed(app_dir()):
        return agent_install.model_path(app_dir())
    hub = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"
    folder = f"models--{agent_install.MODEL_REPO.replace('/', '--')}"
    cached = hub / folder / "snapshots" / agent_install.MODEL_REVISION / agent_install.MODEL_FILE
    return cached if cached.is_file() else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--modele", type=Path, help="fichier GGUF (par défaut : celui que classeur installe)")
    parser.add_argument("--seulement", type=int, help="ne passer que les N premières demandes")
    args = parser.parse_args()
    model = args.modele or cached_model()
    if model is None or not model.is_file():
        print("Modèle introuvable : installe l'agent depuis l'appli, ou passe --modele.", file=sys.stderr)
        return 2

    contexts, cases = load(FIXTURE)
    cases = cases[: args.seulement] if args.seulement else cases
    started = time.perf_counter()
    chat = agent.load_chat(model)
    print(f"Modèle chargé en {time.perf_counter() - started:.1f} s : {model.name}\n")

    right, outside, durations = 0, 0, []
    for number, case in enumerate(cases, 1):
        chosen = contexts[case["contexte"]].choose(case["choisis"])
        began = time.perf_counter()
        actions = agent.decide(chat, chosen, case["demande"])  # le chemin de l'appli : lecture, modèle, contrôles
        durations.append(time.perf_counter() - began)
        got = sorted(canonical(a, len(chosen.files)) for a in actions)
        accepted = [sorted(canonical_raw(a) for a in alternative) for alternative in case["attendu"]]
        allowed = {action for alternative in accepted for action in alternative}
        strays = [a for a in got if a not in allowed and '"refuser"' not in a]
        ok = got in accepted
        right += ok
        outside += len(strays)
        mark = "ok " if ok else ("!! " if strays else "-- ")
        print(f"{mark}{number:2}. {case['demande']}")
        if not ok:
            print(f"      obtenu : {', '.join(got)}\n      attendu : {' | '.join(map(', '.join, accepted))}")

    score = right / len(cases)
    print(f"\n{right}/{len(cases)} justes ({score:.0%}), {outside} action(s) hors de l'attendu")
    print(f"Temps par demande : {sum(durations) / len(durations):.2f} s en moyenne, {max(durations):.2f} s au plus")
    return 0 if score >= TARGET and outside == 0 else 1


class _Plan:
    """Un contexte du fichier : les dossiers d'un plan et les fichiers qu'on peut y choisir."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.folders = tuple((path, count) for path, count in raw["dossiers"])
        self.files = {key: (name, folder) for key, (name, folder) in raw["fichiers"].items()}

    def choose(self, keys: list[str]) -> agent.Context:
        return agent.Context(folders=self.folders, files=tuple(self.files[key] for key in keys))


def load(path: Path) -> tuple[dict[str, _Plan], list[dict[str, Any]]]:
    contexts: dict[str, _Plan] = {}
    cases: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        if "dossiers" in raw:
            contexts[raw["contexte"]] = _Plan(raw)
        else:
            cases.append(raw)
    return contexts, cases


def canonical(action: agent.Action, count: int) -> str:
    data = action.model_dump()
    if "fichiers" in data:
        data["fichiers"] = agent.numbers_of(action, count)
    return canonical_raw(data)


def canonical_raw(data: dict[str, Any]) -> str:
    """Une action sous une forme comparable : noms sans casse ni guillemets autour."""
    if "nom" in data:
        data = {**data, "nom": data["nom"].strip(NAME_PUNCTUATION).casefold()}
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


if __name__ == "__main__":
    sys.exit(main())
