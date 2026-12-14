"""L'agent classeur : de la demande à la proposition, et l'installation du modèle.

Aucun vrai modèle ni téléchargement ici : un faux modèle répond ce qu'on lui dit, un faux
serveur sert quelques octets. Le vrai modèle s'évalue avec scripts/eval_assistant.py.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from classeur import agent, agent_install
from classeur import agent_request as request_mod
from classeur import draft as draft_mod
from classeur.app import licence, server
from classeur.app.agent_desk import AgentDesk
from classeur.app.service import Service, ServiceError
from classeur.draft import Draft, Entry
from classeur.organize import NameParts

from .conftest import snapshot
from .test_app import _all_files, _request
from .test_editing import _planned

FIXTURE = Path(__file__).parent / "fixtures" / "assistant_eval.jsonl"

INVOICE = NameParts(
    date="2025-01", label="Facture Électra Énergie", kind_label="Facture", stem="facture", extension=".pdf", keep=False
)
TAX = NameParts(date="2024", label="Avis d'impôt", kind_label="Avis", stem="impots", extension=".pdf", keep=False)


def _entry(id_: int, src: str, folder: str, parts: NameParts = INVOICE) -> Entry:
    return Entry(id=id_, src=src, sha256=f"sha-{id_}", kind="pdf", doc_type="", folder=folder, name="", parts=parts)


def _draft() -> Draft:
    return draft_mod.settle(
        Draft(
            root="/bac",
            entries=(
                _entry(0, "facture.pdf", "Finances/Factures"),
                _entry(1, "vieux/facture.pdf", "Finances/Factures"),
                _entry(2, "impots.pdf", "Impôts", TAX),
                _entry(3, "impots-2023.pdf", "Recettes", TAX),
            ),
        )
    )


def _answering(*actions: dict[str, Any]) -> agent.AgentChat:
    """Un faux modèle qui répond toujours *actions*, et garde ce qu'on lui a demandé."""

    def chat(messages: list[dict[str, str]], schema: dict[str, Any], max_tokens: int) -> str:
        chat.asked.append((messages, schema))  # type: ignore[attr-defined]
        return json.dumps({"actions": list(actions)})

    chat.asked = []  # type: ignore[attr-defined]
    return chat


# --------------------------------------------------------------------------
# Ce que voit le modèle
# --------------------------------------------------------------------------


def _reading(context: agent.Context, text: str) -> request_mod.Reading:
    return request_mod.read(text, context.folder_paths, len(context.files))


def _ops(shape: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["properties"]["op"]["const"]: i["properties"] for i in shape["properties"]["actions"]["items"]["anyOf"]}


def test_the_schema_offers_only_the_folders_the_request_names_and_the_chosen_files() -> None:
    context = agent.context_for(_draft(), [2, 0])
    shape = agent.schema(context, _reading(context, "mets ces fichiers dans Recettes ou dans les impots"))

    ops = _ops(shape)
    assert ops["deplacer"]["dossier"]["enum"] == ["Recettes", "Impôts"]  # dans l'ordre de la phrase
    assert ops["deplacer"]["fichiers"]["anyOf"][1]["items"]["enum"] == [1, 2]
    assert all(next(iter(fields)) == "op" for fields in ops.values())  # l'opération d'abord, puis ses champs
    assert shape["properties"]["actions"]["maxItems"] == agent.MAX_ACTIONS


def test_folder_actions_need_folders_named_by_the_request() -> None:
    context = agent.context_for(_draft(), [0])

    assert {"deplacer", "regrouper", "ranger_dossier", "renommer_dossier"}.isdisjoint(
        _ops(agent.schema(context, _reading(context, "range ça ailleurs")))
    )
    one = _ops(agent.schema(context, _reading(context, "range ça dans Recettes")))
    assert "deplacer" in one and "regrouper" not in one and "ranger_dossier" not in one


def test_numbers_named_by_the_request_are_the_only_files_allowed() -> None:
    context = agent.context_for(_draft(), [0, 1, 2])

    fields = _ops(agent.schema(context, _reading(context, "mets le 1 et le 3 dans Recettes")))

    assert fields["deplacer"]["fichiers"] == {"type": "array", "items": {"enum": [1, 3]}, "minItems": 1, "maxItems": 2}
    assert fields["renommer_fichier"]["fichier"] == {"enum": [1, 3]}


