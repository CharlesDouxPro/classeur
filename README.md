# classeur

Range les fichiers d'un dossier par sens, entièrement en local : il lit chaque
fichier (texte natif, OCR si besoin), en tire une fiche (type, date, entités),
regroupe les documents proches et propose une arborescence avec des noms clairs.

> **Deux façons de l'utiliser.** L'**appli de bureau** range un vrai dossier que tu
> choisis : elle montre le plan d'abord, ne déplace rien sans confirmation et annule
> d'un clic. Elle refuse la racine du disque, ton dossier personnel lui-même, les
> dossiers système, d'applications ou cachés, et les projets de code. La **ligne de
> commande** reste limitée aux bacs à sable (dossiers de test qui contiennent un fichier
> `.classeur-sandbox`) ; pour essayer sur de vrais fichiers, `sandbox import` en
> **copie** un échantillon, sans jamais modifier la source.

## Essai rapide

```bash
uv sync
uv run classeur demo          # recrée ./sandbox, le lit, propose un rangement
uv run classeur apply         # range (avec confirmation), journal à l'appui
uv run classeur undo          # remet tout comme avant
```

Étape par étape :

```bash
uv run classeur sandbox create --force       # faux dossier Téléchargements, ~30 fichiers fictifs
uv run classeur sandbox import ~/Downloads --limit 50   # optionnel : copie de vrais fichiers
uv run classeur scan                         # lecture + fiches (index incrémental)
uv run classeur plan                         # arborescence proposée ; rien ne bouge
uv run classeur apply
uv run classeur undo
uv run pytest                                # 189 tests, aucun modèle requis
```

Sur un échantillon de vrais fichiers, dans un bac à sable à part (ignoré par git) :

```bash
uv run classeur sandbox create --vide --path sandbox-reel
uv run classeur sandbox import ~/Downloads --path sandbox-reel --limit 50   # tirage au hasard, copie seule
uv run classeur scan sandbox-reel --fiches llm
uv run classeur plan sandbox-reel --embed st --noms llm
```

`sandbox import` tire les fichiers au hasard (graine fixe : `--graine` pour un autre
tirage) parmi ceux que classeur sait lire, au premier niveau du dossier (`--recursif`
pour descendre, projets et applications exclus).

## L'appli de bureau

```bash
uv sync --extra app --extra agent   # --extra agent : le moteur de l'agent classeur (llama.cpp)
uv run classeur-app                 # fenêtre native ; --navigateur pour l'ouvrir dans le navigateur
```

Choisir un dossier, **Analyser**, lire le plan (gratuit), **Appliquer** (licence),
**Annuler le dernier rangement** si besoin.

