// Vue « Arbre » : le plan en dendrogramme. Le dossier à ranger à gauche, les dossiers proposés
// au milieu, les fichiers alignés à droite avec leur nom final. Les nœuds portent les mêmes
// attributs que la liste (data-id, data-folder, data-drop, data-row) : la sélection, le
// glisser-déposer et le clavier de tree.js marchent tels quels.
import { plural } from "./api.js";
import { countFiles, countPinned, fileNode, folderLabel, folderNode, span } from "./dom.js";

const ROW_PX = 32;
const NODE_PX = { min: 84, max: 210 };
const CHAR_PX = 7.6; // largeur moyenne d'un caractère à 13,5 px, pour estimer un nom
const NODE_PAD_PX = 46; // marges du nœud et nombre de fichiers
const LEAF_MIN_PX = 340; // place gardée pour les noms de fichiers, à droite
const GAP_PX = 36; // l'espace où passent les liens entre deux colonnes
const SVG_NS = "http://www.w3.org/2000/svg";

/**
 * Le dendrogramme du plan. *expanded* : dossiers dont on montre les fichiers (sinon « 12 fichiers ▸ ») ;
 * *width* : la largeur disponible, en pixels ; *readOnly* : rien à glisser ni à retoucher (le dossier
 * suivi, tel qu'il est sur le disque).
 */
export function graphView(result, { expanded, width, readOnly = false, label = "Rangement proposé, en arbre" }) {
  const { placed, rows } = layout(shape(result, expanded));
  const geometry = columns(placed, width);
  const size = { width: Math.max(width, geometry.leafX + LEAF_MIN_PX), height: Math.max(1, rows) * ROW_PX };

  const box = document.createElement("div");
  box.className = readOnly ? "graph readonly" : "graph";
  box.style.width = `${size.width}px`;
  box.style.height = `${size.height}px`;
  box.setAttribute("role", "tree");
  box.setAttribute("aria-label", label);
  box.setAttribute("aria-multiselectable", String(!readOnly));
  box.append(links(placed, geometry, size), ...placed.map((item) => positioned(item, geometry, size, readOnly)));
  return box;
}

// ------------------------------------------------------------- forme

function shape(result, expanded) {
  return { kind: "root", label: result.root, children: contents(result.tree, expanded) };
}

function contents(node, expanded) {
  const children = node.folders.map((child) => ({
    kind: "folder",
    path: child.path,
    label: child.name,
    count: countFiles(child),
    already: countPinned(child),
    children: contents(child, expanded),
  }));
  if (node.files.length) {
    const open = expanded.has(node.path);
    children.push({ kind: "chip", path: node.path, count: node.files.length, open, children: [] });
    if (open) children.push(...node.files.map((file) => ({ kind: "file", file, children: [] })));
  }
  return children;
}

/** Ordre de lecture (pour le clavier), profondeur, hauteur : les feuilles à la suite, un parent au milieu des siens. */
function layout(root) {
  const placed = [];
  let rows = 0;
  const visit = (node, depth, parent) => {
    const index = placed.length;
    placed.push(null);
    const ys = node.children.map((child) => visit(child, depth + 1, index));
    const y = ys.length ? (ys[0] + ys[ys.length - 1]) / 2 : rows++ * ROW_PX;
    placed[index] = { node, depth, parent, y, leaf: ys.length === 0 };
    return y;
  };
  visit(root, 0, -1);
  return { placed, rows };
}

// ------------------------------------------------------------- dessin

/** Une colonne par profondeur, à la largeur de son plus long nom ; on rétrécit si la place manque. */
function columns(placed, available) {
  const inner = placed.filter((item) => !isLeaf(item));
  const depth = Math.max(0, ...inner.map((item) => item.depth));
  const wanted = Array.from({ length: depth + 1 }, (_, d) => {
    const longest = Math.max(0, ...inner.filter((item) => item.depth === d).map((item) => labelOf(item.node).length));
    return clamp(longest * CHAR_PX + NODE_PAD_PX, NODE_PX.min, NODE_PX.max);
  });
  const room = available - LEAF_MIN_PX - (depth + 1) * GAP_PX;
  const total = wanted.reduce((sum, w) => sum + w, 0);
  const widths = total > room ? wanted.map((w) => Math.max(NODE_PX.min, (w * room) / total)) : wanted;
  const starts = widths.map((_, d) => widths.slice(0, d).reduce((sum, w) => sum + w + GAP_PX, 0));
  return { widths, starts, leafX: starts[depth] + widths[depth] + GAP_PX };
}

