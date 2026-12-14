// Le plan à l'écran, en liste ou en arbre : sélectionner des fichiers, les glisser d'un dossier à l'autre.
// Aucune retouche n'est faite ici : elles partent par les fonctions données à initTree.
// Les noms viennent du disque : toujours textContent, jamais innerHTML.
import { $, plural } from "./api.js";
import { countFiles, countPinned, fileNode, folderLabel, folderNode, span } from "./dom.js";
import { graphView } from "./graph.js";

const FLIP_MS = 260;
const MAX_ANIMATED = 300; // au-delà, on saute l'animation : l'arbre se met à jour d'un coup
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const DRAG_TYPE = "application/x-classeur";
const VIEW_KEY = "classeur-vue";
const VIEWS = ["list", "graph"];
const RESIZE_MS = 150;

const state = {
  result: null, // le plan affiché
  view: VIEWS.includes(localStorage.getItem(VIEW_KEY)) ? localStorage.getItem(VIEW_KEY) : "list",
  expanded: new Set(), // dans l'arbre : dossiers dont on montre les fichiers
  selected: new Set(), // identifiants des fichiers choisis
  anchor: null, // dernier fichier cliqué, pour Maj-clic
  closed: new Set(), // dossiers refermés par l'utilisateur ; les autres restent ouverts
  folded: false, // arrivants : les dossiers où rien n'arrive ont déjà été refermés
  focusKey: null, // la ligne qui a le focus clavier, retrouvée après chaque mise à jour
  drag: null, // { files: [id…] } ou { folder: "chemin" }
  over: null, // la cible survolée pendant un glisser
  hooks: null,
};

/**
 * hooks : edit(edit), newFolder(drag), folderAction(action, path), moveSelection(), renameFile(id), hint(text)
 */
export function initTree(hooks) {
  state.hooks = hooks;
  const card = $("result");
  card.addEventListener("click", onClick);
  card.addEventListener("dblclick", onDoubleClick);
  card.addEventListener("keydown", onKey);
  card.addEventListener("focusin", onFocus);
  card.addEventListener("dragstart", onDragStart);
  card.addEventListener("dragover", onDragOver);
  card.addEventListener("drop", onDrop);
  card.addEventListener("dragend", endDrag);
  // Un fichier glissé depuis le Finder ne doit jamais ouvrir une autre page dans la fenêtre
  document.addEventListener("dragover", (event) => {
    if (state.drag) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "none";
  });
  document.addEventListener("drop", (event) => {
    if (!state.drag) event.preventDefault();
  });
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.view === "graph" && state.result) renderTree(state.result, { animate: false });
    }, RESIZE_MS);
  });
}

// ------------------------------------------------------------------ rendu

export function renderTree(result, { animate = true } = {}) {
  state.result = result;
  const card = $("result");
  const container = $("tree");
  const before = animate && !REDUCED_MOTION ? positions(card) : null;
  const graph = state.view === "graph";
  if (result.arrivals && !state.folded) {
    state.closed = new Set([...state.closed, ...quiet(result.tree)]); // le classeur entier serait trop long
    state.folded = true;
  }
  container.classList.toggle("as-graph", graph);
  if (graph) {
    container.replaceChildren(graphView(result, { expanded: state.expanded, width: container.clientWidth || 800 }));
  } else {
    container.replaceChildren(rootRow(result.root), list(result.tree, true));
  }
  for (const button of card.querySelectorAll("[data-view]")) {
    button.setAttribute("aria-pressed", String(button.dataset.view === state.view));
  }
  renderKept(result.kept);
  const known = new Set(allIds(result));
  state.selected = new Set([...state.selected].filter((id) => known.has(id)));
  paintSelection();
  restoreFocus();
  if (before) animateFrom(before);
}

function setView(view) {
  if (!VIEWS.includes(view) || view === state.view) return;
  state.view = view;
  localStorage.setItem(VIEW_KEY, view);
  if (state.result) renderTree(state.result, { animate: false });
}

function toggleFiles(path) {
  state.expanded = toggled(state.expanded, path, !state.expanded.has(path));
  if (state.result) renderTree(state.result);
}

function allIds(result) {
  const walk = (node) => [...node.files.map((file) => file.id), ...node.folders.flatMap(walk)];
  return [...walk(result.tree), ...result.kept.map((file) => file.id)];
}

