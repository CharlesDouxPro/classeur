// Le lien avec le serveur local de classeur : jeton, appels à l'API, messages à l'écran.

// Le jeton arrive dans le fragment de l'adresse (#t=…), jamais envoyé au serveur par le navigateur.
// Il est aussitôt retiré de l'adresse (historique, captures d'écran) et gardé pour cet onglet seulement.
const TOKEN_KEY = "classeur-token";
export const TOKEN = new URLSearchParams(location.hash.slice(1)).get("t") || sessionStorage.getItem(TOKEN_KEY) || "";
if (TOKEN) sessionStorage.setItem(TOKEN_KEY, TOKEN);
if (location.hash) history.replaceState(null, "", location.pathname);

export const $ = (id) => document.getElementById(id);

/** GET sans corps, POST avec : rend `data`, ou lève une Error avec le message à montrer. */
export async function api(path, body) {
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

export function showMessage(text, kind = "info") {
  const box = $("message");
  box.textContent = text;
  box.className = kind === "error" ? "message error" : "message";
  box.hidden = false;
}

export function clearMessage() {
  $("message").hidden = true;
}

/** « 1 fichier », « 3 fichiers » */
export function plural(count, word) {
  return `${count} ${word}${count > 1 ? "s" : ""}`;
}
