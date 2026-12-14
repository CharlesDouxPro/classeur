"""Bac à sable de test : un faux dossier en désordre, fait de documents fictifs.

`create` génère une trentaine de fichiers (PDF texte, PDF scanné, Word, Excel,
PowerPoint, Markdown, texte, captures d'écran, photos) aux noms typiques d'un
dossier Téléchargements : `facture(1).pdf`, `document (3).docx`, `scan_0012.pdf`,
un PDF sans extension, un dépôt git à laisser intact... Toutes les entreprises et
personnes sont inventées.

`import_copies` copie (sans jamais déplacer ni modifier) un échantillon de vrais
fichiers dans le bac à sable, pour essayer l'outil sur des données réalistes.
"""

from __future__ import annotations

import os
import random
import re
import shutil
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from classeur_core import is_atomic_dir
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from classeur.filetypes import Kind, detect
from classeur.safety import MARKER, UnsafePathError, looks_secret

# Ce que classeur sait lire aujourd'hui : archives, .doc anciens et binaires
# n'apprendraient rien au test et prendraient des places dans l'échantillon.
READABLE = frozenset({Kind.PDF, Kind.DOCX, Kind.XLSX, Kind.PPTX, Kind.ODF, Kind.IMAGE, Kind.TEXT})
DEFAULT_SEED = 0

FONT_CANDIDATES = [
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]

CLIENT = "Camille Martin\n12 rue des Lilas\n69003 Lyon"


# --------------------------------------------------------------------------
# Création / remise à zéro
# --------------------------------------------------------------------------


def create(path: Path, *, force: bool = False, corpus: bool = True) -> Path:
    """Crée le bac à sable *path*. Avec *force*, recrée un bac à sable existant.

    Sans *corpus*, le bac à sable reste vide (pour n'y mettre que des copies de vrais
    fichiers). Un dossier existant qui n'est pas un bac à sable n'est jamais supprimé.
    """
    path = Path(path).expanduser().resolve()
    if path.exists() and any(path.iterdir()):
        if not (path / MARKER).is_file():
            raise UnsafePathError(
                f"{path} existe et n'est pas un bac à sable : je n'y touche pas."
            )
        if not force:
            raise UnsafePathError(f"{path} existe déjà. Ajoute --force pour le recréer.")
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    (path / MARKER).write_text(
        "Bac à sable classeur : tout ce dossier peut être modifié ou supprimé.\n",
        encoding="utf-8",
    )
    if corpus:
        _generate_corpus(path)
    return path


def import_copies(
    source: Path,
    sandbox: Path,
    *,
    limit: int = 50,
    max_mb: int = 50,
    recursive: bool = False,
    seed: int = DEFAULT_SEED,
) -> list[Path]:
    """Copie un échantillon de *limit* fichiers de *source* dans `sandbox/importés/<nom>/`.

    L'échantillon est tiré au hasard parmi les fichiers que classeur sait lire, avec
    une graine fixe : la même commande refait le même tirage. Seul le premier niveau
    de *source* compte, sauf avec *recursive*, qui saute alors projets et applications.
    La source n'est que lue (`shutil.copy2`, jamais de déplacement) ; les fichiers
    cachés, les liens symboliques et ceux de plus de *max_mb* Mo sont ignorés.
    """
    source = Path(source).expanduser().resolve(strict=True)
    sandbox = Path(sandbox).resolve(strict=True)
    if sandbox.is_relative_to(source) or source.is_relative_to(sandbox):
        raise UnsafePathError("La source et le bac à sable ne doivent pas être imbriqués.")
    max_bytes = max_mb * 1024 * 1024
    candidates = [p for p in _source_files(source, recursive) if _importable(p, max_bytes)]
    chosen = sorted(random.Random(seed).sample(candidates, min(limit, len(candidates))))
    target_root = sandbox / "importés" / source.name
    copied: list[Path] = []
    for src in chosen:
        dst = target_root / src.relative_to(source)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(dst)
    return copied


def _source_files(source: Path, recursive: bool) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(source, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames if recursive and not d.startswith(".") and not is_atomic_dir(here / d)
        )
        for name in sorted(filenames):
            if not name.startswith("."):
                yield here / name


def _importable(path: Path, max_bytes: int) -> bool:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
        return False
    return not looks_secret(path) and detect(path) in READABLE


# --------------------------------------------------------------------------
# Corpus
# --------------------------------------------------------------------------