/** Une nouvelle analyse commence : les identifiants d'avant ne veulent plus rien dire. */
export function resetTree() {
  if (!$("tree").firstChild && state.selected.size === 0) return;
  $("tree").replaceChildren();
  $("kept").hidden = true;
  state.result = null;
  state.expanded = new Set();
  state.selected = new Set();
  state.anchor = null;
  state.closed = new Set();
  state.folded = false;
  state.focusKey = null;
  paintSelection();
}

/** Les dossiers où n'arrive aucun fichier. */
function quiet(node) {
  const below = node.folders.flatMap(quiet);
  return node.path && countFiles(node) === 0 ? [node.path, ...below] : below;
}

export function selectedIds() {
  return [...state.selected];
}

/** Les fichiers choisis, nom compris, dans l'ordre de la liste : dossiers, puis fichiers, puis ceux qui restent. */
export function selectedFiles() {
  if (!state.result) return [];
  const walk = (node) => [...node.folders.flatMap(walk), ...node.files];
  return [...walk(state.result.tree), ...state.result.kept]
    .filter((file) => state.selected.has(file.id))
    .map((file) => ({ id: file.id, name: file.name }));
}

function rootRow(name) {
  const row = document.createElement("div");
  row.className = "root-row";
  row.dataset.drop = "root";
  row.title = "Ranger directement dans ce dossier, sans sous-dossier";
  row.textContent = name;
  return row;
}

function list(node, isRoot = false) {
  const ul = document.createElement("ul");
  ul.setAttribute("role", isRoot ? "tree" : "group");
  if (isRoot) {
    ul.setAttribute("aria-label", "Rangement proposé");
    ul.setAttribute("aria-multiselectable", "true");
  }
  for (const child of node.folders) ul.append(item(folderItem(child)));
  for (const file of node.files) ul.append(item(fileRow(file)));
  return ul;
}

function folderItem(node) {
  const details = document.createElement("details");
  details.open = !state.closed.has(node.path);
  const summary = folderNode("summary", node.path);
  summary.setAttribute("aria-expanded", String(details.open));
  summary.append(...folderLabel(node.name, countFiles(node), countPinned(node)));
  details.append(summary, list(node));
  details.addEventListener("toggle", () => {
    state.closed = toggled(state.closed, node.path, !details.open);
    summary.setAttribute("aria-expanded", String(details.open));
  });
  return details;
}

function fileRow(file) {
  const row = fileNode(file);
  if (file.moved) row.append(span("was", file.was));
  return row;
}

function renderKept(kept) {
  const section = $("kept");
  section.hidden = kept.length === 0;
  $("kept-count").textContent = plural(kept.length, "fichier");
  section.querySelector("ul").replaceChildren(
    ...kept.map((file) => {
      const row = fileRow({ id: file.id, name: file.name, was: file.was, moved: file.was !== file.name });
      row.querySelector(".was")?.classList.replace("was", "stays");
      if (file.note) row.append(span("why", file.note));
      return item(row);
    }),
  );
}

function item(content) {
  const li = document.createElement("li");
  li.setAttribute("role", "none");
  li.append(content);
  return li;
}

function toggled(set, value, on) {
  const copy = new Set(set);
  if (on) copy.add(value);
  else copy.delete(value);
  return copy;
}

// --------------------------------------------- animation (technique FLIP)

function positions(root) {
  const rects = new Map();
  for (const row of root.querySelectorAll("[data-id]")) {
    const rect = row.getBoundingClientRect();
    if (rect.width) rects.set(row.dataset.id, rect);
  }
  return rects;
}

function animateFrom(before) {
  const moves = [];
  for (const row of rows()) {
    const from = before.get(row.dataset.id);
    const to = row.getBoundingClientRect();
    if (!from || !to.width) continue;
    const dx = from.left - to.left;
    const dy = from.top - to.top;
    if (dx || dy) moves.push([row, dx, dy]);
  }
  if (moves.length > MAX_ANIMATED) return;
  for (const [row, dx, dy] of moves) {
    row.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], {
      duration: FLIP_MS,
      easing: "cubic-bezier(.2, .8, .2, 1)",
    });
  }
}

// ------------------------------------------------------------- sélection

function rows() {
  return [...$("result").querySelectorAll("[data-id]")];
}

