"use strict";

// Le jeton arrive dans le fragment de l'adresse (#t=…), jamais envoyé au serveur par le navigateur.
// Il est aussitôt retiré de l'adresse (historique, captures d'écran) et gardé pour cet onglet seulement.
const TOKEN_KEY = "classeur-token";
const TOKEN = new URLSearchParams(location.hash.slice(1)).get("t") || sessionStorage.getItem(TOKEN_KEY) || "";
if (TOKEN) sessionStorage.setItem(TOKEN_KEY, TOKEN);
if (location.hash) history.replaceState(null, "", location.pathname);
const POLL_MS = 400;
const $ = (id) => document.getElementById(id);

const ui = {
  status: null,
  shownResult: null,
  pollTimer: null,
};

// ------------------------------------------------------------------ API

async function api(path, body) {
  const headers = { "X-Classeur-Token": TOKEN };
  const options = body === undefined
    ? { headers }
    : { method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("classeur ne répond plus. Relance l'application.");
  }
  const payload = await response.json().catch(() => ({ ok: false, error: `Réponse illisible (${response.status}).` }));
  if (!payload.ok) throw new Error(payload.error || `Erreur ${response.status}.`);
  return payload.data;
}

async function act(button, action) {
  button.disabled = true;
  try {
    return await action();
  } catch (error) {
    showMessage(error.message, "error");
    return null;
  } finally {
    button.disabled = false;
    render(ui.status);
  }
}

// ------------------------------------------------------------ messages

function showMessage(text, kind = "info") {
  const box = $("message");
  box.textContent = text;
  box.className = kind === "error" ? "message error" : "message";
  box.hidden = false;
}

function clearMessage() {
  $("message").hidden = true;
}

// --------------------------------------------------------------- rendu

function render(status) {
  if (!status) return;
  ui.status = status;
  const job = status.job;
  const running = job.state === "running";

  const badge = $("licence-badge");
  badge.textContent = status.licensed ? "Licence activée" : "Version d'essai";
  badge.classList.toggle("licensed", status.licensed);

  $("browse").hidden = !status.can_browse;
  $("folder-note").textContent = status.real_folders
    ? "Rien ne bouge avant ta confirmation, et tout s'annule. Pour essayer sans risque :"
    : "Ici, classeur ne range que des bacs à sable, des dossiers de test faits de copies.";
  // Les modèles locaux ne s'installent que dans la version développeur : ailleurs, l'option n'apparaît pas
  $("models-label").hidden = !status.models;
  $("models").disabled = !status.models || running;

  $("analyse").disabled = running;
  $("demo").disabled = running;
  $("undo").disabled = running;
  $("apply").disabled = running || job.state !== "done";
  $("apply").textContent = status.licensed ? "Appliquer le rangement" : "Appliquer le rangement 🔒";

  $("progress").hidden = !running;
  if (running) {
    $("phase").textContent = job.phase || "Analyse…";
    const read = job.read ? `${job.read} fichier${job.read > 1 ? "s" : ""} lu${job.read > 1 ? "s" : ""}` : "";
    $("current").textContent = [read, job.current].filter(Boolean).join(" · ");
  }

  if (job.state === "done" && job.result && job.result !== ui.shownResult) {
    ui.shownResult = job.result;
    renderResult(job.result);
  }
  $("result").hidden = job.state !== "done";

  if (job.state === "error" && job.error) showMessage(job.error, "error");
}

function renderResult(result) {
  const folders = result.folders;
  const parts = [
    `${result.files} fichier${result.files > 1 ? "s" : ""}`,
    `${result.moves} déplacement${result.moves > 1 ? "s" : ""}`,
    `${folders} dossier${folders > 1 ? "s" : ""} principa${folders > 1 ? "ux" : "l"}`,
  ];
  $("summary").textContent = parts.join(" · ");

  $("tree").replaceChildren(folderList(result.tree, true));

  const left = $("left");
  const kept = result.left_in_place;
  left.hidden = kept.length === 0;
  left.querySelector("summary").textContent =
    `${kept.length} élément${kept.length > 1 ? "s" : ""} laissé${kept.length > 1 ? "s" : ""} en place (projets de code, pages web, identifiants)`;
  left.querySelector("ul").replaceChildren(...kept.map((path) => item(path)));
}

// Les noms de fichiers viennent du disque : toujours textContent, jamais innerHTML.
function folderList(node, isRoot = false) {
  const list = document.createElement("ul");
  for (const child of node.folders) list.append(folderItem(child));
  for (const file of node.files) list.append(fileItem(file));
  if (isRoot) list.setAttribute("role", "tree");
  return list;
}