def _generate_corpus(root: Path) -> None:
    rng = random.Random(42)
    old = root / "vieux trucs"
    old.mkdir()

    # Énergie : 3 PDF texte, 1 scan, 1 ancien dans un sous-dossier
    for name, date, period, amount in [
        ("facture.pdf", "15/01/2025", "décembre 2024", "84,12"),
        ("facture(1).pdf", "15/02/2025", "janvier 2025", "97,40"),
        ("Facture_mars.pdf", "15/03/2025", "février 2025", "91,03"),
    ]:
        _pdf(root / name, _invoice_energy(date, period, amount, rng))
    _scanned_pdf(root / "scan_0012.pdf", _invoice_energy("15/04/2025", "mars 2025", "78,55", rng))
    _pdf(old / "facture_old.pdf", _invoice_energy("15/12/2024", "novembre 2024", "88,20", rng))

    # Internet : dont un PDF téléchargé sans extension
    _pdf(root / "fibra_2025_01.pdf", _invoice_telecom("05/01/2025", rng))
    _pdf(root / "telechargement", _invoice_telecom("05/02/2025", rng))

    # Salaire
    for name, month in [
        ("document.pdf", "janvier 2025"),
        ("document(1).pdf", "février 2025"),
        ("bulletin_mars.pdf", "mars 2025"),
    ]:
        _pdf(root / name, _payslip(month))

    # Banque
    _pdf(root / "releve.pdf", _bank_statement("janvier 2025", "31/01/2025", rng))
    _pdf(root / "releve (2).pdf", _bank_statement("février 2025", "28/02/2025", rng))

    # Logement
    _pdf(root / "attestation.pdf", _insurance())
    _docx(root / "document (3).docx", "Contrat de location", _lease())
    _pdf(old / "devis.pdf", _plumber_quote())

    # Projet Atlas : un même sujet sur cinq formats
    _docx(root / "CR reunion 12-03.docx", "Compte rendu – Projet Atlas", _atlas_minutes())
    _pptx(root / "presentation_finale_v2_DEF.pptx")
    _xlsx(root / "export.xlsx")
    (root / "notes.md").write_text(_atlas_notes(), encoding="utf-8")
    _pdf(root / "cahier_des_charges.pdf", _atlas_specs(), title="Cahier des charges Atlas")

    # Voyage à Lisbonne
    _pdf(root / "billet.pdf", _plane_ticket())
    (root / "confirmation.txt").write_text(_hotel_booking(), encoding="utf-8")
    (root / "lisbonne.md").write_text(_itinerary(), encoding="utf-8")
    for i, (stamp, hue) in enumerate(
        [("2025:07:15 18:42:10", 20), ("2025:07:16 11:05:33", 200), ("2025:07:17 20:13:02", 280)]
    ):
        _photo(root / f"IMG_{2041 + i}.jpg", stamp, hue, rng)

    # Recettes
    (root / "Sans titre.txt").write_text(_recipe_tart(), encoding="utf-8")
    _docx(root / "recette.docx", "Gratin dauphinois", _recipe_gratin())
    (root / "crepes.md").write_text(_recipe_crepes(), encoding="utf-8")

    # Divers
    _docx(root / "CV_2025.docx", "Camille Martin", _cv())
    _screenshot(root / "Capture d’écran 2025-05-02 à 10.14.22.png")

    # À ne jamais toucher : un projet de code (dépôt git) et un fichier caché
    site = root / "mon-site"
    (site / ".git").mkdir(parents=True)
    (site / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (site / "index.html").write_text("<!doctype html><title>Mon site</title>\n", encoding="utf-8")
    (root / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")

    # Des dates de modification sans rapport avec le contenu, comme après un téléchargement
    for path in root.rglob("*"):
        if path.is_file() and path.name != MARKER:
            stamp = datetime(2025, 6, 1).timestamp() + rng.randint(0, 90 * 86400)
            os.utime(path, (stamp, stamp))


# --------------------------------------------------------------------------
# Contenus (tous fictifs)
# --------------------------------------------------------------------------


def _invoice_energy(date: str, period: str, amount: str, rng: random.Random) -> str:
    return f"""ÉLECTRA ÉNERGIE
Fournisseur d'électricité – 8 avenue des Volts, 75012 Paris

FACTURE N° EE-{rng.randint(100000, 999999)}
Date de facture : {date}

{CLIENT}

Référence client : 7 412 330 918
Période de consommation : {period}
Consommation relevée : {rng.randint(180, 320)} kWh
Abonnement Base 6 kVA : 13,64 €
Consommation : {amount} € TTC

Montant total à payer : {amount} € TTC
Prélèvement automatique le {date}.
Merci de votre confiance. Électra Énergie, l'énergie qui vous ressemble."""


def _invoice_telecom(date: str, rng: random.Random) -> str:
    return f"""Fibra Télécom
Votre facture Internet

Facture n° FT{rng.randint(10000000, 99999999)} du {date}
Titulaire : Camille Martin – 12 rue des Lilas, 69003 Lyon
Offre : Fibra Box Fibre 1 Gb/s + TV
Abonnement mensuel : 34,99 € TTC
Options : bouquet Ciné 5,00 € TTC
Total TTC : 39,99 €

Le montant sera prélevé sur votre compte. Assistance : 3900 (service gratuit)."""


def _payslip(month: str) -> str:
    return f"""BULLETIN DE PAIE
Période : {month}

Employeur : Orion Conseil SAS – 40 quai Perrache, 69002 Lyon – SIRET 812 345 678 00021
Salarié : Camille Martin – Emploi : Cheffe de projet digital – Statut : cadre

Salaire de base ........................ 3 450,00 €
Prime d'objectifs ........................ 150,00 €
Salaire brut ........................... 3 600,00 €
Cotisations salariales .................... 792,00 €
Net à payer avant impôt ................ 2 808,00 €
Prélèvement à la source (taux 7,2 %) ...... 202,18 €
Net payé ............................... 2 605,82 €

Congés payés acquis : 2,08 jours. Conservez ce bulletin sans limitation de durée."""


def _bank_statement(month: str, date: str, rng: random.Random) -> str:
    lines = "\n".join(
        f"{rng.randint(1, 28):02d}  {label:<38} {amount}"
        for label, amount in [
            ("PRLV ELECTRA ENERGIE", "-91,03"),
            ("PRLV FIBRA TELECOM", "-39,99"),
            ("VIR ORION CONSEIL SALAIRE", "+2 605,82"),
            ("CB MONOPRIX LYON 3", "-47,18"),
            ("PRLV IMMO RIVAGE LOYER", "-920,00"),
        ]
    )
    return f"""BANQUE LUMIÈRE
Relevé de compte courant – {month}

Titulaire : Mme Camille Martin
IBAN : FR76 0000 0000 0000 0000 0000 000 (fictif)
Arrêté au {date}

Date  Libellé                                 Montant (€)
{lines}

Solde au {date} : 3 214,56 €"""


def _insurance() -> str:
    return """MUTUELLE HORIZON – Assurance habitation

ATTESTATION D'ASSURANCE

Nous soussignés, Mutuelle Horizon, attestons que Mme Camille Martin est titulaire
du contrat Habitation Sérénité n° MH-2025-55821, garantissant le logement situé
12 rue des Lilas, 69003 Lyon (appartement 3 pièces, 64 m²).

Période de validité : du 01/01/2025 au 31/12/2025.
Garanties : responsabilité civile, incendie, dégâts des eaux, vol.

Fait à Niort, le 02/01/2025. Pour faire valoir ce que de droit."""


def _lease() -> list[str]:
    return [
        "Entre les soussignés : Immo Rivage, agence immobilière, 5 place Bellecour, 69002 Lyon, "
        "mandataire du bailleur, et Mme Camille Martin, ci-après « le locataire ».",
        "Objet : location d'un appartement de 3 pièces de 64 m², 12 rue des Lilas, 69003 Lyon, "
        "à usage d'habitation principale.",
        "Date de prise d'effet : 01/09/2024. Durée : 3 ans, renouvelable tacitement.",
        "Loyer mensuel : 850,00 € hors charges ; provision sur charges : 70,00 €. "
        "Dépôt de garantie : 850,00 €.",
        "Le loyer est payable d'avance le 1er de chaque mois. Fait à Lyon le 25/08/2024.",
    ]


def _plumber_quote() -> str:
    return """Plomberie Durand & Fils
27 rue Paul Bert, 69003 Lyon – Tél. 04 00 00 00 00

DEVIS N° 2024-118 – Date : 03/10/2024
Client : Camille Martin, 12 rue des Lilas, 69003 Lyon

Remplacement du chauffe-eau électrique 150 L ....... 690,00 € HT
Main d'œuvre (3 h) ................................. 180,00 € HT
Total HT : 870,00 € – TVA 10 % : 87,00 € – Total TTC : 957,00 €

Devis valable 1 mois. Bon pour accord, date et signature :"""


def _atlas_minutes() -> list[str]:
    return [
        "Date : 12/03/2025 – Participants : Camille Martin (Orion Conseil), Hugo Lefèvre (Maison Verdier), "
        "Inès Moreau (développement).",
        "Objet : point d'avancement du Projet Atlas, refonte du site e-commerce de Maison Verdier.",
        "Décisions : la maquette de la page produit est validée ; le paiement en trois fois est reporté "
        "au lot 2 ; la recette commence le 7 avril.",
        "Risques : la migration du catalogue (4 200 références) prend du retard ; Inès propose un script "
        "d'import automatique.",
        "Prochain point : 26/03/2025.",
    ]


def _atlas_notes() -> str:
    return """# Atlas – notes en vrac

- relancer Hugo (Maison Verdier) pour les photos produits HD
- vérifier le budget du lot 2 avec la direction d'Orion Conseil
- migration catalogue : 4 200 références, script d'import d'Inès à tester
- idée : moteur de recherche avec filtres par matière (lin, coton, laine)

Contacts : Hugo Lefèvre (client), Inès Moreau (dev)
"""


def _atlas_specs() -> str:
    return """Cahier des charges – Projet Atlas
Refonte du site e-commerce Maison Verdier (linge de maison)

1. Contexte
Maison Verdier vend du linge de maison en lin et coton. Le site actuel ne s'affiche
pas correctement sur mobile et son catalogue est saisi à la main.

2. Objectifs
- Un site responsive, rapide, avec un tunnel de commande en trois étapes.
- Un catalogue de 4 200 références importé automatiquement depuis l'ERP.
- Un paiement en plusieurs fois (lot 2).

3. Planning
Lot 1 : janvier à avril 2025. Recette à partir du 7 avril. Mise en ligne en mai 2025.

4. Budget
Lot 1 : 48 000 € HT. Lot 2 : 22 000 € HT.

Rédigé par Orion Conseil pour Maison Verdier – version 1.3 du 10/01/2025."""


def _plane_ticket() -> str:
    return """AIR AZUR – Carte d'embarquement / Billet électronique

Passager : MARTIN / CAMILLE MME
Réservation : QX7P2L

Vol AZ 1824 – Lundi 14 juillet 2025
Départ : Lyon Saint-Exupéry (LYS) 07:35 – Terminal 1
Arrivée : Lisbonne Humberto Delgado (LIS) 09:10 heure locale

Vol AZ 1825 – Vendredi 18 juillet 2025
Départ : Lisbonne (LIS) 19:40 – Arrivée : Lyon (LYS) 23:05

Bagage cabine 10 kg inclus. Embarquement fermé 20 minutes avant le départ."""


def _hotel_booking() -> str:
    return """Confirmation de réservation – Hôtel Miradouro, Lisbonne

Bonjour Camille,

Merci d'avoir réservé à l'Hôtel Miradouro (Rua da Saudade 14, Alfama, Lisbonne).
Arrivée : lundi 14 juillet 2025 (à partir de 14h)
Départ : vendredi 18 juillet 2025 (avant 11h)
Chambre double vue sur le Tage – 4 nuits – petit-déjeuner inclus
Total : 612,00 € (payé)

Numéro de confirmation : MIR-88213
À bientôt à Lisbonne !
"""


def _itinerary() -> str:
    return """# Lisbonne – juillet 2025

## Lundi 14
Arrivée 9h10, dépôt des bagages à l'Hôtel Miradouro, balade dans l'Alfama, tram 28.

## Mardi 15
Belém : tour, monastère des Hiéronymites, pastéis de nata.

## Mercredi 16
Excursion à Sintra (train depuis Rossio), palais de la Pena.

## Jeudi 17
LX Factory, coucher de soleil au miradouro da Senhora do Monte.

## Vendredi 18
Marché da Ribeira, vol retour 19h40.
"""


def _recipe_tart() -> str:
    return """Tarte aux pommes de mamie

Ingrédients (6 personnes) : 1 pâte brisée, 6 pommes golden, 50 g de sucre,
30 g de beurre, 1 sachet de sucre vanillé, une pincée de cannelle.

Préparation :
1. Préchauffer le four à 200 °C.
2. Étaler la pâte dans un moule, piquer le fond.
3. Éplucher et couper les pommes en fines lamelles, les disposer en rosace.
4. Saupoudrer de sucre et de cannelle, parsemer de beurre.
5. Cuire 35 minutes.
"""


def _recipe_gratin() -> list[str]:
    return [
        "Ingrédients pour 4 personnes : 1 kg de pommes de terre, 50 cl de lait entier, 20 cl de crème, "
        "1 gousse d'ail, noix de muscade, sel, poivre, 20 g de beurre.",
        "Préchauffer le four à 160 °C. Éplucher et couper les pommes de terre en rondelles fines.",
        "Faire chauffer le lait avec l'ail, la muscade, le sel et le poivre ; y cuire les rondelles 10 minutes.",
        "Verser dans un plat beurré, napper de crème et enfourner 1 heure.",
    ]


def _recipe_crepes() -> str:
    return """# Pâte à crêpes

Pour 15 crêpes : 250 g de farine, 4 œufs, 50 cl de lait, 1 pincée de sel, 2 cuillères à soupe de sucre,
50 g de beurre fondu.

1. Mettre la farine dans un saladier, faire un puits, ajouter les œufs.
2. Verser le lait petit à petit en fouettant pour éviter les grumeaux.
3. Ajouter le beurre fondu, laisser reposer 1 heure.
4. Cuire dans une poêle chaude légèrement huilée.
"""


def _cv() -> list[str]:
    return [
        "Cheffe de projet digital – 8 ans d'expérience – Lyon – camille.martin@example.com",
        "Expérience : depuis 2021, Orion Conseil, cheffe de projet (refontes e-commerce, Projet Atlas pour "
        "Maison Verdier). 2017-2021 : chargée de projet web chez une agence lyonnaise.",
        "Formation : Master Management de projets numériques, Université Lyon 2 (2017).",
        "Compétences : gestion de projet agile, UX, Shopify, recette, animation d'ateliers. "
        "Langues : anglais courant, portugais notions.",
    ]


# --------------------------------------------------------------------------
# Écriture des formats
# --------------------------------------------------------------------------


def _font_path() -> str | None:
    return next((p for p in FONT_CANDIDATES if Path(p).is_file()), None)


# Le corpus est déterministe : mêmes octets à chaque création (dates internes et horodatages
# des archives fixés), pour que les plans de référence des tests restent comparables.
CORPUS_DATE = datetime(2025, 5, 2, 10, 0, tzinfo=UTC)


_CORE_DATES = re.compile(rb"(<dcterms:(?:created|modified)\b[^>]*>)[^<]*(</dcterms:)")


def _freeze_zip(path: Path) -> None:
    """Réécrit l'archive *path* (docx, xlsx, pptx) avec des horodatages fixes."""
    with zipfile.ZipFile(path) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    stamp = CORPUS_DATE.timetuple()[:6]
    with zipfile.ZipFile(path, "w") as target:
        for info, data in entries:
            if info.filename == "docProps/core.xml":  # openpyxl date « modified » à l'enregistrement
                data = _CORE_DATES.sub(rb"\g<1>" + CORPUS_DATE.strftime("%Y-%m-%dT%H:%M:%SZ").encode() + rb"\g<2>", data)
            frozen = zipfile.ZipInfo(info.filename, date_time=stamp)
            frozen.compress_type = info.compress_type
            frozen.external_attr = info.external_attr
            target.writestr(frozen, data)


def _pdf(path: Path, text: str, *, title: str | None = None) -> None:
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos

    pdf = FPDF(format="A4")
    pdf.set_creation_date(CORPUS_DATE)
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    font = _font_path()
    if font:
        pdf.add_font("Doc", "", font)
        pdf.set_font("Doc", size=11)
    else:  # police intégrée : latin-1 seulement
        pdf.set_font("helvetica", size=11)
        text = text.replace("€", "EUR").replace("’", "'").replace("œ", "oe").replace("–", "-")
    if title:
        pdf.set_title(title)
    for line in text.splitlines():
        pdf.multi_cell(0, 6, line or " ", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.output(str(path))


def _render_text_image(text: str, size: tuple[int, int], font_size: int) -> Image.Image:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font_file = _font_path()
    font = ImageFont.truetype(font_file, font_size) if font_file else ImageFont.load_default()
    y = 90
    for line in text.splitlines():
        draw.text((90, y), line, fill=(25, 25, 25), font=font)
        y += int(font_size * 1.45)
    return image


def _scanned_pdf(path: Path, text: str) -> None:
    """Un PDF fait d'une seule image, sans couche texte : il faut l'OCR pour le lire."""
    page = _render_text_image(text, (1240, 1754), 26)
    page = page.rotate(0.8, fillcolor="white", resample=Image.Resampling.BICUBIC)
    page = page.filter(ImageFilter.GaussianBlur(0.6)).convert("L")
    page.save(path, "PDF", resolution=150, creationDate=CORPUS_DATE.timetuple(), modDate=CORPUS_DATE.timetuple())


def _screenshot(path: Path) -> None:
    text = (
        "Librairie Pages d'Or – Confirmation de commande\n\n"
        "Commande n° 48213 du 02/05/2025\n"
        "1 × « L'Art de ranger » ........ 18,90 €\n"
        "1 × « Lisbonne, guide 2025 » ... 21,50 €\n"
        "1 × « Cuisine du Portugal » .... 14,50 €\n\n"
        "Total payé : 54,90 €   Livraison prévue le 06/05/2025"
    )
    image = _render_text_image(text, (1200, 640), 30)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1200, 50), fill=(235, 235, 240))
    for i, color in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        draw.ellipse((20 + i * 30, 15, 38 + i * 30, 33), fill=color)
    image.save(path, "PNG")


def _photo(path: Path, stamp: str, hue: int, rng: random.Random) -> None:
    """Une « photo » sans texte (dégradé et formes), datée par ses EXIF."""
    w, h = 1024, 768
    image = Image.new("HSV", (w, h))
    draw = ImageDraw.Draw(image)
    for y in range(h):
        draw.line((0, y, w, y), fill=(int(hue + y / h * 40) % 256, 160, 255 - y // 6))
    image = image.convert("RGB")
    draw = ImageDraw.Draw(image)
    for _ in range(6):
        x, y, r = rng.randint(0, w), rng.randint(h // 2, h), rng.randint(30, 140)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(rng.randint(0, 80),) * 3)
    exif = Image.Exif()
    exif[0x0132] = stamp  # DateTime
    exif[0x010F] = "Fictif"  # Make
    exif.get_ifd(0x8769)[0x9003] = stamp  # DateTimeOriginal
    image.save(path, "JPEG", exif=exif, quality=88)


def _docx(path: Path, heading: str, paragraphs: list[str]) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading(heading, level=1)
    for paragraph in paragraphs:
        doc.add_paragraph(paragraph)
    doc.core_properties.author = "Camille Martin"
    doc.core_properties.created = doc.core_properties.modified = CORPUS_DATE.replace(tzinfo=None)
    doc.save(str(path))
    _freeze_zip(path)


def _pptx(path: Path) -> None:
    from pptx import Presentation

    prs = Presentation()
    slides = [
        ("Projet Atlas", "Refonte du site e-commerce Maison Verdier – Comité de lancement, janvier 2025"),
        ("Objectifs", "Site responsive\nCatalogue de 4 200 références importé depuis l'ERP\nPaiement en plusieurs fois (lot 2)"),
        ("Planning", "Lot 1 : janvier – avril 2025\nRecette : à partir du 7 avril\nMise en ligne : mai 2025"),
        ("Équipe", "Orion Conseil : Camille Martin (cheffe de projet), Inès Moreau (développement)\nMaison Verdier : Hugo Lefèvre"),
    ]
    for i, (title, body) in enumerate(slides):
        slide = prs.slides.add_slide(prs.slide_layouts[0 if i == 0 else 1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    prs.core_properties.created = prs.core_properties.modified = CORPUS_DATE.replace(tzinfo=None)
    prs.save(str(path))
    _freeze_zip(path)


def _xlsx(path: Path) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Budget Atlas"
    rows = [
        ("Projet Atlas – Budget lot 1", None, None),
        ("Poste", "Jours", "Montant HT (€)"),
        ("Gestion de projet (Orion Conseil)", 20, 13000),
        ("Design UX/UI", 15, 9000),
        ("Développement front", 25, 15000),
        ("Import catalogue ERP", 10, 6000),
        ("Recette", 8, 5000),
        ("Total", 78, 48000),
    ]
    for row in rows:
        ws.append(row)
    wb.properties.created = wb.properties.modified = CORPUS_DATE.replace(tzinfo=None)
    wb.save(str(path))
    _freeze_zip(path)
