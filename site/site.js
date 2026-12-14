"use strict";

// Réglages du site. checkoutUrl : le lien de paiement Polar (voir docs/vendre-avec-polar.md).
// Tant qu'il est vide, les boutons d'achat affichent « Achat bientôt disponible ».
const SITE = Object.freeze({
  repo: "CharlesDouxPro/classeur",
  checkoutUrl: "",
});

// Noms des fichiers produits par packaging/build.py : classeur-<version>-<cible>.<extension>
const ASSET_PATTERNS = Object.freeze({
  "macos-arm64": /-macos-arm64\.dmg$/,
  "macos-x64": /-macos-x64\.dmg$/,
  "windows-x64": /-windows-x64-setup\.exe$/,
  "linux-x64": /-linux-x64\.tar\.gz$/,
});
const PRIMARY_ASSET = Object.freeze({ mac: "macos-arm64", windows: "windows-x64", linux: "linux-x64" });
const HERO_LABELS = Object.freeze({
  mac: "Télécharger pour Mac",
  windows: "Télécharger pour Windows",
  linux: "Télécharger pour Linux",
  mobile: "Envoyer le lien vers mon ordinateur",
});
const DOWNLOAD_HOST = "https://github.com/";
const BYTES_PER_MB = 1_000_000;
const STAGGER_MS = 40;
const FLIP_MS = 700;
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

/** mac, windows, linux, mobile (téléphone ou tablette) ou null si on ne sait pas. */
function detectOS() {
  const ua = navigator.userAgent;
  const iPadAsMac = /Macintosh/.test(ua) && navigator.maxTouchPoints > 1;
  if (/iPhone|iPad|iPod|Android/i.test(ua) || iPadAsMac) return "mobile";
  const platform = navigator.userAgentData?.platform || navigator.platform || ua;
  if (/mac/i.test(platform)) return "mac";
  if (/win/i.test(platform)) return "windows";
  if (/linux|x11|cros/i.test(platform)) return "linux";
  return null;
}

// ---------- En-tête ----------

function setupHeader() {
  const header = $("#top");
  const update = () => header.classList.toggle("scrolled", window.scrollY > 8);
  window.addEventListener("scroll", update, { passive: true });
  update();
}

// Les liens désactivés (achat pas encore ouvert, version pas encore sortie) ne mènent nulle part
function blockDisabledLinks() {
  document.addEventListener("click", (event) => {
    const link = event.target.closest('a[aria-disabled="true"]');
    if (link) event.preventDefault();
  });
}

// ---------- Bouton principal ----------

function setupHero(os) {
  const button = $("#hero-download");
  const label = $("span", button);
  if (!os) return;
  label.textContent = HERO_LABELS[os];
  $(`.os[data-os="${os}"]`)?.classList.add("current");
  if (os === "mobile") button.addEventListener("click", sendLinkToComputer);
}

// Sur téléphone : on ne peut pas installer, alors on propose de s'envoyer le lien
async function sendLinkToComputer(event) {
  event.preventDefault();
  const label = $("#hero-download span");
  const url = window.location.href.split("#")[0];
  try {
    if (navigator.share) {
      await navigator.share({ title: "classeur", text: "À installer sur mon ordinateur", url });
      return;
    }
    await navigator.clipboard.writeText(url);
    label.textContent = "Lien copié : ouvre-le sur ton ordinateur";
  } catch (error) {
    if (error.name === "AbortError") return; // partage fermé par l'utilisateur
    label.textContent = "Ouvre ce site sur ton ordinateur";
    console.warn("Partage du lien impossible :", error);
  }
}

// ---------- Téléchargements : la dernière version publiée sur GitHub ----------

function findAssets(release) {
  const assets = Array.isArray(release?.assets) ? release.assets : [];
  const found = {};
  for (const [key, pattern] of Object.entries(ASSET_PATTERNS)) {
    const asset = assets.find((a) => typeof a?.name === "string" && pattern.test(a.name));
    const url = asset?.browser_download_url;
    if (typeof url === "string" && url.startsWith(DOWNLOAD_HOST) && Number.isFinite(asset.size)) {
      found[key] = { url, megabytes: Math.round(asset.size / BYTES_PER_MB) };
    }
  }
  return found;
}

function showRelease(release, assets, os) {
  for (const [key, asset] of Object.entries(assets)) {
    $$(`[data-asset="${key}"]`).forEach((link) => { link.href = asset.url; });
    $$(`[data-size="${key}"]`).forEach((span) => { span.textContent = `${asset.megabytes} Mo`; });
  }
  const version = String(release.tag_name || "").replace(/^v/, "");
  const date = new Date(release.published_at);
  const when = Number.isNaN(date.getTime()) ? "" : ` · publiée le ${date.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" })}`;
  $("#release-note").textContent = `Version ${version}${when}. Les fichiers sont hébergés sur GitHub, à côté du code source.`;

  const direct = assets[PRIMARY_ASSET[os]];
  if (direct) {
    const hero = $("#hero-download");
    hero.href = direct.url;
    hero.addEventListener("click", showFirstRunHelp);
  }
}

