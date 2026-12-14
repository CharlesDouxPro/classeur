// Petits morceaux de page partagés par la liste et l'arbre du plan.
// Les noms viennent du disque : toujours textContent, jamais innerHTML.

const FOLDER_ACTIONS = [
  ["move", "⇢", "Déplacer ce dossier…"],
  ["merge", "⊕", "Fusionner avec un autre dossier…"],
  ["rename", "✎", "Renommer ce dossier"],
];

export function span(className, text) {
  const element = document.createElement("span");
  element.className = className;
  element.textContent = text;
  return element;
}

/** Les boutons d'un dossier (montrés au survol) ; tree.js les reconnaît à data-action. */
export function folderActions() {
  const box = span("folder-actions", "");
  for (const [action, icon, label] of FOLDER_ACTIONS) {
    const button = document.createElement("button");
    Object.assign(button, { type: "button", className: "icon", textContent: icon, title: label, tabIndex: -1 });
    button.dataset.action = action;
    button.setAttribute("aria-label", label);
    box.append(button);
  }
  return box;
}

/** Un fichier qu'on peut choisir et glisser : data-id le relie à la sélection et aux retouches. */
export function fileNode(file) {
  const row = document.createElement("div");
  row.className = "file";
  Object.assign(row.dataset, { id: String(file.id), row: "" });
  row.draggable = true;
  row.tabIndex = -1;
  row.setAttribute("role", "treeitem");
  row.append(span("name", file.name));
  return row;
}

/** Un dossier qu'on peut glisser, et sur lequel on peut déposer. */
export function folderNode(tag, path) {
  const node = document.createElement(tag);
  Object.assign(node.dataset, { folder: path, drop: "folder", row: "" });
  node.draggable = true;
  node.tabIndex = -1;
  node.setAttribute("role", "treeitem");
  return node;
}

export function countFiles(node) {
  return node.files.length + node.folders.reduce((sum, child) => sum + countFiles(child), 0);
}

/** « Ajouter un dossier… » : fichiers déjà rangés dans ce dossier (sous-dossiers compris), qui ne bougent pas. */
export function countPinned(node) {
  return (node.pinned || 0) + node.folders.reduce((sum, child) => sum + countPinned(child), 0);
}

/**
 * Le compte d'un dossier, puis ses boutons ; un dossier déjà dans le classeur dit combien il en contient
 * et n'a pas de boutons (on ne le renomme ni ne le déplace : on y dépose les arrivants).
 */
export function folderLabel(name, count, already, { compact = false } = {}) {
  const parts = [span("name", name)];
  if (count || !already) parts.push(span("count", String(count)));
  if (!already) return [...parts, folderActions()];
  const words = `${already} déjà rangé${already > 1 ? "s" : ""}`;
  const note = span("already", compact ? `+${already}` : words); // l'arbre est étroit : « +14 », le détail au survol
  note.title = words;
  return [...parts, note];
}
