// Retoucher le plan : barre d'outils, « Déplacer vers… », renommer, nouveau dossier, ⌘Z.
// Chaque retouche part vers /api/plan/edit ; le serveur la vérifie et renvoie le plan à jour.
import { $, api, clearMessage, plural, showMessage } from "./api.js";
import { initTree, isUnder, selectedIds } from "./tree.js";

const MAX_OPTIONS = 200;
const RENAME_LOCKED = "Renommer demande une licence. Déplacer, regrouper et laisser à sa place restent gratuits.";

const ctx = { getStatus: null, render: null, openLicence: null };
const move = { mode: "files", subject: null, options: [], active: 0 };
const naming = { submit: null };

/** getStatus() : l'état affiché ; render(status) : le montrer ; openLicence(raison) : la fenêtre de licence. */
export function initEditing({ getStatus, render, openLicence }) {
  Object.assign(ctx, { getStatus, render, openLicence });
  initTree({ edit: sendEdit, newFolder, folderAction, moveSelection, renameFile, hint: showMessage });

  $("move-to").addEventListener("click", moveSelection);
  $("edit-undo").addEventListener("click", undoEdit);
  $("edit-reset").addEventListener("click", resetPlan);
  $("name-style").addEventListener("change", changeStyle);
  $("move-filter").addEventListener("input", () => renderOptions(0));
  $("move-filter").addEventListener("keydown", onMoveKey);
  $("move-options").addEventListener("mousedown", onOptionPick);
  $("move-form").addEventListener("submit", (event) => {
    event.preventDefault();
    choose(move.options[move.active]);
  });
  $("move-cancel").addEventListener("click", () => $("move-dialog").close());
  $("name-form").addEventListener("submit", submitName);
  $("name-cancel").addEventListener("click", () => $("name-dialog").close());
  document.addEventListener("classeur:selection", (event) => showSelection(event.detail));
  document.addEventListener("keydown", onUndoKey);
}

/** À chaque rendu : ce qu'on peut annuler, le style des noms, le cadenas sans licence. */
export function updateToolbar(status) {
  const result = status.job.result;
  if (!result) return;
  $("edit-undo").disabled = !result.can_undo_edit;
  $("edit-reset").disabled = !result.edited;
  $("name-style").value = result.style;
  $("name-style-label").textContent = status.licensed ? "Noms" : "Noms 🔒";
}

function showSelection(ids) {
  const button = $("move-to");
  button.disabled = ids.length === 0;
  button.textContent = ids.length > 1 ? `Déplacer ${ids.length} fichiers vers…` : "Déplacer vers…";
}

// ------------------------------------------------------------ envois

async function postEdit(edit) {
  ctx.render(await api("/api/plan/edit", { edit }));
  clearMessage();
}

async function sendEdit(edit) {
  try {
    await postEdit(edit);
  } catch (error) {
    showMessage(error.message, "error");
  }
}

async function undoEdit() {
  try {
    ctx.render(await api("/api/plan/undo", {}));
    clearMessage();
  } catch (error) {
    showMessage(error.message, "error");
  }
}

async function resetPlan() {
  try {
    ctx.render(await api("/api/plan/reset", {}));
    showMessage("Le plan proposé est revenu. « Annuler la modification » te ramène à tes retouches.");
  } catch (error) {
    showMessage(error.message, "error");
  }
}

function changeStyle(event) {
  const result = ctx.getStatus().job.result;
  if (lockedForRename()) {
    event.target.value = result.style;
    return;
  }
  sendEdit({ op: "style_noms", style: event.target.value });
}

function lockedForRename() {
  if (ctx.getStatus().licensed) return false;
  ctx.openLicence(RENAME_LOCKED);
  return true;
}

function onUndoKey(event) {
  if (event.key.toLowerCase() !== "z" || !(event.metaKey || event.ctrlKey) || event.shiftKey || event.altKey) return;
  if (event.target.closest?.("input, textarea, select, [contenteditable]")) return;
  if (document.querySelector("dialog[open]") || $("result").hidden || $("edit-undo").disabled) return;
  event.preventDefault();
  undoEdit();
}

// ------------------------------------------------- « Déplacer vers… »

function moveSelection() {
  const files = selectedIds();
  if (files.length) openMove("files", files);
}

function folderAction(action, path) {
  if (action === "rename") return renameFolder(path);
  openMove(action === "merge" ? "merge" : "folder", path);
}

const MOVE_TEXT = {
  files: { title: () => "Déplacer vers…", what: (ids) => `${plural(ids.length, "fichier")} choisi${ids.length > 1 ? "s" : ""}.` },
  folder: { title: (path) => `Ranger « ${lastPart(path)} » dans…`, what: () => "Le dossier garde son nom et tout son contenu." },
  merge: { title: (path) => `Fusionner « ${lastPart(path)} » avec…`, what: () => "Ses fichiers et sous-dossiers rejoignent le dossier choisi." },
};

function openMove(mode, subject) {
  Object.assign(move, { mode, subject });
  $("move-title").textContent = MOVE_TEXT[mode].title(subject);
  $("move-what").textContent = MOVE_TEXT[mode].what(subject);
  $("move-filter").value = "";
  $("move-error").hidden = true;
  renderOptions(0);
  $("move-dialog").showModal();
  $("move-filter").focus();
}