def test_without_a_selection_there_is_no_file_action_to_choose() -> None:
    context = agent.context_for(_draft(), [])

    ops = _ops(agent.schema(context, _reading(context, "regroupe Recettes avec Impôts")))

    assert set(ops).isdisjoint(agent.FILE_OPS) and {"regrouper", "refuser", "style_noms"} <= set(ops)


def test_the_request_comes_last_with_the_numbered_files() -> None:
    chat = _answering({"op": "refuser", "raison": "pas_compris"})

    agent.propose(chat, _draft(), [2, 0], "  mets   ces fichiers dans Recettes ")

    messages = chat.asked[0][0]
    assert messages[0]["role"] == "system" and len(messages) == 2 + 2 * len(agent.EXAMPLES)
    last = messages[-1]["content"]
    assert last.endswith("Demande : mets ces fichiers dans Recettes")
    assert "1. 2024 Avis d'impôt.pdf (dans Impôts)" in last
    assert "Dossiers nommés dans la demande :\n- Recettes (1)\nDemande" in last and "- Finances" not in last


# --------------------------------------------------------------------------
# De la réponse à la proposition
# --------------------------------------------------------------------------


def test_moving_all_chosen_files_becomes_one_checked_edit() -> None:
    chat = _answering({"op": "deplacer", "fichiers": "tous", "dossier": "Recettes"})

    proposal = agent.propose(chat, _draft(), [0, 2], "range ça dans Recettes")

    assert proposal.edits == ({"op": "deplacer", "fichiers": [0, 2], "dossier": "Recettes"},)
    assert proposal.lines == ("Déplacer 2 fichiers vers « Recettes »",)
    assert proposal.refusal is None


def test_two_folders_can_only_follow_the_order_of_the_sentence() -> None:
    context = agent.context_for(_draft(), [])
    reading = _reading(context, "regroupe Recettes avec Impôts")

    pairs = [i for i in agent.schema(context, reading)["properties"]["actions"]["items"]["anyOf"]
             if i["properties"]["op"] == {"const": "regrouper"}]  # fmt: skip
    reversed_answer = json.dumps({"actions": [{"op": "regrouper", "dossier": "Impôts", "avec": "Recettes"}]})

    assert [(p["properties"]["dossier"]["const"], p["properties"]["avec"]["const"]) for p in pairs] == [
        ("Recettes", "Impôts")
    ]
    assert agent.read_answer(reversed_answer, context, reading)[0].op == "refuser"


def test_a_file_sent_to_two_places_is_not_understood() -> None:
    chat = _answering(
        {"op": "deplacer", "fichiers": "tous", "dossier": "Recettes"},
        {"op": "deplacer", "fichiers": "tous", "dossier": "Impôts"},
    )

    proposal = agent.propose(chat, _draft(), [0, 2], "mets la facture dans Recettes et l'avis dans Impôts")

    assert proposal.edits == () and proposal.refusal == "pas_compris"


def test_merging_keeps_the_order_of_the_sentence() -> None:
    chat = _answering({"op": "regrouper", "dossier": "Recettes", "avec": "Impôts"})

    proposal = agent.propose(chat, _draft(), [], "regroupe Recettes avec Impôts")

    assert proposal.edits == ({"op": "regrouper", "source": "Recettes", "cible": "Impôts"},)
    after = agent.apply_all(_draft(), proposal.edits)
    assert {e.folder for e in after.entries} == {"Finances/Factures", "Impôts"}


def test_a_folder_renamed_first_is_followed_by_the_next_action() -> None:
    chat = _answering(
        {"op": "renommer_dossier", "dossier": "Recettes", "nom": "Cuisine"},
        {"op": "ranger_dossier", "dossier": "Recettes", "dans": "Impôts"},
    )

    proposal = agent.propose(chat, _draft(), [], "renomme Recettes en Cuisine et mets-le dans Impôts")

    assert proposal.edits[1] == {"op": "deplacer_dossier", "dossier": "Cuisine", "dans": "Impôts"}
    assert agent.apply_all(_draft(), proposal.edits).entries[3].folder == "Impôts/Cuisine"
    assert proposal.lines[0] == "Renommer le dossier « Recettes » en « Cuisine »"


def test_renaming_a_file_keeps_its_extension() -> None:
    chat = _answering({"op": "renommer_fichier", "fichier": 2, "nom": "Facture de janvier"})

    proposal = agent.propose(chat, _draft(), [2, 0], "renomme le fichier 2 en Facture de janvier")

    assert proposal.edits == ({"op": "renommer_fichier", "fichier": 0, "nom": "Facture de janvier"},)
    assert proposal.lines == ("Renommer « 2025-01 Facture Électra Énergie.pdf » en « Facture de janvier.pdf »",)