function labelOf(node) {
  return node.kind === "folder" ? `${node.label} ${node.count}` : node.label ?? "";
}

/** Les fichiers et « 12 fichiers ▸ » s'alignent à droite ; le dossier rangé reste à gauche même vide. */
function isLeaf(item) {
  return item.leaf && item.depth > 0;
}

function x(item, geometry) {
  return isLeaf(item) ? geometry.leafX : geometry.starts[item.depth];
}

function positioned(item, geometry, size, readOnly) {
  const element = readOnly ? frozen(build(item.node)) : build(item.node);
  const left = x(item, geometry);
  element.classList.add("gnode");
  element.style.left = `${left}px`;
  element.style.top = `${item.y}px`;
  if (isLeaf(item)) element.style.maxWidth = `${size.width - left - 4}px`;
  else element.style.width = `${geometry.widths[item.depth]}px`;
  return element;
}

function build(node) {
  switch (node.kind) {
    case "root": {
      const root = document.createElement("div");
      Object.assign(root.dataset, { drop: "root", row: "" });
      root.className = "groot";
      root.tabIndex = -1;
      root.setAttribute("role", "treeitem");
      root.title = "Déposer ici : directement dans ce dossier, sans sous-dossier";
      root.append(span("name", node.label));
      return root;
    }
    case "folder": {
      const folder = folderNode("div", node.path);
      folder.classList.add("gfolder");
      folder.title = node.path;
      folder.append(...folderLabel(node.label, node.count, node.already, { compact: true }));
      return folder;
    }
    case "chip": {
      const chip = document.createElement("button");
      Object.assign(chip, { type: "button", className: "chip", tabIndex: -1 });
      Object.assign(chip.dataset, { expand: node.path, drop: "folder", folder: node.path, row: "" });
      chip.textContent = `${plural(node.count, "fichier")} ${node.open ? "▾" : "▸"}`;
      chip.setAttribute("aria-expanded", String(node.open));
      chip.title = node.open ? "Replier les fichiers" : "Montrer les fichiers";
      return chip;
    }
    default: {
      const file = fileNode(node.file);
      file.title = node.file.moved ? `${node.file.name}\nAvant : ${node.file.was}` : `${node.file.name}\nNe bouge pas`;
      if (node.file.change) file.dataset.change = node.file.change;
      return file;
    }
  }
}

/** Le même nœud, sans glisser-déposer ni boutons de retouche. */
function frozen(element) {
  element.draggable = false;
  delete element.dataset.drop;
  element.querySelector(".folder-actions")?.remove();
  if (element.classList.contains("file")) element.title = element.title.split("\n")[0];
  if (element.classList.contains("groot")) element.removeAttribute("title");
  return element;
}

function links(placed, geometry, size) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "links");
  svg.setAttribute("width", String(size.width));
  svg.setAttribute("height", String(size.height));
  svg.setAttribute("aria-hidden", "true");
  for (const item of placed) {
    if (item.parent < 0) continue;
    const parent = placed[item.parent];
    const [x1, y1] = [x(parent, geometry) + geometry.widths[parent.depth], parent.y + ROW_PX / 2];
    const [x2, y2] = [x(item, geometry), item.y + ROW_PX / 2];
    const bend = x1 + GAP_PX / 2;
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", `M${x1},${y1} C${bend},${y1} ${bend},${y2} ${x1 + GAP_PX},${y2} L${x2},${y2}`);
    if (item.leaf) path.setAttribute("class", "to-leaf");
    svg.append(path);
  }
  return svg;
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}