function renderOptions(active) {
  move.options = optionsFor($("move-filter").value);
  move.active = Math.max(0, Math.min(active, move.options.length - 1));
  $("move-options").replaceChildren(
    ...move.options.slice(0, MAX_OPTIONS).map((option, index) => {
      const li = document.createElement("li");
      Object.assign(li, { id: `move-option-${index}`, className: `option ${option.kind}`, textContent: option.label });
      li.dataset.index = String(index);
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(index === move.active));
      return li;
    }),
  );
  $("move-filter").setAttribute("aria-activedescendant", move.options.length ? `move-option-${move.active}` : "");
  $(`move-option-${move.active}`)?.scrollIntoView({ block: "nearest" });
}

function optionsFor(raw) {
  const typed = raw.trim();
  const query = fold(typed);
  const result = ctx.getStatus().job.result;
  const paths = folderPaths(result.tree).filter((path) => move.mode === "files" || !isUnder(path, move.subject));
  const options = [];
  if (!query && move.mode !== "merge") options.push({ kind: "root", path: "", label: `${result.root} (sans sous-dossier)` });
  if (!query && move.mode === "files") options.push({ kind: "keep", label: "Laisser à sa place" });
  options.push(
    ...paths.filter((path) => fold(path).includes(query)).map((path) => ({ kind: "folder", path, label: path.replaceAll("/", " › ") })),
  );
  const exists = paths.some((path) => fold(path) === query);
  if (query && !exists && move.mode !== "merge") options.push({ kind: "new", path: typed, label: `Nouveau dossier « ${typed} »` });
  return options;
}

function onMoveKey(event) {
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step) return;
  event.preventDefault();
  renderOptions(move.active + step);
}

function onOptionPick(event) {
  const li = event.target.closest("[data-index]");
  if (!li) return;
  event.preventDefault(); // garde le focus dans le champ
  choose(move.options[Number(li.dataset.index)]);
}

async function choose(option) {
  if (!option) return;
  try {
    await postEdit(editFor(option));
    $("move-dialog").close();
  } catch (error) {
    $("move-error").textContent = error.message;
    $("move-error").hidden = false;
  }
}

function editFor(option) {
  if (move.mode === "merge") return { op: "regrouper", source: move.subject, cible: option.path };
  if (move.mode === "folder") return { op: "deplacer_dossier", dossier: move.subject, dans: option.path };
  if (option.kind === "keep") return { op: "laisser", fichiers: move.subject };
  return { op: "deplacer", fichiers: move.subject, dossier: option.path };
}

// --------------------------------------------- renommer, nouveau dossier

function renameFile(id) {
  const file = findFile(ctx.getStatus().job.result.tree, id);
  if (!file) return showMessage("Un fichier laissé à sa place garde son nom.");
  if (lockedForRename()) return;
  const dot = file.name.lastIndexOf(".");
  const extension = dot > 0 ? file.name.slice(dot) : "";
  openName({
    title: "Renommer le fichier",
    note: "L'extension ne change pas : le fichier s'ouvrira toujours avec la même application.",
    value: extension ? file.name.slice(0, dot) : file.name,
    extension,
    button: "Renommer",
    submit: (name) => postEdit({ op: "renommer_fichier", fichier: id, nom: name }),
  });
}

function renameFolder(path) {
  if (lockedForRename()) return;
  openName({
    title: "Renommer le dossier",
    note: "Pour le mettre avec un autre dossier du même nom, utilise plutôt « Fusionner ».",
    value: lastPart(path),
    button: "Renommer",
    submit: (name) => postEdit({ op: "renommer_dossier", dossier: path, nom: name }),
  });
}

function newFolder(drag) {
  const what = drag.files ? plural(drag.files.length, "fichier") : `le dossier « ${lastPart(drag.folder)} »`;
  openName({
    title: "Nouveau dossier",
    note: `Pour y mettre ${what}. Un « / » crée un sous-dossier : « Maison/Électricité ».`,
    value: "",
    button: "Créer et déplacer",
    submit: (name) => postEdit(
      drag.files
        ? { op: "deplacer", fichiers: drag.files, dossier: name }
        : { op: "deplacer_dossier", dossier: drag.folder, dans: name },
    ),
  });
}

function openName({ title, note, value, extension = "", button, submit }) {
  naming.submit = submit;
  $("name-title").textContent = title;
  $("name-note").textContent = note;
  $("name-input").value = value;
  $("name-extension").textContent = extension;
  $("name-extension").hidden = !extension;
  $("name-submit").textContent = button;
  $("name-error").hidden = true;
  $("name-dialog").showModal();
  $("name-input").select();
}

async function submitName(event) {
  event.preventDefault();
  const name = $("name-input").value.trim();
  if (!name) {
    $("name-error").textContent = "Donne un nom.";
    $("name-error").hidden = false;
    return;
  }
  const button = $("name-submit");
  button.disabled = true;
  try {
    await naming.submit(name);
    $("name-dialog").close();
  } catch (error) {
    $("name-error").textContent = error.message;
    $("name-error").hidden = false;
  } finally {
    button.disabled = false;
  }
}

// -------------------------------------------------------------- outils

function folderPaths(node, out = []) {
  for (const child of node.folders) {
    out.push(child.path);
    folderPaths(child, out);
  }
  return out;
}

function findFile(node, id) {
  return node.files.find((file) => file.id === id) ?? node.folders.map((child) => findFile(child, id)).find(Boolean);
}

function lastPart(path) {
  return path.slice(path.lastIndexOf("/") + 1);
}

/** Pour chercher sans tenir compte des accents ni des majuscules : « impots » trouve « Impôts ». */
function fold(text) {
  return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
}
