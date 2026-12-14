// La fenêtre de classeur : choisir un dossier, suivre l'analyse, montrer le plan, ranger, licence.
import { $, TOKEN, api, clearMessage, plural, showMessage } from "./api.js";
import { initAgent, syncAgent } from "./agent.js";
import { initEditing, updateToolbar } from "./edit.js";
import { initPreview, syncPreview } from "./preview.js";
import { renderTree, resetTree } from "./tree.js";
import { initWorkspace, suggestFollow, syncWorkspace } from "./workspace.js";

const POLL_MS = 400;
const LICENCE_LEAD = "Voir et retoucher le plan est gratuit. Pour l'aperçu net, renommer et appliquer les rangements, colle la clé reçue par courriel après l'achat.";

const ui = {
  status: null,
  shownResult: null,
  pollTimer: null,
  notice: null,
};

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
  const applyLabel = job.result?.arrivals ? "Ranger les arrivants" : "Appliquer le rangement";
  $("apply").textContent = status.licensed ? applyLabel : `${applyLabel} 🔒`;

  $("progress").hidden = !running;
  if (running) {
    resetTree();
    ui.shownResult = null;
    $("phase").textContent = job.phase || "Analyse…";
    const read = job.read ? `${job.read} fichier${job.read > 1 ? "s" : ""} lu${job.read > 1 ? "s" : ""}` : "";
    $("current").textContent = [read, job.current].filter(Boolean).join(" · ");
  }

  // Visible avant le rendu : l'arbre se dessine à la largeur réelle de la carte
  $("result").hidden = job.state !== "done";
  if (job.state === "done" && job.result && job.result !== ui.shownResult) {
    ui.shownResult = job.result;
    renderResult(job.result);
  }
  if (job.state === "done" && job.result) {
    updateToolbar(status);
    syncPreview(status);
    syncAgent(status);
  }

  syncWorkspace(status);
  if (job.state === "error" && job.error) showMessage(job.error, "error");
  if (status.notice && status.notice !== ui.notice) {
    ui.notice = status.notice;
    showMessage(status.notice);
  }
}

function renderResult(result) {
  const folders = result.folders;
  const arrivals = result.arrivals;
  $("result-title").textContent = arrivals ? `Arrivants de « ${arrivals.source} »` : "Rangement proposé";
  const parts = arrivals
    ? [
        `${plural(result.moves, "fichier")} entre${result.moves > 1 ? "nt" : ""} dans « ${result.root} »`,
        `${plural(arrivals.present, "fichier")} déjà rangé${arrivals.present > 1 ? "s" : ""}, qui ne bouge${arrivals.present > 1 ? "nt" : ""} pas`,
      ]
    : [
        plural(result.files, "fichier"),
        plural(result.moves, "déplacement"),
        `${folders} dossier${folders > 1 ? "s" : ""} principa${folders > 1 ? "ux" : "l"}`,
      ];
  $("summary").textContent = parts.join(" · ");
  renderTree(result);

  const left = $("left");
  const ignored = result.left_in_place;
  left.hidden = ignored.length === 0;
  left.querySelector("summary").textContent =
    `${ignored.length} élément${ignored.length > 1 ? "s" : ""} que classeur ne touche pas (projets de code, pages web, identifiants)`;
  left.querySelector("ul").replaceChildren(
    ...ignored.map((path) => {
      const li = document.createElement("li");
      li.textContent = path;
      return li;
    }),
  );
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

/** « Ajouter un dossier… » : le plan des arrivants se prépare pour le classeur suivi, comme une analyse. */
function prepare(status) {
  $("folder").value = status.folder || "";
  render(status);
  startPolling();
  $("progress").scrollIntoView({ behavior: "smooth", block: "center" });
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
  const { moves, arrivals } = ui.status.job.result;
  const real = ui.status.real_folders ? " Ce sont tes vrais fichiers." : "";
  $("confirm-text").textContent = arrivals
    ? `classeur va faire entrer ${plural(moves, "fichier")} de « ${arrivals.source} » dans ${folder()}.${real}`
    : `classeur va déplacer et renommer ${plural(moves, "fichier")} dans ${folder()}.${real}`;
  $("confirm-dialog").showModal();
});