![Le plan proposé par l'appli sur le dossier de démonstration](site/media/classeur-plan.png)

- **Gratuit pour voir, payant pour appliquer.** Tant que la vente n'est pas ouverte, la
  clé de démonstration `CLSR-DEMO-2026` active l'appli. Pour vendre : [docs/vendre-avec-polar.md](docs/vendre-avec-polar.md).
- **Une clé, deux ordinateurs.** La licence s'active une fois sur l'ordinateur, puis se
  revérifie en arrière-plan au plus une fois par mois ; hors ligne, elle reste valable.
  « Libérer cet ordinateur » rend la place à un autre. Le code est ouvert : un développeur
  pourrait contourner la licence. La protection vise le cas courant, la clé qu'on fait passer
  à tout le monde.
- **Tes fichiers ne quittent jamais l'ordinateur.** Seule la clé de licence est vérifiée en
  ligne auprès de Polar.sh : la clé, l'identifiant de la boutique, le nom du système et une
  empreinte de l'ordinateur (un hachage SHA-256 salé de son identifiant : un pseudonyme stable,
  jamais l'identifiant lui-même), rien d'autre. L'appli force aussi le mode hors ligne des
  modèles locaux (`HF_HUB_OFFLINE`) ; dans l'appli installée, le seul autre téléchargement est
  celui de l'agent, au clic.
- **L'agent classeur** (avec la licence) : un petit modèle qui tourne sur l'ordinateur et
  transforme une demande en français (« regroupe Banque avec Finances ») en retouches du plan,
  à accepter d'un clic. Voir [plus bas](#lagent-classeur).
- **Une seule action à la fois** : analyser, appliquer et annuler ne se chevauchent jamais,
  et un rangement interrompu en route renvoie vers « Annuler ».
- **Page locale protégée** : servie sur 127.0.0.1 avec un jeton aléatoire, en-tête Host
  contrôlé, politique de sécurité stricte ; les noms de fichiers ne sont jamais interprétés
  comme du HTML.
- `CLASSEUR_SANDBOX_ONLY=1` limite l'appli aux bacs à sable (démos, essais).
- Journal pour le support : `classeur.log` dans le dossier de l'appli
  (`~/Library/Application Support/classeur`, `%APPDATA%\classeur`, `~/.local/share/classeur`).

### Installables

```bash
UV_PROJECT_ENVIRONMENT=.venv-build uv sync --frozen --extra app --extra agent --no-dev
UV_PROJECT_ENVIRONMENT=.venv-build uv run --frozen --no-dev --with pyinstaller python packaging/build.py
```

Produit `dist/classeur-<version>-<système>.dmg`, `-setup.exe` (Inno Setup) ou `.tar.gz`,
avec le moteur léger, sans les modèles : environ 72 Mo sur Mac, 180 Mo sur Linux. Le moteur
de l'agent (llama.cpp) ajoute environ 37 Mo sur Mac ; son modèle n'est jamais dans l'installeur. Sur
Mac Intel, llama.cpp n'a pas de paquet prêt : la CI le compile (pour tous les processeurs
Intel, sans Metal).

| Cible | État |
|---|---|
| macOS Apple Silicon | Construit et vérifié ici : démarrage en 1,1 s, parcours complet, 31 fichiers analysés en 2,5 s. **Non signé** : clic droit → Ouvrir au premier lancement. |
| Linux arm64 | Construit et vérifié dans Docker **sans réseau** : même résultat. Sans GTK, l'appli s'ouvre dans le navigateur. |
| macOS Intel, Linux x64, Windows | Construits par la CI. Windows n'a encore jamais été lancé sur une vraie machine. |

Publier une version : `git tag v0.1.0 && git push origin v0.1.0`. Le workflow
[release.yml](.github/workflows/release.yml) teste, construit les quatre cibles et crée un
**brouillon** de version GitHub, invisible tant que tu ne le publies pas. La signature et la
notarisation macOS s'activent avec les secrets listés en tête du workflow (compte Apple
Developer).

### Vidéos et page de vente

```bash
uv run --with playwright python scripts/demo_video.py --repeter   # vérifie chaque étape, captures
uv run --with playwright python scripts/demo_video.py             # site/media/*.mp4
```

Le script démarre l'appli sur un bac de démonstration fictif dans un Chrome invisible : il
ne filme pas l'écran et ne touche aucun vrai fichier. Il produit une vidéo paysage
(53 s, 1280×720) et une verticale pour les réseaux (27 s, 1080×1920). Le site de vente est
dans [site/](site/index.html) : des fichiers statiques, sans serveur ni cookie, prévus pour
getclasseur.com sur GitHub Pages ([liste du lancement](docs/mettre-en-ligne.md)), et le plan
de lancement est [docs/plan-de-communication.md](docs/plan-de-communication.md).

## L'agent classeur

Avec la licence, la carte « Agent classeur » de l'appli installe un petit modèle (Qwen3.5-0.8B
quantifié Q4_K_M, 530 Mo, licence Apache 2.0) : téléchargé une fois depuis Hugging Face, à une
révision fixe, taille et SHA-256 vérifiés, reprise si la connexion coupe, désinstallable. Il
tourne avec llama.cpp (Metal sur Mac), hors ligne. Page pour les non-techniciens :
[site/agent.html](site/agent.html).

Un modèle aussi petit se trompe vite ; on ne lui laisse que des choix simples :

1. [agent_request.py](src/classeur/agent_request.py) lit d'abord la demande : seuls les
   dossiers qu'elle nomme et les numéros de fichiers qu'elle cite lui sont proposés ; une mise
   en forme (« en gras ») ou une suppression est refusée sans lui.