@pytest.mark.parametrize("reason", sorted(agent.REFUSALS))
def test_a_refusal_comes_with_a_message_written_by_classeur(reason: str) -> None:
    proposal = agent.propose(_answering({"op": "refuser", "raison": reason}), _draft(), [0], "fais quelque chose")

    assert proposal.edits == () and proposal.refusal == reason
    assert proposal.as_dict()["message"] == agent.REFUSALS[reason]


@pytest.mark.parametrize(
    "answer",
    [
        "pas du JSON",
        json.dumps({"actions": []}),
        json.dumps({"actions": [{"op": "supprimer", "fichiers": "tous"}]}),
        json.dumps({"actions": [{"op": "deplacer", "fichiers": "tous", "dossier": "Dossier inventé"}]}),
        json.dumps({"actions": [{"op": "deplacer", "fichiers": [7], "dossier": "Impôts"}]}),
        json.dumps({"actions": [{"op": "regrouper", "dossier": "Impôts", "avec": "Impôts"}]}),
        json.dumps({"actions": [{"op": "renommer_dossier", "dossier": "Impôts", "nom": "  "}]}),
    ],
)
def test_anything_outside_the_list_is_not_understood_and_changes_nothing(answer: str) -> None:
    proposal = agent.propose(lambda messages, schema, tokens: answer, _draft(), [0], "fais quelque chose")

    assert proposal.edits == () and proposal.refusal == "pas_compris"


def test_a_valid_action_survives_next_to_a_refusal() -> None:
    chat = _answering(
        {"op": "style_noms", "style": "court"},
        {"op": "refuser", "raison": "pas_compris"},
    )

    proposal = agent.propose(chat, _draft(), [], "des noms courts et réserve un train")

    assert proposal.edits == ({"op": "style_noms", "style": "court"},)
    assert proposal.refusal == "pas_compris"


def test_date_first_is_the_full_style_of_the_plan() -> None:
    context = agent.context_for(_draft(), [])
    answer = json.dumps({"actions": [{"op": "style_noms", "style": "date_au_debut"}]})

    (action,) = agent.read_answer(answer, context, _reading(context, "remets la date au début"))

    assert action.style == "complet"


@pytest.mark.parametrize(
    ("request_text", "reason"),
    [("mets la date en gras", "mise_en_forme"), ("écris Impôts en rouge", "mise_en_forme"),
     ("supprime les doublons", "suppression"), ("jette ce fichier", "suppression")],
)  # fmt: skip
def test_formatting_and_deleting_are_refused_without_asking_the_model(request_text: str, reason: str) -> None:
    chat = _answering({"op": "style_noms", "style": "court"})

    proposal = agent.propose(chat, _draft(), [0], request_text)

    assert proposal.refusal == reason and proposal.edits == () and chat.asked == []


def test_a_name_the_request_never_typed_is_dropped() -> None:
    chat = _answering({"op": "renommer_dossier", "dossier": "Recettes", "nom": "Cuisine"})

    proposal = agent.propose(chat, _draft(), [], "renomme Recettes autrement")

    assert proposal.edits == () and proposal.refusal == "pas_compris"


def test_names_keep_the_capitals_and_accents_typed_by_the_user() -> None:
    chat = _answering({"op": "nouveau_dossier", "fichiers": "tous", "nom": "factures electricite"})

    proposal = agent.propose(chat, _draft(), [0], "mets ça dans un dossier Factures Électricité")

    assert proposal.edits[0]["dossier"] == "Factures Électricité"


def test_a_new_folder_that_already_exists_becomes_a_move_into_it() -> None:
    chat = _answering({"op": "nouveau_dossier", "fichiers": "tous", "nom": "factures"})

    proposal = agent.propose(chat, _draft(), [2], "range ça avec les factures")

    assert proposal.edits == ({"op": "deplacer", "fichiers": [2], "dossier": "Finances/Factures"},)


