// Le panneau d'aperçu, à droite du plan : le fichier choisi, net avec la licence, flouté sans.
// Le flou est fait par le serveur : la page ne reçoit jamais l'image nette sans licence.
import { $, api, plural, showMessage } from "./api.js";

const DEBOUNCE_MS = 120; // Maj-clic ou flèches : on n'affiche que le dernier fichier choisi
const UNLOCK_REASON = "L'aperçu net demande une licence. Voir et retoucher le plan restent gratuits.";
const EMPTY = "Choisis un fichier pour le voir ici.";

const panel = { id: null, timer: null, licensed: null, request: 0 };

export function initPreview({ openLicence }) {
  document.addEventListener("classeur:selection", (event) => choose(event.detail));
  $("preview-open").addEventListener("click", () => system("/api/open"));
  $("preview-reveal").addEventListener("click", () => system("/api/reveal"));
  $("preview-unlock").addEventListener("click", () => openLicence(UNLOCK_REASON));
  $("preview-close").addEventListener("click", () => $("preview").classList.remove("open"));
}

/** À chaque rendu : l'aperçu se recharge si la licence change, et suit le nom après une retouche. */
export function syncPreview(status) {
  if (panel.licensed !== null && status.licensed !== panel.licensed && panel.id !== null) load(panel.id);
  panel.licensed = status.licensed;
  const file = panel.id === null || !status.job.result ? null : fileInfo(status.job.result, panel.id);
  if (file) describe(file);
}

function choose(ids) {
  clearTimeout(panel.timer);
  if (ids.length === 1) {
    panel.timer = setTimeout(() => load(ids[0]), DEBOUNCE_MS);
    return;
  }
  panel.id = null;
  panel.request += 1; // une réponse en route pour un ancien choix sera ignorée
  showEmpty(ids.length ? `${plural(ids.length, "fichier")} choisis : glisse-les dans un dossier, ou « Déplacer vers… ».` : EMPTY);
}

async function load(id) {
  const request = ++panel.request;
  panel.id = id;
  $("preview").classList.add("loading");
  try {
    const shown = await api("/api/preview", { fichier: id });
    if (request === panel.request) show(shown);
  } catch (error) {
    if (request === panel.request) showEmpty(error.message);
  } finally {
    if (request === panel.request) $("preview").classList.remove("loading");
  }
}

// ---------------------------------------------------------------- rendu

function showEmpty(text) {
  $("preview-empty").textContent = text;
  $("preview-empty").hidden = false;
  $("preview-body").hidden = true;
}

function show(shown) {
  $("preview-empty").hidden = true;
  $("preview-body").hidden = false;
  describe(shown);
  $("preview-meta").textContent = [shown.doc_type, shown.date, size(shown.size)].filter(Boolean).join(" · ");
  $("preview-figure").replaceChildren(...figure(shown));
  $("preview-note").textContent = shown.note || "";
  $("preview-note").hidden = !shown.note;
  $("preview-lock").hidden = !shown.locked;
  $("preview-open").hidden = !shown.can_open;
  $("preview-reveal").textContent = shown.reveal_label;
  $("preview").classList.add("open"); // sur un écran étroit, le panneau sort du bord
}

function describe(file) {
  $("preview-name").textContent = file.name;
  $("preview-was").textContent = file.kept ? `Reste à sa place : ${file.was}` : `Avant : ${file.was}`;
}

function figure(shown) {
  if (shown.image) {
    const img = document.createElement("img");
    img.src = shown.image; // data:image/jpeg, fabriqué par le serveur
    img.alt = `Aperçu de ${shown.name}`;
    return [img];
  }
  if (!shown.lines.length) return [];
  if (!shown.locked) return [excerpt(shown.lines)];
  const rest = excerpt(shown.lines.slice(1));
  rest.classList.add("blurred");
  rest.setAttribute("aria-hidden", "true");
  return [excerpt(shown.lines.slice(0, 1)), rest];
}

function excerpt(lines) {
  const pre = document.createElement("pre");
  pre.className = "excerpt";
  pre.textContent = lines.join("\n");
  return pre;
}

function size(bytes) {
  if (!bytes) return "";
  if (bytes < 1_000_000) return `${Math.max(1, Math.round(bytes / 1000))} ko`;
  return `${(bytes / 1_000_000).toFixed(1).replace(".", ",")} Mo`;
}

/** Le nom et la place actuels d'un fichier, d'après le plan affiché. */
function fileInfo(result, id) {
  const kept = result.kept.find((file) => file.id === id);
  if (kept) return { ...kept, kept: true };
  const walk = (node) => node.files.find((file) => file.id === id) ?? node.folders.map(walk).find(Boolean);
  const file = walk(result.tree);
  return file ? { ...file, kept: false } : null;
}

// --------------------------------------------------------- ouvrir, montrer

async function system(path) {
  if (panel.id === null) return;
  try {
    await api(path, { fichier: panel.id });
  } catch (error) {
    showMessage(error.message, "error");
  }
}
