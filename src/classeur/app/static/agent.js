// La carte « Agent classeur » : l'installer, lui demander une retouche, accepter ou non sa proposition.
// Le modèle tourne sur l'ordinateur ; la page n'affiche que ce que le serveur a vérifié, et les
// textes (propositions, refus) sont écrits par classeur, jamais par le modèle.
import { $, api, plural } from "./api.js";
import { selectedFiles } from "./tree.js";

const POLL_MS = 500;
const MAX_FILES = 20; // comme agent.MAX_SELECTION côté serveur
const UNLOCK_REASON = "L'agent classeur vient avec la licence. Voir et retoucher le plan restent gratuits.";
const MB = 1_000_000;

const desk = { selected: [], timer: null, status: null, render: null, openLicence: null };

export function initAgent({ render, openLicence }) {
  desk.render = render;
  desk.openLicence = openLicence;
  document.addEventListener("classeur:selection", () => {
    desk.selected = selectedFiles(); // numérotés comme dans la liste : « le fichier 2 » est le 2e qu'on voit
    if (desk.status) showScope(desk.status.agent);
  });
  $("agent-install").addEventListener("click", install);
  $("agent-cancel").addEventListener("click", () => send("/api/agent/cancel"));
  $("agent-remove").addEventListener("click", () => send("/api/agent/remove"));
  $("agent-form").addEventListener("submit", ask);
  $("agent-apply").addEventListener("click", async () => {
    if (await send("/api/agent/confirm")) $("agent-input").value = "";
  });
  $("agent-no").addEventListener("click", () => send("/api/agent/dismiss"));
}

/** À chaque rendu : l'état de l'agent, et un suivi tant qu'il télécharge ou réfléchit. */
export function syncAgent(status) {
  desk.status = status;
  const agent = status.agent;
  const ready = agent.engine && agent.installed;

  $("agent-missing").hidden = agent.engine;
  $("agent-intro").hidden = ready;
  $("agent-install").hidden = !agent.engine || agent.installed || agent.installing;
  $("agent-install").textContent = installLabel(agent, status.licensed);
  $("agent-cancel").hidden = !agent.installing;
  showProgress(agent);

  $("agent-form").hidden = !ready;
  $("agent-input").disabled = agent.thinking;
  $("agent-ask").disabled = agent.thinking;
  $("agent-ask").textContent = agent.thinking ? "L'agent réfléchit…" : "Demander";
  $("agent-remove").hidden = !agent.installed || agent.installing || agent.thinking;
  showScope(agent);
  showAnswer(agent);
  showError(agent.error);

  if (agent.installing || agent.thinking) poll();
}

// ---------------------------------------------------------------- rendu

function megabytes(bytes) {
  return `${Math.round(bytes / MB)} Mo`;
}

function installLabel(agent, licensed) {
  const lock = licensed ? "" : " 🔒";
  return agent.done > 0
    ? `Reprendre l'installation (${megabytes(agent.total)})${lock}`
    : `Installer l'agent (${megabytes(agent.total)}, une fois)${lock}`;
}

function showProgress(agent) {
  $("agent-progress").hidden = !agent.installing;
  $("agent-progress-text").hidden = !agent.installing;
  if (!agent.installing) return;
  $("agent-progress").max = agent.total;
  $("agent-progress").value = agent.done;
  $("agent-progress-text").textContent = `${megabytes(agent.done)} sur ${megabytes(agent.total)}`;
}

function showScope(agent) {
  const count = desk.selected.length;
  $("agent-scope").hidden = !(agent.engine && agent.installed);
  if (count > MAX_FILES) {
    $("agent-scope").textContent = `Choisis au plus ${MAX_FILES} fichiers pour parler à l'agent.`;
  } else if (count === 1) {
    $("agent-scope").textContent = `La demande porte sur 1 fichier choisi : ${desk.selected[0].name}.`;
  } else if (count) {
    const numbered = desk.selected.map((file, index) => `${index + 1}. ${file.name}`).join(" · ");
    $("agent-scope").textContent = `La demande porte sur ${plural(count, "fichier")} choisis : ${numbered}.`;
  } else {
    $("agent-scope").textContent =
      "Aucun fichier choisi : l'agent peut regrouper, ranger ou renommer les dossiers, et changer le style des noms.";
  }
}

function showAnswer(agent) {
  const proposal = agent.proposal;
  $("agent-answer").hidden = !proposal;
  if (!proposal) return;
  $("agent-question").textContent = `« ${agent.question} »`;
  $("agent-lines").replaceChildren(...proposal.lines.map((line) => {
    const item = document.createElement("li");
    item.textContent = line;
    return item;
  }));
  $("agent-refusal").textContent = proposal.message || "";
  $("agent-refusal").hidden = !proposal.message;
  $("agent-apply").hidden = proposal.lines.length === 0;
  $("agent-no").textContent = proposal.lines.length ? "Non" : "Compris";
}

function showError(text) {
  $("agent-error").textContent = text || "";
  $("agent-error").hidden = !text;
}

// -------------------------------------------------------------- actions

function install() {
  if (!desk.status.licensed) return desk.openLicence(UNLOCK_REASON);
  return send("/api/agent/install");
}

function ask(event) {
  event.preventDefault();
  if (!desk.status.licensed) return desk.openLicence(UNLOCK_REASON);
  const text = $("agent-input").value.trim();
  if (!text) return $("agent-input").focus();
  return send("/api/agent/ask", { demande: text, fichiers: desk.selected.map((file) => file.id) });
}

/** Envoie une action et redessine ; vrai si elle a réussi. */
async function send(path, body = {}) {
  try {
    desk.render(await api(path, body));
    return true;
  } catch (error) {
    showError(error.message);
    return false;
  }
}

function poll() {
  if (desk.timer) return;
  desk.timer = setTimeout(async () => {
    desk.timer = null;
    try {
      desk.render(await api("/api/status"));
    } catch (error) {
      showError(error.message);
      const agent = desk.status?.agent;
      if (agent?.installing || agent?.thinking) poll(); // un raté passager ne fige pas la carte
    }
  }, POLL_MS);
}