@pytest.mark.parametrize(
    ("selected", "demande", "message"),
    [
        ([0], "", "Écris"),
        ([0], "x" * (agent.MAX_REQUEST_CHARS + 1), "trop longue"),
        (list(range(agent.MAX_SELECTION + 1)), "range", "au plus"),
        ([9], "range", "introuvable"),
        ([True], "range", "illisible"),
        ("0", "range", "illisible"),
    ],
)
def test_bad_requests_are_refused_before_asking_the_model(selected: Any, demande: str, message: str) -> None:
    chat = _answering({"op": "refuser", "raison": "pas_compris"})
    big = replace(_draft(), entries=tuple(_entry(i, f"f{i}.pdf", "Impôts") for i in range(25)))

    with pytest.raises(agent.AgentError, match=message):
        agent.propose(chat, big if len(selected) > 9 else _draft(), selected, demande)
    assert chat.asked == []


def test_a_proposal_no_longer_applies_once_the_plan_changed() -> None:
    proposal = agent.propose(
        _answering({"op": "renommer_dossier", "dossier": "Recettes", "nom": "Cuisine"}),
        _draft(),
        [],
        "renomme Recettes en Cuisine",
    )
    assert proposal.edits
    merged = {"op": "regrouper", "source": "Recettes", "cible": "Impôts"}
    changed = draft_mod.apply_edit(_draft(), draft_mod.parse_edit(merged))

    with pytest.raises(draft_mod.DraftError):
        agent.apply_all(changed, proposal.edits)


def test_every_evaluation_request_keeps_a_reachable_right_answer() -> None:
    contexts, cases = {}, []
    for line in FIXTURE.read_text(encoding="utf-8").splitlines():
        raw = json.loads(line)
        if "dossiers" in raw:
            contexts[raw["contexte"]] = raw
        else:
            cases.append(raw)

    assert len(cases) >= 40
    for case in cases:
        raw = contexts[case["contexte"]]
        context = agent.Context(
            folders=tuple((p, c) for p, c in raw["dossiers"]),
            files=tuple(tuple(raw["fichiers"][key]) for key in case["choisis"]),
        )
        reading = _reading(context, case["demande"])
        reachable = [
            alternative
            for alternative in case["attendu"]
            if [_comparable(a.model_dump()) for a in agent.read_answer(json.dumps({"actions": alternative}), context, reading)]
            == [_comparable(a) for a in alternative]
        ]  # fmt: skip
        assert reachable, case["demande"]  # au moins une bonne réponse reste possible


def _comparable(action: dict[str, Any]) -> dict[str, Any]:
    return {**action, "nom": action["nom"].casefold()} if "nom" in action else action


# --------------------------------------------------------------------------
# Installer le modèle
# --------------------------------------------------------------------------

MODEL = b"GGUF" + bytes(range(256)) * 40


class _Response(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200, headers: dict[str, str] | None = None) -> None:
        super().__init__(data)
        self.status = status
        self.headers = headers or {}


def use_small_model(monkeypatch: pytest.MonkeyPatch) -> bytes:
    """Un « modèle » de quelques Ko à la place des 530 Mo, avec sa taille et son empreinte."""
    monkeypatch.setattr(agent_install, "MODEL_SIZE", len(MODEL))
    monkeypatch.setattr(agent_install, "MODEL_SHA256", hashlib.sha256(MODEL).hexdigest())
    monkeypatch.setattr(agent_install, "CHUNK_BYTES", 1000)
    return MODEL


@pytest.fixture
def small_model(monkeypatch: pytest.MonkeyPatch) -> bytes:
    return use_small_model(monkeypatch)