function select(id, { toggle = false, range = false } = {}) {
  const order = rows().map((row) => Number(row.dataset.id));
  const from = order.indexOf(state.anchor);
  if (range && from >= 0) {
    const to = order.indexOf(id);
    const span = order.slice(Math.min(from, to), Math.max(from, to) + 1);
    state.selected = new Set(toggle ? [...state.selected, ...span] : span);
  } else {
    state.selected = toggle ? toggled(state.selected, id, !state.selected.has(id)) : new Set([id]);
    state.anchor = id;
  }
  paintSelection();
}

export function clearSelection() {
  state.selected = new Set();
  state.anchor = null;
  paintSelection();
}

function paintSelection() {
  for (const row of rows()) {
    const on = state.selected.has(Number(row.dataset.id));
    row.classList.toggle("selected", on);
    row.setAttribute("aria-selected", String(on));
  }
  document.dispatchEvent(new CustomEvent("classeur:selection", { detail: selectedIds() }));
}

// ------------------------------------------------------- souris, clavier

function onClick(event) {
  const view = event.target.closest("[data-view]");
  if (view) return setView(view.dataset.view);
  const action = event.target.closest("[data-action]");
  if (action) {
    event.preventDefault(); // le bouton est dans le titre du dossier : ne pas le replier
    state.hooks.folderAction(action.dataset.action, action.closest("[data-folder]").dataset.folder);
    return;
  }
  const expand = event.target.closest("[data-expand]");
  if (expand) return toggleFiles(expand.dataset.expand);
  const zone = event.target.closest(".dropzone[data-drop]");
  if (zone) return dropSelection(zone.dataset.drop);
  const row = event.target.closest("[data-id]");
  if (!row) return;
  focusRow(row);
  select(Number(row.dataset.id), { toggle: event.metaKey || event.ctrlKey, range: event.shiftKey });
}

function onDoubleClick(event) {
  const row = event.target.closest("[data-id]");
  if (row) state.hooks.renameFile(Number(row.dataset.id));
}

function dropSelection(kind) {
  const files = selectedIds();
  if (!files.length) {
    state.hooks.hint("Choisis d'abord des fichiers : clic, ⌘-clic ou Ctrl-clic, Maj-clic. Ou glisse-les ici.");
    return;
  }
  dropOn(kind, "", { files });
}

function onKey(event) {
  const row = event.target.closest("[data-row]");
  if (!row || event.target.closest("[data-action]")) return;
  const id = row.dataset.id === undefined ? null : Number(row.dataset.id);
  const handled = keyAction(event, row, id);
  if (handled) event.preventDefault();
}

function keyAction(event, row, id) {
  switch (event.key) {
    case "ArrowDown":
    case "ArrowUp":
      return moveFocus(row, event.key === "ArrowDown" ? 1 : -1, event.shiftKey);
    case "ArrowRight":
    case "ArrowLeft":
      return openFolder(row, event.key === "ArrowRight");
    case " ":
      if (id === null) return false; // sur un dossier, Espace l'ouvre ou le referme
      select(id, { toggle: !event.shiftKey, range: event.shiftKey });
      return true;
    case "Enter":
      if (id === null) return false;
      if (!state.selected.has(id)) select(id);
      state.hooks.moveSelection();
      return true;
    case "F2":
      if (id === null) state.hooks.folderAction("rename", row.dataset.folder);
      else state.hooks.renameFile(id);
      return true;
    case "Escape":
      clearSelection();
      return true;
    default:
      return false;
  }
}

function moveFocus(row, step, extend) {
  const visible = [...$("result").querySelectorAll("[data-row]")].filter((el) => el.getClientRects().length);
  const next = visible[visible.indexOf(row) + step];
  if (!next) return true;
  focusRow(next);
  if (extend && next.dataset.id !== undefined) {
    if (state.anchor === null && row.dataset.id !== undefined) state.anchor = Number(row.dataset.id);
    select(Number(next.dataset.id), { range: true });
  }
  return true;
}

function openFolder(row, open) {
  const details = row.parentElement;
  if (row.tagName !== "SUMMARY" || details.open === open) return false;
  details.open = open;
  return true;
}

function focusRow(row) {
  for (const other of $("result").querySelectorAll("[data-row][tabindex='0']")) other.tabIndex = -1;
  row.tabIndex = 0;
  row.focus({ preventScroll: false });
}

function onFocus(event) {
  const row = event.target.closest?.("[data-row]");
  if (row) state.focusKey = selectorFor(row);
}