2. [agent.py](src/classeur/agent.py) contraint sa réponse par un schéma JSON (grammaire de
   llama.cpp) : une liste fermée d'actions, les deux dossiers d'un regroupement dans l'ordre de
   la phrase, cinq actions au plus. Un nom qu'il écrit doit venir de la demande.
3. Chaque action passe par la même validation que le glisser-déposer, et rien ne change sans
   un clic sur « Appliquer au plan » (une seule étape à annuler).

```bash
uv run --extra agent python scripts/eval_assistant.py   # 45 demandes : tests/fixtures/assistant_eval.jsonl
```

Sur un Mac M4 Max : **43/45 justes (96 %), aucune action hors de l'attendu**, 0,6 s par demande
(1,7 s au plus, la première). Les deux ratés finissent en « pas compris », jamais en mauvaise
retouche. Vérifié aussi dans l'appli construite (`dist/classeur.app`) : 1,3 s pour la première
réponse d'un lancement (SHA-256 revérifié et modèle chargé compris), 0,6 s ensuite ; la toute
première fois qu'une nouvelle version de l'appli sert l'agent, macOS compile ses shaders Metal
(~13 s, une seule fois). Les consignes et les exemples restent en mémoire d'une demande à l'autre : sans
cela, Qwen3.5 (un modèle hybride) les relisait à chaque fois.

## Pipeline

```
scan ─► type réel ─► extraction ─► fiche ─► embedding ─► clustering ─► nommage ─► plan ─► apply / undo
        magic bytes   texte d'abord  type,     fiche +      2 niveaux     dossiers
                      OCR si scan    date,     début du                   + fichiers
                                     entités   contenu
```

| Module | Rôle | Repris de hudex-data |
|---|---|---|
| `safety.py` | bac à sable pour la ligne de commande, vrai dossier vérifié pour l'appli ; refuse tout chemin qui sort du dossier (`..`, liens, état interne) | |
| `sandbox.py` | génère le corpus de test ; copie un échantillon de vrais fichiers | |
| `filetypes.py` | type réel par magic bytes (PDF sans extension, docx = zip...) | `EXTENSION_MAP` |
| `extract.py` | texte natif (pdfium, docx, xlsx, pptx), OCR seulement si la couche texte manque | routage TEXT / OCR / DESCRIBE, seuil 50 car./page |
| `ocr.py` | OCR local : Apple Vision sur Mac, RapidOCR (ONNX) ailleurs | |
| `llm.py` | Qwen3-4B en local : MLX sur Mac Apple Silicon, llama.cpp (GGUF) ailleurs | |
| `scan.py` | index SQLite par SHA-256 : un fichier déplacé n'est pas relu | |
| `understand.py` | fiche par règles, ou par Qwen3-4B en JSON validé puis vérifié contre le texte ; entités GLiNER2 en option ; noms des dossiers thématiques | GLiNER2.5 multi, chargement `AutoExtractor` |
| `embed.py` | TF-IDF (sans modèle) ou Qwen3-Embedding-0.6B | |
| `organize.py` | clustering hiérarchique corrigé par les fiches (type, émetteur), dossiers parents, noms de dossiers et de fichiers | |
| `plan.py` | plan JSON, application par `os.rename` avec journal, annulation | |
| `pipeline.py` | enchaînement commun à la ligne de commande et à l'appli : fiches, regroupement, plan | |
| `app/` | appli de bureau : `service.py` (actions, une à la fois), `licence.py` (Polar.sh), `server.py` (page locale à jeton), `window.py` (fenêtre pywebview) | |

## Garanties du bac à sable

- `require_sandbox` : marqueur obligatoire, jamais `~` ni `/`.
- `ensure_inside` : chaque source et destination est résolue (liens compris) et doit rester dans le bac à sable.
- `apply` ne déplace un fichier que s'il n'a pas changé depuis le plan (même SHA-256), n'écrase jamais, et journalise chaque opération avant la suivante.
- `undo` rejoue le journal à l'envers, dossiers vidés compris.
- `sandbox create --force` ne supprime qu'un dossier qui porte déjà le marqueur.
- Les fichiers d'identifiants (codes de secours, clés privées, secrets OAuth, jetons
  d'API), reconnus à leur nom ou à leurs premiers octets, sont laissés en place :
  jamais lus, indexés, copiés ni déplacés.