def _server(data: bytes, *, honour_range: bool = True, seen: list[dict[str, str]] | None = None) -> Any:
    """Un faux Hugging Face : sert *data*, en reprenant à l'octet demandé si *honour_range*."""

    def opener(request: Any, timeout: float) -> _Response:
        headers = dict(request.header_items())
        if seen is not None:
            seen.append(headers)
        start = int(headers.get("Range", "bytes=0-")[6:-1])
        if start and honour_range:
            return _Response(data[start:], status=206, headers={"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
        return _Response(data)

    return opener


def test_the_model_is_downloaded_checked_then_put_in_place(tmp_path: Path, small_model: bytes) -> None:
    seen: list[int] = []

    path = agent_install.install(tmp_path, progress=seen.append, opener=_server(small_model))

    assert path.read_bytes() == small_model and agent_install.installed(tmp_path)
    assert seen[-1] == len(small_model) and seen == sorted(seen)
    assert agent_install.downloaded(tmp_path) == 0  # plus de fichier partiel


def test_an_interrupted_download_resumes_where_it_stopped(tmp_path: Path, small_model: bytes) -> None:
    folder = tmp_path / agent_install.AGENT_DIR
    folder.mkdir()
    (folder / (agent_install.MODEL_FILE + ".part")).write_bytes(small_model[:3000])
    headers: list[dict[str, str]] = []

    agent_install.install(tmp_path, opener=_server(small_model, seen=headers))

    assert headers[0]["Range"] == "bytes=3000-"
    assert agent_install.model_path(tmp_path).read_bytes() == small_model


def test_a_server_that_ignores_resuming_starts_over(tmp_path: Path, small_model: bytes) -> None:
    folder = tmp_path / agent_install.AGENT_DIR
    folder.mkdir()
    (folder / (agent_install.MODEL_FILE + ".part")).write_bytes(b"x" * 3000)

    agent_install.install(tmp_path, opener=_server(small_model, honour_range=False))

    assert agent_install.model_path(tmp_path).read_bytes() == small_model


def test_a_damaged_download_is_erased_and_never_installed(tmp_path: Path, small_model: bytes) -> None:
    damaged = small_model[:-1] + b"!"

    with pytest.raises(agent_install.InstallError, match="abîmé"):
        agent_install.install(tmp_path, opener=_server(damaged))

    assert not agent_install.installed(tmp_path) and agent_install.downloaded(tmp_path) == 0


def test_a_file_bigger_than_expected_stops_the_download(tmp_path: Path, small_model: bytes) -> None:
    with pytest.raises(agent_install.InstallError, match="taille"):
        agent_install.install(tmp_path, opener=_server(small_model + b"extra" * 500))
    assert not agent_install.installed(tmp_path)


def test_cancelling_keeps_what_was_downloaded_for_later(tmp_path: Path, small_model: bytes) -> None:
    done: list[int] = []

    def enough() -> bool:
        return bool(done) and done[-1] >= 2000

    with pytest.raises(agent_install.InstallCancelled):
        agent_install.install(tmp_path, progress=done.append, cancelled=enough, opener=_server(small_model))

    assert agent_install.downloaded(tmp_path) == 2000 and not agent_install.installed(tmp_path)


def test_a_network_failure_says_the_install_will_resume(tmp_path: Path, small_model: bytes) -> None:
    def offline(request: Any, timeout: float) -> _Response:
        raise OSError("réseau injoignable")

    with pytest.raises(agent_install.InstallError, match="reprendra"):
        agent_install.install(tmp_path, opener=offline)


def test_uninstalling_frees_the_space(tmp_path: Path, small_model: bytes) -> None:
    agent_install.install(tmp_path, opener=_server(small_model))

    agent_install.uninstall(tmp_path)

    assert not agent_install.installed(tmp_path) and not (tmp_path / agent_install.AGENT_DIR).exists()


def test_a_model_replaced_after_installation_is_no_longer_trusted(tmp_path: Path, small_model: bytes) -> None:
    path = agent_install.install(tmp_path, opener=_server(small_model))

    path.write_bytes(b"autre chose")

    assert not agent_install.installed(tmp_path)


# --------------------------------------------------------------------------
# Dans l'appli : licence, installation, proposition, un clic pour l'appliquer
# --------------------------------------------------------------------------


def _service(
    tmp_path: Path, model: bytes, chat: agent.AgentChat, *, load_chat: Callable[[Path], agent.AgentChat] | None = None
) -> Service:
    desk = AgentDesk(tmp_path / "appli", background=False, load_chat=load_chat or (lambda path: chat), opener=_server(model))
    desk.engine = True  # le moteur llama.cpp n'est pas forcément installé pour les tests
    return Service(tmp_path / "appli", vendor=licence.Vendor(), checkout_url="", background=False, agent=desk)


def _ready(service: Service, sandbox: Path) -> dict[str, Any]:
    service.activate(licence.DEMO_KEY)
    service.install_agent()
    return service.start_analysis(str(sandbox))["job"]["result"]


def _id(result: dict[str, Any], was: str) -> int:
    return next(f["id"] for f in _all_files(result["tree"]) if f["was"] == was)


TO_ARCHIVES = {"op": "nouveau_dossier", "fichiers": "tous", "nom": "Archives de l'agent"}
ASK_ARCHIVES = "range ça dans un dossier Archives de l'agent"


def test_the_agent_comes_with_the_licence(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    service.start_analysis(str(sandbox))

    for action in (service.install_agent, lambda: service.ask_agent("range", [0]), service.confirm_agent):
        with pytest.raises(ServiceError, match="licence"):
            action()
    assert service.status()["agent"]["installed"] is False


def test_a_proposal_is_applied_in_one_click_and_undone_in_one_step(
    tmp_path: Path, small_model: bytes, sandbox: Path
) -> None:
    before = snapshot(sandbox)
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    invoice = _id(_ready(service, sandbox), "facture.pdf")

    asked = service.ask_agent("range ça dans un dossier Archives de l'agent", [invoice])["agent"]
    assert asked["installed"] and asked["proposal"]["lines"][0].startswith("Créer le dossier « Archives de l'agent »")
    assert _planned(sandbox, "facture.pdf") != "Archives de l'agent"  # rien avant le clic

    service.confirm_agent()
    assert _planned(sandbox, "facture.pdf").startswith("Archives de l'agent/")
    assert service.status()["agent"]["proposal"] is None

    service.undo_edit()
    assert not _planned(sandbox, "facture.pdf").startswith("Archives de l'agent/")
    assert snapshot(sandbox) == before  # le plan seulement : aucun fichier n'a bougé


def test_a_proposal_disappears_when_the_plan_changes(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    result = _ready(service, sandbox)
    invoice, other = _id(result, "facture.pdf"), _id(result, "notes.md")
    service.ask_agent(ASK_ARCHIVES, [invoice])

    service.edit_plan({"op": "laisser", "fichiers": [other]})

    state = service.status()["agent"]
    assert state["proposal"] is None and "changé" in state["error"]  # la carte dit pourquoi
    with pytest.raises(ServiceError, match="changé"):
        service.confirm_agent()


def test_saying_no_drops_the_proposal(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    invoice = _id(_ready(service, sandbox), "facture.pdf")
    service.ask_agent(ASK_ARCHIVES, [invoice])

    assert service.dismiss_agent()["agent"]["proposal"] is None
    with pytest.raises(ServiceError, match="Pas de proposition"):
        service.confirm_agent()


def test_a_refusal_is_shown_with_classeur_s_own_words(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering({"op": "refuser", "raison": "suppression"}))
    invoice = _id(_ready(service, sandbox), "facture.pdf")

    proposal = service.ask_agent("supprime ce fichier", [invoice])["agent"]["proposal"]

    assert proposal == {"lines": [], "refusal": "suppression", "message": agent.REFUSALS["suppression"]}
    with pytest.raises(ServiceError, match="Pas de proposition"):
        service.confirm_agent()


def test_the_agent_needs_to_be_installed_and_a_plan(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    service.activate(licence.DEMO_KEY)

    with pytest.raises(ServiceError, match="Analyse"):
        service.ask_agent("range", [0])
    service.start_analysis(str(sandbox))
    with pytest.raises(ServiceError, match="Installe"):
        service.ask_agent("range", [0])


def test_a_crash_of_the_model_is_reported_not_raised(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    def broken(messages: list[dict[str, str]], schema: dict[str, Any], max_tokens: int) -> str:
        raise RuntimeError("llama.cpp a planté")

    service = _service(tmp_path, small_model, broken)
    invoice = _id(_ready(service, sandbox), "facture.pdf")

    state = service.ask_agent(ASK_ARCHIVES, [invoice])["agent"]

    assert state["thinking"] is False and state["proposal"] is None and "arrêté" in state["error"]


def test_uninstalling_from_the_app_frees_the_space(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    _ready(service, sandbox)

    state = service.remove_agent()["agent"]

    assert state["installed"] is False and not (tmp_path / "appli" / agent_install.AGENT_DIR).exists()


def test_the_agent_goes_through_the_local_api(tmp_path: Path, small_model: bytes, sandbox: Path) -> None:
    service = _service(tmp_path, small_model, _answering(TO_ARCHIVES))
    invoice = _id(_ready(service, sandbox), "facture.pdf")
    local = server.start(service)
    try:
        body = json.dumps({"demande": ASK_ARCHIVES, "fichiers": [invoice]}).encode()
        status, _, raw = _request(local, "POST", "/api/agent/ask", body, token=local.token)
        assert status == 200 and json.loads(raw)["data"]["agent"]["proposal"]["lines"]
        status, _, raw = _request(local, "POST", "/api/agent/confirm", b"{}", token=local.token)
        assert status == 200 and json.loads(raw)["data"]["job"]["result"]["edited"] is True
    finally:
        local.stop()