/** Un sélecteur qui retrouve la même ligne après une mise à jour de l'affichage. */
function selectorFor(row) {
  const { id, expand, folder } = row.dataset;
  if (id !== undefined) return `[data-id="${CSS.escape(id)}"]`;
  if (expand !== undefined) return `[data-expand="${CSS.escape(expand)}"]`;
  if (folder !== undefined) return `[data-row][data-folder="${CSS.escape(folder)}"]:not([data-expand])`;
  return "[data-row][data-drop='root']";
}

/** Après une mise à jour, la ligne qui avait le focus le garde (ou la première ligne le prend). */
function restoreFocus() {
  const card = $("result");
  const key = state.focusKey;
  const target = (key && card.querySelector(key)) || card.querySelector("[data-row]");
  if (!target) return;
  target.tabIndex = 0;
  const lost = document.activeElement === document.body || document.activeElement === null;
  if (key && lost && !document.querySelector("dialog[open]")) target.focus({ preventScroll: true });
}

// --------------------------------------------------------- glisser-déposer

function onDragStart(event) {
  const row = event.target.closest?.("[data-id], [data-folder][draggable='true']");
  if (!row) return;
  if (row.dataset.id !== undefined) {
    const id = Number(row.dataset.id);
    if (!state.selected.has(id)) select(id);
    state.drag = { files: selectedIds() };
  } else {
    state.drag = { folder: row.dataset.folder };
  }
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData(DRAG_TYPE, "1");
  dragBadge(event);
  document.body.classList.add("dragging");
}

function dragBadge(event) {
  const count = state.drag.files?.length ?? 0;
  if (count < 2) return;
  const badge = span("drag-badge", plural(count, "fichier"));
  document.body.append(badge);
  event.dataTransfer.setDragImage(badge, 14, 14);
  setTimeout(() => badge.remove(), 0);
}

function onDragOver(event) {
  if (!state.drag) return;
  const target = dropTarget(event.target);
  if (!target || !accepts(target, state.drag)) {
    highlight(null);
    return;
  }
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
  highlight(target);
}

function onDrop(event) {
  const drag = state.drag;
  const target = dropTarget(event.target);
  if (!drag || !target || !accepts(target, drag)) return;
  event.preventDefault();
  endDrag();
  dropOn(target.dataset.drop, target.dataset.folder ?? "", drag);
}

function endDrag() {
  state.drag = null;
  highlight(null);
  document.body.classList.remove("dragging");
}

/** La cible sous le pointeur ; au-dessus d'un fichier, c'est le dossier qui le contient. */
function dropTarget(node) {
  const element = node?.nodeType === Node.TEXT_NODE ? node.parentElement : node;
  if (!element?.closest) return null;
  const direct = element.closest("[data-drop]");
  if (direct) return direct;
  if (!element.closest("#tree ul")) return null; // dans l'arbre, seuls les nœuds sont des cibles
  const folder = element.closest("details");
  return folder ? folder.querySelector(":scope > summary") : $("tree").querySelector(".root-row");
}

function accepts(target, drag) {
  if (drag.files) return true;
  const kind = target.dataset.drop;
  if (kind === "keep") return false;
  if (kind === "root") return drag.folder.includes("/");
  if (kind === "folder") {
    const into = target.dataset.folder;
    return !isUnder(into, drag.folder) && parentOf(drag.folder).toLowerCase() !== into.toLowerCase();
  }
  return true;
}

function dropOn(kind, folder, drag) {
  if (kind === "new") return state.hooks.newFolder(drag);
  // Dans l'arbre, le dossier qui reçoit des fichiers les montre : on voit où ils sont arrivés
  if (drag.files && kind === "folder" && state.view === "graph") state.expanded = toggled(state.expanded, folder, true);
  if (drag.folder !== undefined) return state.hooks.edit({ op: "deplacer_dossier", dossier: drag.folder, dans: folder });
  if (kind === "keep") return state.hooks.edit({ op: "laisser", fichiers: drag.files });
  return state.hooks.edit({ op: "deplacer", fichiers: drag.files, dossier: folder });
}

function highlight(target) {
  if (state.over === target) return;
  state.over?.classList.remove("drop-over");
  target?.classList.add("drop-over");
  state.over = target;
}

/** *folder* est *prefix* ou l'un de ses sous-dossiers, sans tenir compte des majuscules (comme le serveur). */
export function isUnder(folder, prefix) {
  const [f, p] = [folder.toLowerCase(), prefix.toLowerCase()];
  return f === p || f.startsWith(`${p}/`);
}

function parentOf(path) {
  return path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "";
}
