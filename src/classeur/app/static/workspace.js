// La carte « Mon classeur » : le dossier suivi en direct, son arbre et le journal de ses changements.
// L'état arrive avec /api/status (interrogé toutes les 1,5 s tant que la fenêtre est visible) ;
// l'arbre, plus lourd, n'est redemandé que quand sa version change.
// Les noms viennent du disque : toujours textContent, jamais innerHTML.
import { $, api, clearMessage, plural, showMessage } from "./api.js";
import { span } from "./dom.js";
import { graphView } from "./graph.js";

const POLL_MS = 1500;
const RESIZE_MS = 150;
const VIEW_KEY = "classeur-vue-espace";
const STATES = { checking: "Vérification…", ready: "À jour", missing: "Introuvable", error: "Erreur" };
const BADGES = { added: "nouveau", replaced: "remplacé", renamed: "renommé", moved: "déplacé" };
const MISSING =
  "Le dossier n'est plus là (disque débranché, dossier renommé ou déplacé ?). classeur le retrouve dès qu'il revient.";

const ws = {
  hooks: null,
  status: null,
  timer: null,
  folder: null,
  tree: null,
  stats: new Map(), // chemin d'un dossier → { files, changed }
  shownVersion: null,
  changesVersion: null,
  loading: false,
  changing: false,
  view: localStorage.getItem(VIEW_KEY) === "graph" ? "graph" : "list",
  open: new Set(), // dossiers ouverts dans la liste
  expanded: new Set(), // dossiers dont l'arbre montre les fichiers
};

export function initWorkspace(hooks) {
  ws.hooks = hooks; // { refresh, render, prepare }
  $("ws-form").addEventListener("submit", (event) => {
    event.preventDefault();
    follow();
  });
  $("ws-browse").addEventListener("click", () => browse("ws-folder"));
  $("ws-add").addEventListener("click", () => toggleAdd(true));
  $("ws-add-cancel").addEventListener("click", () => toggleAdd(false));
  $("ws-add-browse").addEventListener("click", () => browse("ws-add-folder"));
  $("ws-add-form").addEventListener("submit", (event) => {
    event.preventDefault();
    addFolder();
  });
  $("ws-change").addEventListener("click", () => setChanging(true));
  $("ws-cancel").addEventListener("click", () => setChanging(false));
  $("ws-forget").addEventListener("click", forget);
  for (const button of document.querySelectorAll("#workspace .view")) {
    button.addEventListener("click", () => setView(button.dataset.view));
  }
  $("ws-tree").addEventListener("click", onTreeClick);
  document.addEventListener("visibilitychange", schedule);
  let resizing = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizing);
    resizing = setTimeout(() => ws.view === "graph" && renderTree(), RESIZE_MS);
  });
  paintViews();
}

/** Appelé à chaque nouvel état : met la carte à jour, et l'arbre si le dossier a changé. */
export function syncWorkspace(status) {
  ws.status = status;
  const workspace = status.workspace;
  $("ws-browse").hidden = !status.can_browse;
  $("ws-add-browse").hidden = !status.can_browse;
  $("ws-add").disabled = ["running", "applying"].includes(status.job.state);
  $("ws-ask").hidden = Boolean(workspace) && !ws.changing;
  $("ws-cancel").hidden = !workspace;
  $("ws-body").hidden = !workspace;
  if (!workspace) {
    Object.assign(ws, { folder: null, tree: null, shownVersion: null, changesVersion: null, changing: false });
    schedule();
    return;
  }
  if (workspace.folder !== ws.folder) {
    Object.assign(ws, { folder: workspace.folder, shownVersion: null, changesVersion: null });
    ws.open.clear();
    ws.expanded.clear();
  }
  renderHead(workspace);
  if (workspace.version !== ws.changesVersion) {
    ws.changesVersion = workspace.version;
    renderChanges(workspace.changes);
  }
  if (workspace.version !== ws.shownVersion) loadTree();
  schedule();
}

/** Après un rangement : propose de suivre ce dossier, s'il n'y en a pas encore. */
export function suggestFollow(folder) {
  if (ws.status?.workspace || !folder) return;
  $("ws-folder").value = folder;
  $("workspace").classList.add("suggested");
}