function folderItem(node) {
  const details = document.createElement("details");
  details.open = true;
  const summary = document.createElement("summary");
  const name = document.createElement("span");
  name.textContent = node.name;
  const count = document.createElement("span");
  count.className = "count";
  count.textContent = `${countFiles(node)}`;
  summary.append(name, count);
  details.append(summary, folderList(node));
  return item(details);
}

function fileItem(file) {
  const row = document.createElement("div");
  row.className = "file";
  const name = document.createElement("span");
  name.textContent = file.name;
  row.append(name);
  if (file.moved) {
    const was = document.createElement("span");
    was.className = "was";
    was.textContent = file.was;
    row.append(was);
  }
  return item(row);
}

function item(content) {
  const li = document.createElement("li");
  li.append(content);
  return li;
}

function countFiles(node) {
  return node.files.length + node.folders.reduce((sum, child) => sum + countFiles(child), 0);
}

// ---------------------------------------------------------- suivi d'état

async function refresh() {
  try {
    render(await api("/api/status"));
  } catch (error) {
    showMessage(error.message, "error");
    stopPolling();
    return;
  }
  if (ui.status.job.state === "running") startPolling();
  else stopPolling();
}

function startPolling() {
  if (!ui.pollTimer) ui.pollTimer = setInterval(refresh, POLL_MS);
}

function stopPolling() {
  clearInterval(ui.pollTimer);
  ui.pollTimer = null;
}

// -------------------------------------------------------------- actions

function folder() {
  return $("folder").value.trim();
}

$("analyse-form").addEventListener("submit", (event) => {
  event.preventDefault();
  clearMessage();
  act($("analyse"), async () => {
    render(await api("/api/analyse", { folder: folder(), models: $("models").checked }));
    startPolling();
  });
});

$("browse").addEventListener("click", () => act($("browse"), async () => {
  const data = await api("/api/browse", {});
  if (data.folder) $("folder").value = data.folder;
}));

$("demo").addEventListener("click", () => act($("demo"), async () => {
  const data = await api("/api/demo", {});
  $("folder").value = data.folder;
  showMessage(`Bac de démonstration prêt : ${data.files} fichiers fictifs en désordre. Clique sur « Analyser ».`);
}));

$("apply").addEventListener("click", () => {
  clearMessage();
  if (!ui.status.licensed) return openLicence();
  const moves = ui.status.job.result.moves;
  const real = ui.status.real_folders ? " Ce sont tes vrais fichiers." : "";
  $("confirm-text").textContent =
    `classeur va déplacer et renommer ${moves} fichier${moves > 1 ? "s" : ""} dans ${folder()}.${real}`;
  $("confirm-dialog").showModal();
});

$("confirm-cancel").addEventListener("click", () => $("confirm-dialog").close());

$("confirm-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("confirm-dialog").close();
  act($("apply"), async () => {
    const report = await api("/api/apply", { folder: folder() });
    const skipped = report.skipped.length ? ` ${report.skipped.length} ignoré(s) : ${report.skipped.join(" ; ")}` : "";
    showMessage(`${report.moved} fichiers rangés.${skipped} Tu peux tout remettre en place avec « Annuler le dernier rangement ».`);
    await refresh();
  });
});

$("undo").addEventListener("click", () => {
  clearMessage();
  act($("undo"), async () => {
    const report = await api("/api/undo", { folder: folder() });
    showMessage(`${report.restored} fichiers remis à leur place.`);
    await refresh();
  });
});

// -------------------------------------------------------------- licence

function openLicence() {
  $("licence-error").hidden = true;
  $("licence-key").value = "";
  $("buy").hidden = !ui.status.can_buy;
  $("licence-note").textContent = ui.status.selling
    ? "La clé s'active une fois, en ligne. Ensuite, classeur marche hors ligne."
    : "Prototype : la vente n'est pas encore ouverte. La clé de démonstration est dans le README.";
  $("licence-dialog").showModal();
  $("licence-key").focus();
}

$("licence-badge").addEventListener("click", () => {
  if (!ui.status.licensed) openLicence();
});

$("licence-cancel").addEventListener("click", () => $("licence-dialog").close());

$("buy").addEventListener("click", () => act($("buy"), () => api("/api/buy", {})));

$("licence-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = $("licence-submit");
  submit.disabled = true;
  try {
    render(await api("/api/licence", { key: $("licence-key").value }));
    $("licence-dialog").close();
    showMessage("Licence activée, merci ! Tu peux appliquer le rangement.");
  } catch (error) {
    $("licence-error").textContent = error.message;
    $("licence-error").hidden = false;
  } finally {
    submit.disabled = false;
  }
});

// ---------------------------------------------------------------- départ

if (!TOKEN) {
  showMessage("Ouvre classeur depuis l'application : cette adresse n'a pas de jeton.", "error");
} else {
  refresh();
}