function showNoReleaseYet() {
  $$("[data-asset]").forEach((link) => {
    link.setAttribute("aria-disabled", "true");
    if (link.classList.contains("btn")) link.textContent = "Bientôt disponible";
  });
  $("#release-note").textContent = "La première version arrive très bientôt. En attendant, la vidéo montre l'appli en vrai.";
}

// Après un téléchargement direct, on montre l'aide pour le premier lancement
function showFirstRunHelp() {
  const help = $(".first-run");
  window.setTimeout(() => {
    help.open = true;
    help.scrollIntoView({ behavior: REDUCED_MOTION ? "auto" : "smooth", block: "center" });
  }, 400);
}

async function setupDownloads(os) {
  try {
    // La liste plutôt que /releases/latest : sans version publiée, elle renvoie [] au lieu d'une erreur 404
    const response = await fetch(`https://api.github.com/repos/${SITE.repo}/releases?per_page=10`, {
      headers: { Accept: "application/vnd.github+json" },
    });
    if (!response.ok) throw new Error(`GitHub a répondu ${response.status}`);
    const releases = await response.json();
    const release = Array.isArray(releases) ? releases.find((r) => r && !r.draft && !r.prerelease) : undefined;
    if (!release) { showNoReleaseYet(); return; }
    showRelease(release, findAssets(release), os);
  } catch (error) {
    // Les liens gardent leur adresse de secours : la page des versions sur GitHub
    console.warn("Dernière version introuvable, liens de secours conservés :", error);
  }
}

// ---------- Achat ----------

function setupBuy() {
  if (!SITE.checkoutUrl.startsWith("https://")) return;
  $$("[data-buy]").forEach((link) => {
    link.href = SITE.checkoutUrl;
    link.removeAttribute("aria-disabled");
    link.textContent = "Acheter la licence";
  });
}

// ---------- Bac à sable « Ranger / Annuler » ----------

/** Anime les éléments de leur ancienne place vers la nouvelle (technique FLIP). */
function flip(elements, mutate) {
  const before = new Map(elements.map((el) => [el, el.getBoundingClientRect()]));
  mutate();
  if (REDUCED_MOTION) return;
  elements.forEach((el, index) => {
    const from = before.get(el);
    const to = el.getBoundingClientRect();
    const dx = from.left - to.left;
    const dy = from.top - to.top;
    if (!dx && !dy) return;
    el.animate(
      [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "translate(0, 0)" }],
      { duration: FLIP_MS, delay: index * STAGGER_MS, easing: "cubic-bezier(.2, .8, .2, 1)", fill: "backwards" },
    );
  });
}

function setupSandbox() {
  const toggle = $("#sandbox-toggle");
  const pile = $("#pile");
  const folders = $("#folders");
  const chips = [...pile.children];
  const moved = chips.filter((chip) => chip.dataset.folder !== "kept").length;
  const folderCount = $$(".folder:not(.kept)", folders).length;
  let tidy = false;

  toggle.addEventListener("click", () => {
    tidy = !tidy;
    toggle.classList.remove("pulse");
    flip(chips, () => {
      if (tidy) {
        chips.forEach((chip) => $(`.folder[data-folder="${chip.dataset.folder}"] ul`, folders).append(chip));
      } else {
        pile.append(...chips);
      }
      folders.hidden = !tidy;
      pile.hidden = tidy;
    });
    $$(".folder", folders).forEach((folder) => {
      $(".count", folder).textContent = String($$(".chip", folder).length);
    });
    toggle.textContent = tidy ? "Annuler" : "Ranger";
    toggle.setAttribute("aria-pressed", String(tidy));
    $("#sandbox-title").textContent = tidy
      ? `Téléchargements · rangé en ${folderCount} dossiers`
      : `Téléchargements · ${chips.length} éléments en vrac`;
    $("#sandbox-status").textContent = tidy
      ? `${moved} fichiers renommés et rangés. Le projet de code n'a pas bougé.`
      : "Tout est revenu à sa place, avec les anciens noms.";
  });
}

// ---------- Vidéo : elle démarre seule la première fois qu'on la voit ----------

function setupVideo() {
  const video = $("#demo-video");
  if (REDUCED_MOTION || !("IntersectionObserver" in window)) return;
  const observer = new IntersectionObserver((entries) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    observer.disconnect();
    video.play().catch((error) => console.warn("Lecture automatique refusée par le navigateur :", error));
  }, { threshold: 0.5 });
  observer.observe(video);
}

function main() {
  const os = detectOS();
  setupHeader();
  blockDisabledLinks();
  setupHero(os);
  setupBuy();
  setupSandbox();
  setupVideo();
  setupDownloads(os);
}

main();