- Les scripts, les exports de données et les images sans texte gardent leur nom : ils
  changent de dossier, pas de nom.
- Une arborescence de code reste entière, là où elle est : un dossier avec un fichier de
  projet (`.git`, `pyproject.toml`, `package.json`, `requirements.txt`, `Makefile`…), ou dont
  un script de sous-dossier vise la racine (`../data`, `data/mesures.csv`, `import outils`).
  Le parcours descend dans les autres dossiers et ne fige que les projets trouvés plus bas.
- Un script en vrac qui cite un voisin (`python setup_data.py`, `read_csv("ventes.csv")`,
  `data/`) reste en place avec lui ; une page web enregistrée reste avec son dossier
  `page_files`. Seuls les scripts autonomes sont rangés.

## Modèles locaux (optionnels)

Sans modèle, le prototype tourne avec des règles et TF-IDF. Avec les modèles, tout
reste sur la machine (~3,2 Go dans le cache Hugging Face) :

```bash
uv sync --extra models
uv run classeur scan --fiches llm            # Qwen3-4B-Instruct-2507, MLX 4 bits (~2,1 Go), ~1 s par fichier
uv run classeur plan --embed st --noms llm   # Qwen3-Embedding-0.6B (~1,1 Go) + noms des dossiers thématiques
```

- `scan --force` refait toutes les fiches, après un changement de prompt ou de modèle.
- `scan --ner gliner` prend les entités de GLiNER2.5 (`fastino/gliner2.5-multi-v1`,
  chargé par `gliner2.AutoExtractor` comme dans hudex-data ; gliner2 épinglé en 2.1.0).
  Sur ce corpus il est plus bruité que le LLM (« Lyon », « projet digital ») : il reste en option.
- La sortie du LLM n'est jamais prise telle quelle : type ramené à une liste fermée,
  date gardée seulement si son année figure dans le texte (celle des règles prime),
  entités et titres recopiés avec la casse du texte, suffixes juridiques retirés,
  3 entités au plus.
- Le regroupement ne se fie pas qu'aux embeddings : dans un groupe, un document d'un
  autre type sort (un relevé bancaire qui cite « PRLV ELECTRA » n'est pas une facture
  Électra), et un même type venant de plusieurs émetteurs devient
  `Factures/Électra Énergie`, `Factures/Fibra Télécom`.
- Un fichier isolé va dans le dossier de son type (`Comptes rendus`), qui accueille aussi
  les groupes de ce type (`Comptes rendus/Dnrt`). Un type qui n'aurait qu'un fichier rejoint
  sa famille (`organize.FAMILIES` : `Finances`, `Administratif`, `Travail`, `Technique`…).
  Les dossiers de type se rangent sous leur famille (`Finances/Factures/Électra Énergie`)
  dès qu'elle contient autre chose ; les groupes thématiques (`Projet Atlas`) restent en haut.
- `--noms llm` ne sert qu'aux groupes sans type commun (« Voyage à Lisbonne »,
  « Logement ») ; les autres gardent un nom déduit des fiches.
- Seuils dans `organize.THRESHOLDS` (`st` calibré sur le bac à sable : 0,5 / 0,65) ;
  `--seuil` et `--seuil-parent` les remplacent pour un essai.

### Comparaison sur le bac à sable (31 fichiers)

| | Règles + TF-IDF | Qwen3-4B + Qwen3-Embedding |
|---|---|---|
| Dossiers au premier niveau | 7 | 6 |
| Fichiers isolés | 7, rangés par famille : `Administratif`, `Finances`, `Personnel`, `Voyages et réservations` | 3 : `Finances` (devis, confirmation de commande), `Personnel` (CV) |
| Voyage | `Lisbonne`, sans le billet d'avion | `Voyage à Lisbonne` : billet, hôtel, itinéraire |
| Logement | bail et attestation dans `Administratif` | `Logement` : bail Immo Rivage, assurance habitation |
| Recettes | 2 sur 3 | 3 sur 3 |
| Durée | quelques secondes | ~35 s de fiches + ~10 s de plan (modèles en cache) |