$("confirm-cancel").addEventListener("click", () => $("confirm-dialog").close());

$("confirm-form").addEventListener("submit", (event) => {
  event.preventDefault();
  $("confirm-dialog").close();
  act($("apply"), async () => {
    const arriving = Boolean(ui.status.job.result?.arrivals);
    const report = await api("/api/apply", { folder: folder() });
    const skipped = report.skipped.length ? ` ${report.skipped.length} ignoré(s) : ${report.skipped.join(" ; ")}` : "";
    const done = arriving ? `${report.moved} fichiers sont entrés dans ton classeur.` : `${report.moved} fichiers rangés.`;
    showMessage(`${done}${skipped} Tu peux tout remettre en place avec « Annuler le dernier rangement ».`);
    if (!arriving) suggestFollow(folder());
    await refresh();
  });
});

$("undo").addEventListener("click", () => {
  clearMessage();
  act($("undo"), async () => {
    const report = await api("/api/undo", { folder: folder() });
    const left = report.message ? ` ${report.message}` : "";
    showMessage(`${report.restored} fichiers remis à leur place.${left}`, report.left.length ? "error" : undefined);
    await refresh();
  });
});

// -------------------------------------------------------------- licence

/** *reason* remplace le texte d'accueil, par exemple quand on veut renommer sans licence. */
function openLicence(reason = LICENCE_LEAD) {
  $("licence-lead").textContent = reason;
  $("licence-error").hidden = true;
  $("licence-key").value = "";
  $("buy").hidden = !ui.status.can_buy;
  $("licence-note").textContent = ui.status.selling
    ? "La clé s'active une seule fois sur cet ordinateur (2 ordinateurs par clé). Ensuite, classeur marche hors ligne."
    : "Prototype : la vente n'est pas encore ouverte. La clé de démonstration est dans le README.";
  $("licence-dialog").showModal();
  $("licence-key").focus();
}

function openLicenceInfo() {
  const since = ui.status.licence_since ? new Date(`${ui.status.licence_since}T12:00:00`) : null;
  const when = since && !Number.isNaN(since.getTime())
    ? ` depuis le ${since.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" })}`
    : "";
  $("licence-since").textContent = `classeur est activé sur cet ordinateur${when}. Merci !`;
  $("release-error").hidden = true;
  $("licence-info").showModal();
}

$("licence-badge").addEventListener("click", () => {
  if (ui.status.licensed) openLicenceInfo();
  else openLicence();
});

$("release").addEventListener("click", async () => {
  const button = $("release");
  button.disabled = true;
  try {
    render(await api("/api/licence/release", {}));
    $("licence-info").close();
    showMessage("Cet ordinateur est libéré : ta clé peut maintenant s'activer sur un autre.");
  } catch (error) {
    $("release-error").textContent = error.message;
    $("release-error").hidden = false;
  } finally {
    button.disabled = false;
  }
});

// Liens vers le code et la documentation : le serveur ne connaît que quelques adresses
document.addEventListener("click", (event) => {
  const link = event.target.closest("[data-link]");
  if (!link) return;
  event.preventDefault();
  api("/api/link", { name: link.dataset.link }).catch((error) => showMessage(error.message, "error"));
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
    showMessage("Licence activée, merci ! Aperçu net, renommage et rangement sont ouverts.");
  } catch (error) {
    $("licence-error").textContent = error.message;
    $("licence-error").hidden = false;
  } finally {
    submit.disabled = false;
  }
});

// ---------------------------------------------------------------- départ

initEditing({ getStatus: () => ui.status, render, openLicence });
initPreview({ openLicence });
initAgent({ render, openLicence });
initWorkspace({ refresh, render, prepare });

if (!TOKEN) {
  showMessage("Ouvre classeur depuis l'application : cette adresse n'a pas de jeton.", "error");
} else {
  refresh();
}