// -------------------------------------------------------------- actions

async function follow() {
  const button = $("ws-follow");
  button.disabled = true;
  clearMessage();
  try {
    const status = await api("/api/workspace", { folder: $("ws-folder").value.trim() });
    ws.changing = false;
    $("workspace").classList.remove("suggested");
    ws.hooks.render(status);
    showMessage(`classeur suit « ${status.workspace.name} » : chaque changement s'affiche ici, en direct.`);
  } catch (error) {
    showMessage(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

async function browse(field) {
  try {
    const data = await api("/api/browse", {});
    if (data.folder) $(field).value = data.folder;
  } catch (error) {
    showMessage(error.message, "error");
  }
}

/** « Ajouter un dossier… » : le plan des arrivants s'affiche plus bas, comme après une analyse. */
async function addFolder() {
  const button = $("ws-add-go");
  button.disabled = true;
  clearMessage();
  try {
    const status = await api("/api/workspace/add", { folder: $("ws-add-folder").value.trim() });
    toggleAdd(false);
    ws.hooks.prepare(status);
  } catch (error) {
    showMessage(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function toggleAdd(on) {
  $("ws-add-box").hidden = !on;
  if (on) $("ws-add-folder").focus();
}

async function forget() {
  try {
    ws.hooks.render(await api("/api/workspace/forget", {}));
    showMessage("classeur ne suit plus ce dossier. Rien n'y a été touché.");
  } catch (error) {
    showMessage(error.message, "error");
  }
}

function setChanging(on) {
  ws.changing = on;
  if (on) $("ws-folder").value = ws.folder || "";
  syncWorkspace(ws.status);
  if (on) $("ws-folder").focus();
}

// -------------------------------------------------------------- suivi

function schedule() {
  const wanted = Boolean(ws.status?.workspace) && document.visibilityState === "visible";
  if (wanted && !ws.timer) ws.timer = setInterval(() => ws.hooks.refresh(), POLL_MS);
  if (!wanted && ws.timer) {
    clearInterval(ws.timer);
    ws.timer = null;
  }
}

async function loadTree() {
  if (ws.loading) return;
  ws.loading = true;
  try {
    const tree = await api("/api/workspace/tree", {});
    ws.tree = tree;
    ws.stats = folderStats(tree.tree);
    ws.shownVersion = tree.version;
    renderTree();
  } catch (error) {
    showMessage(error.message, "error");
  } finally {
    ws.loading = false;
  }
}

// --------------------------------------------------------------- rendu

function renderHead(workspace) {
  $("ws-name").textContent = workspace.name;
  $("ws-name").title = workspace.folder;
  const pill = $("ws-state");
  pill.textContent = STATES[workspace.state] || workspace.state;
  pill.dataset.state = workspace.state;
  const parts = [plural(workspace.files, "fichier"), plural(workspace.folders, "dossier")];
  if (workspace.ignored) parts.push(`${workspace.ignored} laissé${workspace.ignored > 1 ? "s" : ""} de côté`);
  if (workspace.checked_at) parts.push(`vérifié à ${clock(workspace.checked_at)}`);
  $("ws-summary").textContent = parts.join(" · ");
  const problem = workspace.state === "missing" ? MISSING : workspace.state === "error" ? workspace.error : "";
  $("ws-problem").textContent = problem || "";
  $("ws-problem").hidden = !problem;
}

function renderChanges(changes) {
  $("ws-changes-empty").hidden = changes.length > 0;
  $("ws-changes").replaceChildren(
    ...changes.map((change) => {
      const li = document.createElement("li");
      li.append(span("when", when(change.at)), span("what", describe(change)));
      if (change.offline) li.append(span("offline", "pendant que classeur était fermé"));
      return li;
    }),
  );
}

function renderTree() {
  const box = $("ws-tree");
  if (!ws.tree) return;
  if (ws.tree.files === 0) {
    box.replaceChildren(span("hint", "Rien à ranger dans ce dossier pour l'instant."));
    return;
  }
  box.classList.toggle("as-graph", ws.view === "graph");
  if (ws.view === "graph") {
    box.replaceChildren(
      graphView(ws.tree, {
        expanded: ws.expanded,
        width: box.clientWidth,
        readOnly: true,
        label: "Mon classeur, en arbre",
      }),
    );
  } else {
    box.replaceChildren(list(ws.tree.tree, true));
  }
}

function list(node, isRoot = false) {
  const ul = document.createElement("ul");
  ul.setAttribute("role", isRoot ? "tree" : "group");
  if (isRoot) ul.setAttribute("aria-label", "Mon classeur");
  for (const child of node.folders) ul.append(item(folderDetails(child)));
  for (const file of node.files) ul.append(item(fileRow(file)));
  return ul;
}

/** Un dossier repliable ; son contenu n'est construit qu'à l'ouverture (des milliers de fichiers). */
function folderDetails(node) {
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  const stats = ws.stats.get(node.path);
  summary.setAttribute("role", "treeitem");
  summary.append(span("name", node.name), span("count", String(stats.files)));
  if (stats.changed) summary.append(span("changed", "modifié"));
  details.append(summary);
  const fill = () => {
    if (details.dataset.filled) return;
    details.dataset.filled = "1";
    details.append(list(node));
  };
  if (ws.open.has(node.path)) {
    details.open = true;
    fill();
  }
  summary.setAttribute("aria-expanded", String(details.open));
  details.addEventListener("toggle", () => {
    summary.setAttribute("aria-expanded", String(details.open));
    if (details.open) {
      ws.open.add(node.path);
      fill();
    } else {
      ws.open.delete(node.path);
    }
  });
  return details;
}

function fileRow(file) {
  const row = document.createElement("div");
  row.className = "file";
  row.title = file.was;
  row.setAttribute("role", "treeitem");
  row.append(span("name", file.name));
  if (file.change) row.append(span(`badge-change ${file.change}`, BADGES[file.change] || file.change));
  return row;
}

function item(content) {
  const li = document.createElement("li");
  li.append(content);
  return li;
}

function onTreeClick(event) {
  const chip = event.target.closest("[data-expand]");
  if (!chip) return;
  const path = chip.dataset.expand;
  if (ws.expanded.has(path)) ws.expanded.delete(path);
  else ws.expanded.add(path);
  renderTree();
}

function setView(view) {
  ws.view = view === "graph" ? "graph" : "list";
  localStorage.setItem(VIEW_KEY, ws.view);
  paintViews();
  renderTree();
}

function paintViews() {
  for (const button of document.querySelectorAll("#workspace .view")) {
    button.setAttribute("aria-pressed", String(button.dataset.view === ws.view));
  }
}

// --------------------------------------------------------------- textes

/** Pour chaque dossier : nombre de fichiers (sous-dossiers compris) et changement récent dedans. */
function folderStats(root) {
  const stats = new Map();
  const visit = (node) => {
    let files = node.files.length;
    let changed = node.files.some((file) => file.change);
    for (const child of node.folders) {
      const below = visit(child);
      files += below.files;
      changed ||= below.changed;
    }
    const own = { files, changed };
    stats.set(node.path, own);
    return own;
  };
  visit(root);
  return stats;
}

function describe(change) {
  const files = plural(change.count, "fichier");
  switch (change.kind) {
    case "followed": return `classeur suit ce dossier : ${files}`;
    case "added": return `Arrivé : ${change.path}`;
    case "replaced": return `Remplacé : ${change.path}`;
    case "renamed": return `Renommé : ${change.was} → ${baseName(change.path)}`;
    case "moved": return `Déplacé : ${change.was} → ${change.path}`;
    case "removed": return `Retiré : ${change.path}`;
    case "folder_renamed": return `Dossier renommé : ${change.was} → ${baseName(change.path)} (${files})`;
    case "folder_moved": return `Dossier déplacé : ${change.was} → ${change.path} (${files})`;
    case "tidied": return `Rangement par classeur : ${files}`;
    default: return change.path;
  }
}

function baseName(path) {
  return path.split("/").pop();
}

function clock(seconds) {
  return new Date(seconds * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
}

function when(seconds) {
  const date = new Date(seconds * 1000);
  const today = new Date().toDateString() === date.toDateString();
  return today ? clock(seconds) : date.toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
}