Les deux versions trouvent les factures par émetteur, les bulletins de paie, les relevés
et le projet Atlas ; aucune date n'est inventée.

## Sur Windows, Linux ou un Mac Intel

Le cœur (lecture des documents, règles, TF-IDF, regroupement, plan, application,
annulation) est en Python pur. Seuls l'OCR et le LLM changent de moteur selon la machine,
avec le même résultat attendu :

| | Mac Apple Silicon | Windows, Linux, Mac Intel |
|---|---|---|
| OCR | Apple Vision | RapidOCR : PP-OCRv6 multilingue (français compris), ONNX Runtime, modèles livrés dans le paquet |
| LLM (`--fiches llm`, `--noms llm`) | Qwen3-4B, MLX 4 bits (~2,1 Go) | le même Qwen3-4B en GGUF Q4_K_M (~2,5 Go), llama.cpp sur le processeur |
| Embeddings, GLiNER2 | identiques | identiques |

```bash
uv sync --extra models        # installe le bon moteur pour la machine
```

- `CLASSEUR_OCR=vision|rapidocr|none` et `CLASSEUR_LLM=mlx|llamacpp` forcent un moteur.
  Sur un Mac, `uv sync --extra models --extra portable` installe aussi ceux d'ailleurs
  pour les comparer.
- llama.cpp vient de son index officiel de paquets prêts (Windows, Linux, Mac Apple
  Silicon), déclaré dans `pyproject.toml` pour uv. Avec pip :
  `pip install llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu`.
  Sur Mac Intel, il n'y a pas de paquet prêt : il est compilé à l'installation (outils
  Xcode en ligne de commande requis).
- Une fois les modèles téléchargés, tout marche hors ligne (`HF_HUB_OFFLINE=1`).
- Matériel : sans modèle, n'importe quel ordinateur récent ; avec les modèles, 8 Go de
  mémoire au minimum, 16 Go pour être à l'aise.
- Les noms de fichiers et de dossiers sont valides sous Windows (ni `: * ? " < > |`, ni
  `CON`, `AUX`, `COM1`…), les chemins s'écrivent en `/` partout, et tous les fichiers texte
  de classeur sont lus et écrits en UTF-8.

## Licence

[Functional Source License 1.1, avec Apache 2.0 comme licence future](LICENSE)
(`FSL-1.1-ALv2`). Tu peux lire, modifier et utiliser le code, pour toi, dans ton
entreprise, pour enseigner ou faire de la recherche. La seule chose interdite est d'en
faire un produit concurrent payant. Deux ans après sa sortie, chaque version passe
automatiquement sous licence Apache 2.0. Ce n'est pas une licence open source au sens de
l'OSI : on parle de code « source disponible ».

**Logiciels tiers.** L'appli installée embarque Python et une cinquantaine de paquets. Son dossier
`licences` (`classeur.app/Contents/Resources/licences` sur Mac, `_internal/licences` ailleurs)
contient notre `LICENSE` et `THIRD_PARTY_NOTICES.txt`, avec la licence complète de chacun.
[packaging/notices.py](packaging/notices.py) récrit ce fichier à chaque construction, et la
construction échoue :

- si un paquet embarqué n'a pas sa mention ;
- si une bibliothèque sous GPL s'y glisse (encodeur x265, GNU readline) : elle obligerait à publier
  toute l'appli sous GPL. C'est pourquoi les photos HEIC sont lues avec **pi-heif**, qui ne fait
  que décoder, et non pillow-heif, dont l'encodeur x265 est sous GPL.

fpdf2, sous LGPL, est livré en fichiers source Python remplaçables (`packaging/hooks/hook-fpdf.py`),
et le texte de la GPL 3.0 auquel renvoie la LGPL est joint.

## Suite prévue

- Phase 2 : description des photos par un VLM local (Qwen3-VL), layout PP-DocLayout
  pour les tableaux et figures, `.doc`/`.xls` anciens.
- Phase 3 : surveillance de Téléchargements, rangement incrémental dans l'arborescence
  existante, apprentissage des corrections.
