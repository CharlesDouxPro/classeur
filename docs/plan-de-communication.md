# Plan de communication de lancement : « classeur »

Version de travail du 14 décembre 2026. Les points à confirmer sont regroupés en section 0 et marqués « [À CONFIRMER] » dans le texte.

> **Mise à jour du 14 décembre 2026, après la préparation du déploiement.**
>
> - **Ce qui change dans les messages** : l'appli installable n'embarque pas les modèles d'IA de 3 Go. Elle utilise le moteur léger : lecture du texte, OCR du système (Apple Vision sur Mac, RapidOCR ailleurs), regroupement par similarité et règles de nommage. Elle pèse environ 80 Mo (Mac), marche hors ligne dès l'installation et ne télécharge rien ensuite. Les mentions « environ 3 Go » ont été corrigées plus bas.
> - **Formule juste pour la vie privée** : « Tes fichiers ne quittent jamais ton ordinateur. » Ne pas écrire « rien ne sort » sans nuance : la clé de licence est vérifiée en ligne auprès de Polar, à l'activation puis au démarrage. Seuls partent la clé, l'identifiant de la boutique et « classeur sur macOS/Windows/Linux ». Aucun nom de fichier, aucun chemin, aucun contenu.
> - **« IA »** : les messages qui parlent d'« une IA qui range » restent défendables (OCR et regroupement par similarité sont de l'apprentissage automatique), mais les noms de dossiers viennent de règles, pas d'un modèle de langage. Préférer « range par le sens de tes fichiers » à « une IA lit tes papiers ». [À CONFIRMER]
>
> **État des prérequis (section 3)** :
>
> | | État |
> |---|---|
> | P1 vrais dossiers | **Fait** dans l'appli. Refusés : racine du disque, dossier personnel lui-même, dossiers système, d'applications ou cachés, projets de code. La ligne de commande reste limitée aux bacs à sable. |
> | P2 interface | **Faite** : choisir, analyser, plan, appliquer, annuler, licence. Vidéos tournées sur des données fictives (`docs/videos/`). |
> | P3 annulation | **Testée** automatiquement, y compris un rangement interrompu en route (le message renvoie vers « Annuler »). À refaire à la main sur une copie de vrai dossier pendant la bêta. |
> | P4 exclusions | **Testées** (projets de code, pages web enregistrées, fichiers d'identifiants). |
> | P5 téléchargement des modèles | **Sans objet** pour l'appli installable (moteur léger, rien à télécharger). |
> | P6 achat Polar | **Code prêt et testé** (activation, refus, révocation, hors ligne). Reste à créer le compte Polar et à faire un achat test : `docs/vendre-avec-polar.md`. |
> | P7 page de vente, dépôt | **Brouillons prêts** (`docs/index.html`, README). Licence choisie : FSL-1.1-ALv2 (`LICENSE`). Reste : titulaire du copyright, domaine, publication. |
> | P8 binaires | **Mac (Apple Silicon) construit et vérifié**, non signé ; **Linux vérifié sans réseau**. Signature et notarisation : compte Apple Developer requis. |
> | P9 Windows | Installeur construit par la CI, **jamais testé sur une vraie machine** : ne pas le promettre à J0. |

---

## 0. Points à confirmer avant tout le reste

| Sujet | État | Action |
|---|---|---|
| Nom du produit | « classeur » est un nom de travail. C'est un mot courant du français. Ma recherche rapide n'a trouvé aucune appli Mac du même nom, mais cette recherche était mince (résultats surtout Apple et outils voisins). Elle ne prouve rien. | Chercher « classeur » sur le Mac App Store, GitHub, Product Hunt, l'INPI (classes 9 et 42) et les noms de domaine. Un mot aussi courant sera difficile à référencer (« classeur » renvoie aux classeurs de bureau, à Excel, etc.). |
| Alternatives de nom si besoin | Non vérifiées, à tester avec les mêmes contrôles. | « Rangeo », « Tiroir », « Archiviste ». Critère : un nom qui se tape facilement et reste unique dans une recherche. |
| URL / domaine | Non défini. | Réserver le domaine et le dépôt GitHub avant J-14. |
| Date de lancement public (J0) | Non fixée. | Elle dépend du mode « vrais dossiers » (prérequis P1). Éviter fin décembre, période creuse en presse, et privilégier un mardi ou mercredi. |
| Quota « premiers acheteurs à 5 € » | Les faits disent « premiers acheteurs » sans chiffre. | Fixer un nombre ou une date réelle (exemple : les 100 premiers). Sans limite réelle, ne pas écrire de compte à rebours. |
| Prix définitif (15 € ou 19 €) | Fourchette seulement. | Trancher avant J-7. Ce plan utilise « 15 à 19 € » tant que ce n'est pas fait. |
| Politique de remboursement | Non précisée. | Proposition : 14 jours, sans justification. À valider avec les conditions de Polar.sh. |
| Frais et TVA via Polar.sh | Non vérifiés ici. | Relire les frais et le traitement de la TVA dans la documentation de Polar.sh. |
| Licence « source disponible » | **Choisie le 14 décembre 2026 : Functional Source License 1.1, licence future Apache 2.0 (FSL-1.1-ALv2).** Lire, modifier, utiliser en interne : permis. Interdit : en faire un produit concurrent payant. Chaque version passe sous Apache 2.0 deux ans après sa sortie. | Ne jamais écrire « open source » : une licence source disponible n'est pas une licence libre. Écrire « code source lisible ». |
| Noms de médias et créateurs | Noms réels cités en section 5, mais ni contacts ni politiques de réception vérifiés. | Vérifier l'adresse de contact de chaque rédaction avant J-7. |
| Règles des subreddits | Ma recherche n'a pas pu les récupérer. | Relire la barre latérale de chaque subreddit avant de poster, car elles changent. |

---

## 1. Positionnement

### Phrase de positionnement
classeur aide les personnes dont les dossiers Téléchargements et Documents débordent à les ranger par le sens des fichiers, en lisant leur contenu sur leur propre ordinateur, sans compte et sans envoi dans le cloud.

### Promesse
Tu vois le plan de rangement complet avant que le moindre fichier bouge, et tu peux revenir en arrière d'un clic.

### Trois messages clés
1. **Il lit, il ne devine pas d'après le nom.** PDF (scannés compris, par OCR), Word, Excel, PowerPoint, images : classeur en tire le type de document, la date et les organismes. `Telechargement(7).pdf` devient `2025-03-14 Facture Électra Énergie.pdf`, rangé dans `Finances/Factures/Électra Énergie`.
2. **Rien ne sort de ton ordinateur.** Pas de compte, pas d'envoi, fonctionne hors ligne dès l'installation (environ 80 Mo). Seule la clé de licence est vérifiée en ligne. Le code source est lisible sur GitHub : tu peux vérifier.
3. **Tu gardes la main.** Le plan s'affiche avant tout déplacement. Un bouton annule le dernier rangement. Les projets de code et les pages web enregistrées restent en place. Les fichiers d'identifiants (codes de secours, clés) ne sont jamais touchés.

### Ce qu'on ne dit pas
- Pas de « magique », « intelligent », « révolutionnaire », « en un clic » pour le rangement lui-même (l'analyse prend du temps).
- Pas de pourcentage de précision : aucun chiffre mesuré n'est disponible.
- Pas de « marche sur Windows » : prévu, pas encore testé sur une vraie machine. On dit « bientôt ».
- Pas de « open source » (voir section 0).
- Pas de « annule tout l'historique » : le bouton annule le dernier rangement.
- Pas de « zéro risque ». On dit : plan visible d'abord, annulation du dernier rangement.
- Pas de « comme Hazel mais mieux » : ce sont deux logiques différentes (règles écrites par toi contre lecture du contenu).
- Aucune promesse de vitesse tant qu'elle n'est pas mesurée sur plusieurs machines.

---

## 2. Cibles

### Persona A : Camille, indépendante noyée sous les factures
- **Profil** : graphiste ou consultante, 34 ans, Mac. Son dossier Téléchargements contient des factures fournisseurs, des devis, des contrats et des relevés, sous des noms comme `scan0042.pdf`.
- **Douleur** : chaque trimestre, elle perd un après-midi à retrouver les pièces pour la déclaration et le comptable. La peur d'oublier une facture.
- **Où elle est** : LinkedIn, Instagram, groupes d'indépendants, newsletters d'entrepreneurs, YouTube Shorts.
- **Angle** : « Ton dossier Téléchargements est ta comptabilité en retard. »

### Persona B : Julien, qui gère les papiers de la famille
- **Profil** : 41 ans, Mac ou PC portable familial. Impôts, assurances, écoles, factures d'énergie, scans de documents administratifs.
- **Douleur** : au moment de remplir un dossier (prêt, CAF, impôts), il cherche des PDF aux noms illisibles. Il a déjà essayé de ranger à la main et abandonné.
- **Où il est** : TikTok, Facebook, YouTube Shorts, forums pratiques.
- **Angle** : « Le jour où on te demande un justificatif de domicile, tu veux le trouver en dix secondes. »
- **Attention** : sa machine est peut-être sous Windows. La réponse honnête est « bientôt » (voir FAQ).

### Persona C : Inès, attentive à sa vie privée
- **Profil** : 29 ans, développeuse ou profession technique, utilise Linux ou macOS, méfiante envers les outils qui envoient ses documents dans le cloud.
- **Douleur** : elle voudrait ranger ses papiers par IA mais refuse d'envoyer ses fiches de paie à un serveur. Les outils libres demandent de la ligne de commande.
- **Où elle est** : Hacker News, Reddit (r/privacy, r/selfhosted, r/LocalLLaMA), Mastodon, newsletters tech.
- **Angle** : « Ne me crois pas sur parole : lis le code, coupe le réseau, regarde. »

**Priorité** : A et B pour le volume de ventes (francophone d'abord), C pour la crédibilité et le bouche-à-oreille technique.

---

## 3. Prix et argumentaire de valeur

### Structure
- **Voir le plan : gratuit.** Tu choisis un dossier, classeur l'analyse et te montre l'arbre proposé avec les nouveaux noms. Tu ne paies rien pour juger si le résultat est bon.
- **L'appliquer : payant.** Achat unique, sans abonnement, via Polar.sh (qui gère la TVA).
- **Tarif** : 5 € pour les premiers acheteurs [À CONFIRMER : quota], puis 15 à 19 € [À CONFIRMER : prix final].

### Argumentaire
1. **Tu payes après avoir vu le résultat.** Pas de pari : le plan est devant toi avant l'achat.
2. **Un achat, pas un loyer.** FileGenius (5 $/mois) et Renamer.ai (dès 9,95 $/mois) coûtent plus cher dès la première année. Vérifier les tarifs actuels avant publication.
3. **Pas de cloud à payer** : le traitement se fait sur ta machine, donc pas de crédits ni de quota.
4. **Face à Hazel (environ 42 $)** : Hazel exécute les règles que tu écris. classeur lit le contenu et propose le rangement. Ce sont deux outils complémentaires, pas des substituts exacts.
5. **Face aux projets libres** (LlamaFS, environ 5 000 étoiles ; Local-File-Organizer, environ 2 400 étoiles) : même idée locale, mais ils demandent de savoir installer et lancer un projet en ligne de commande. classeur est une application de bureau.

### Tarif de lancement
Le prix de 5 € a une raison réelle : les premiers acheteurs achètent un produit jeune et donnent des retours. Le dire tel quel, avec le quota, et retirer le tarif quand il est atteint. Pas de compte à rebours artificiel.

---

## 4. Calendrier de lancement (J-21 à J+30)

J0 = jour du lancement public [À CONFIRMER]. Les dates se déduisent une fois J0 fixé.

### Prérequis produit (à régler avant la bêta, par ordre de priorité)
| # | Prérequis | Échéance | Bloque |
|---|---|---|---|
| P1 | **Mode « vrais dossiers »** : aujourd'hui l'appli ne range que des dossiers de test (bacs à sable). | J-14 au plus tard | Bêta privée, lancement public, toute vidéo montrant des vrais fichiers |
| P2 | Interface de bureau finie sur le parcours complet (choisir, analyser, plan, appliquer, annuler) | J-14 | Vidéos de démonstration |
| P3 | Test de l'annulation sur de vrais dossiers, y compris interruption en cours de rangement | J-10 | Bêta |
| P4 | Vérification des exclusions : projets de code, pages web enregistrées, fichiers d'identifiants | J-10 | Bêta, message vie privée |
| P5 | Téléchargement des modèles (environ 3 Go) : écran de progression, reprise après coupure | J-10 | Bêta |
| P6 | Achat Polar.sh de bout en bout, clé ou activation, remboursement testé | J-7 | Lancement public |
| P7 | Page de vente, domaine, dépôt GitHub avec licence et README en français | J-7 | Lancement public |
| P8 | Binaire macOS signé et notarisé, paquet Linux vérifié | J-7 | Lancement public |
| P9 | Windows : **non requis pour J0**. Ne pas le promettre avant un test sur une vraie machine. | | |

**Règle de passage** : si P1 n'est pas terminé à J-14, la bêta et le lancement glissent. Ne pas lancer publiquement un outil qui ne range que des bacs à sable.

### Phase 1 : Préparation (J-21 à J-15)
| Jour | Action | Dépendance |
|---|---|---|
| J-21 | Valider le nom, le domaine, le dépôt (section 0) | |
| J-21 | Verrouiller le message et le prix de test | |
| J-20 | Premier teaser sur la chaîne vidéo : « mon dossier Téléchargements, avant » (sans nom du produit si pas fixé) | Aucune capture de vrais fichiers sensibles : utiliser des fichiers de démonstration |
| J-18 | Liste d'attente simple (courriel) sur une page minimale | Domaine |
| J-17 | Contacter 8 à 10 testeurs pour la bêta : abonnés de la chaîne, connaissances en profession indépendante, un ou deux profils techniques | |
| J-16 | Rédiger FAQ, page de vente, textes plateformes (section 6) | |
| J-15 | Premier jet des 3 vidéos (scripts section 7) | P2 |

### Phase 2 : Bêta privée (J-14 à J-4)
| Jour | Action | Dépendance |
|---|---|---|
| J-14 | **Point de contrôle P1/P2** : décision de continuer ou de repousser | P1, P2 |
| J-13 | Envoi de la bêta aux testeurs (courriel section 6.6), build avec vrais dossiers | P1, P3, P4, P5 |
| J-12 à J-6 | Suivi quotidien : retours, bugs, captures de plans, premiers avis | |
| J-10 | Collecter 3 à 5 retours citables avec accord écrit. Si les retours sont mitigés, on ne cite rien. | Accord des testeurs |
| J-8 | Tourner les vidéos finales avec le vrai produit | P2 |
| J-7 | Paiement, page de vente, README prêts | P6, P7, P8 |
| J-6 | Envoyer les dossiers de presse et messages aux créateurs (section 5) | Page prête, build stable |
| J-4 | Gel du build de lancement | |
| J-3 | Montage final des vidéos, programmation des posts | |
| J-2 | Courriel de prévenance à la liste d'attente : « c'est pour mardi » | Date confirmée |

### Phase 3 : Lancement public (J0 à J+3)
Un mardi ou un mercredi, [À CONFIRMER].
| Jour | Heure | Action |
|---|---|---|
| J0 | 08:00 | Page de vente en ligne, achat ouvert |
| J0 | 08:30 | Courriel à la liste d'attente |
| J0 | 09:00 | Vidéo verticale 30 s sur TikTok, Shorts, Reels, Facebook |
| J0 | 09:30 | Post LinkedIn |
| J0 | 10:00 | Show HN (en anglais). Rester disponible pour répondre pendant plusieurs heures. |
| J0 | 14:00 | Post Reddit (un seul subreddit ce jour-là, selon règles) |
| J0 | soir | Réponses aux commentaires partout |
| J+1 | | Product Hunt (en anglais), si la préparation est prête. Voir note section 5. |
| J+1 | | Indie Hackers |
| J+2 | | Vidéo de 60 s sur la page de vente et en épinglé sur la chaîne |
| J+3 | | Premier point de métriques (section 8) |

### Phase 4 : Relances (J+4 à J+30)
| Jour | Action |
|---|---|
| J+5 | Tutoriel 2 min publié sur YouTube, lien dans la page de vente |
| J+7 | Vidéo courte : « ce que les premiers testeurs ont rangé » (accord préalable, fichiers floutés) |
| J+7 | Relance presse ciblée à ceux qui n'ont pas répondu : un seul message court avec un fait nouveau |
| J+10 | Corrections de bugs publiées : le dire publiquement, en notes de version |
| J+12 | Post Reddit dans un second subreddit pertinent, si la règle le permet |
| J+14 | Vidéo : réponse à la question la plus posée (probablement Windows ou confiance) |
| J+14 | Fin du tarif de 5 € si le quota est atteint [À CONFIRMER] |
| J+17 | Courriel aux acheteurs : demander un avis, proposer un retour d'usage |
| J+21 | Article ou fil détaillant le fonctionnement local (ce qui est lu, ce qui reste sur la machine) |
| J+25 | Bilan public : chiffres honnêtes, ce qui change ensuite (anglais, Windows si testé) |
| J+30 | Revue des métriques et décision : continuer, ajuster le prix, ouvrir l'anglais |

---

## 5. Canaux

Principe commun : le créateur parle à la première personne, montre le produit réel, admet les limites. Un seul lien par message.

### 5.1 Chaîne vidéo existante (média possédé)
- **Plateformes** : TikTok, YouTube Shorts, Instagram, Page Facebook.
- **Format** : vidéos verticales courtes avec la chaîne de production déjà en place, une version longue pour YouTube.
- **Fréquence** : 3 vidéos par semaine pendant la phase de lancement (J-20 à J+14), puis 1 à 2 par semaine. Alterner : démonstration, question de confiance, avant/après, réponse aux commentaires.
- **Règle** : ne pas transformer toute la chaîne en publicité. Garder un contenu tech habituel entre deux vidéos produit.
- **Premier message (légende de la vidéo 30 s)** :
> J'ai laissé une IA ranger mon dossier Téléchargements. Elle tourne sur mon Mac, rien ne part sur Internet, et je vois tout le plan avant qu'un fichier bouge. Gratuit pour voir, payant seulement pour appliquer. Lien en bio.

### 5.2 LinkedIn
- **Format** : posts texte avec une capture du plan (sans fichiers réels sensibles). Cible : Camille.
- **Fréquence** : 1 post à J0, puis 1 par semaine (retour d'expérience, question).
- **Premier message** : voir section 6.4.
- **Ton** : récit d'une expérience concrète, pas de formule de « leader d'opinion ».

### 5.3 Reddit
Règle générale : lire la barre latérale de chaque subreddit avant de poster, déclarer que c'est ton projet, ne pas poster le même texte partout, répondre aux commentaires, et avoir un historique de participation sur le compte. Les règles ci-dessous sont à **vérifier** le jour du post.

| Subreddit | Langue | Approche |
|---|---|---|
| r/macapps | EN | Public naturel pour une appli Mac. Respecter les exigences de déclaration du développeur et de format de post qui y existent. Poster en anglais. |
| r/selfhosted | EN | Attention : outil de bureau, pas un service auto-hébergé. À poster seulement si les règles actuelles sur les nouveaux projets et sur les projets assistés par IA l'autorisent. Sinon s'abstenir. |
| r/LocalLLaMA | EN | Angle technique : Qwen3-4B et embeddings Qwen3 en usage réel sur Apple Silicon. Respecter la règle de modération sur l'autopromotion. |
| r/privacy | EN | Angle : fonctionnement local et code lisible. Souvent strict sur la promotion : demander aux modérateurs avant de poster en cas de doute. |
| r/france | FR | Autopromotion généralement très encadrée. Ne pas poster d'annonce. Participer d'abord, utiliser un fil d'entraide ou de projets s'il existe, ou ne pas y aller. |
| r/informatique, r/Quebec_tech ou équivalents francophones | FR | À identifier et à lire avant. Ne pas supposer de règles. |

- **Fréquence** : un post par subreddit, pas plus, espacés d'au moins 3 jours. Pas de relance du même post.
- **Premier message** : voir section 6.5.

### 5.4 Hacker News (Show HN)
- **Condition** : un Show HN doit pouvoir être essayé. Le plan gratuit le permet, et le mode « vrais dossiers » doit exister (P1). Pas de page d'attente ni de simple page de présentation.
- **Format** : titre sobre, lien direct vers la page ou le dépôt, un premier commentaire de l'auteur qui explique le fonctionnement.
- **Règles à respecter** : ne jamais demander de votes ni de commentaires à ses proches ou sur d'autres réseaux. La licence « source disponible » doit être nommée honnêtement.
- **Fréquence** : un seul envoi à J0. Pas de nouveau Show HN avant une version vraiment nouvelle.
- **Premier message** : section 6.2.

### 5.5 Product Hunt
- **Format** : fiche produit en anglais, 3 à 5 images ou un GIF du parcours, première réponse de l'auteur.
- **Fréquence** : un lancement, à J+1 ou plus tard (décaler d'un jour pour ne pas gérer Show HN et Product Hunt en même temps).
- **Attention** : à vérifier avant de publier : politique actuelle sur l'appel aux votes, et audience réelle de la plateforme pour un outil francophone. Peu d'espoir de volume, intérêt surtout en référencement et en preuve sociale.
- **Texte** : section 6.3.

### 5.6 Indie Hackers
- **Format** : post de présentation en anglais dans la communauté (démarche, prix, premiers chiffres réels, ce qui a surpris).
- **Fréquence** : un post au lancement, un bilan à J+30 avec les vrais chiffres.
- **Premier message** :
> I built a desktop app that sorts messy folders by reading what's inside the files, entirely on your machine. Viewing the plan is free, applying it is a one-time purchase (no subscription). Early price is €5 for the first buyers, then €15 to €19. It's a working prototype that is moving to real folders now. I'd like feedback on the pricing and on what you'd want the plan screen to show before you trust it.

### 5.7 Presse et newsletters tech francophones
Cibles à contacter (noms réels, contacts à vérifier) :
- **Korben** (blog et newsletter, rubrique outils et logiciels, sélection macOS) : angle « local, code visible, bidouille », fort fit avec le public.
- **MacG (MacGeneration)** et **iGeneration** : médias Apple, angle « appli Mac pour ranger ses fichiers, tout en local ». Vérifier qu'une application indépendante peut être proposée par courriel.
- **Numerama**, **Frandroid**, **Clubic**, **Journal du Geek**, **Les Numériques**, **01net** : généralistes tech. Angle plus large : « ranger ses papiers avec une IA qui ne sort pas de l'ordinateur ». Probabilité de reprise plus faible, un seul message à chacun.
- **Next (next.ink)** : lectorat attentif à la vie privée et à la technique. Un angle sur le fonctionnement local et la licence peut passer.
- **LinuxFr.org** et **Le Courrier du hacker** (newsletter hebdomadaire sur l'actualité du logiciel libre francophone) : attention, le produit n'est pas du logiciel libre. N'envoyer que si la présentation est honnête sur la licence et que la version Linux est solide.
- Listes de newsletters francophones à explorer pour trouver d'autres cibles : la liste de Telecom-Insiders (37 newsletters tech et télécom).
- **Fréquence** : un message à J-6 (accès anticipé avec un build), une relance unique à J+7 avec un fait nouveau.
- **Premier message (courriel presse, vouvoiement)** :
> Objet : Un logiciel de bureau qui range vos Téléchargements en lisant les fichiers, sans cloud
>
> Bonjour [Prénom],
>
> Je lance « classeur » [nom à confirmer], un logiciel qui range un dossier en désordre par le sens des fichiers : il lit les PDF (scans compris), les documents Office et les images, repère le type de document, la date et l'organisme, renomme (« 2025-03-14 Facture Électra Énergie.pdf ») et classe en dossiers.
>
> Trois points vérifiables : tout tourne en local (pas de compte, aucun fichier envoyé, hors ligne dès l'installation), le plan complet s'affiche avant tout déplacement avec un bouton pour annuler le dernier rangement, et le code source est lisible sur GitHub.
>
> Voir le plan est gratuit ; l'appliquer est un achat unique. macOS Apple Silicon et Linux sont vérifiés ; Windows n'est pas encore testé.
>
> Je peux vous envoyer une version de test et répondre à toute question technique.
>
> Cordialement,
> [Signature]

### 5.8 Créateurs YouTube tech francophones
- **Cibles à explorer** (à vérifier : ligne éditoriale actuelle et mode de contact) : Underscore_ (Micode), Cocadmin, Korben (aussi présent en vidéo), et des créateurs Mac ou productivité francophones à identifier par recherche directe sur YouTube.
- **Approche** : message court, accès gratuit à la version complète, aucune demande d'avis favorable, aucune rémunération sauf si le créateur l'exige (alors la mention « sponsorisé » est obligatoire et le budget est à décider).
- **Fréquence** : un message initial à J-6, une relance à J+7.
- **Premier message (tutoiement)** :
> Salut [Prénom], j'ai fait un logiciel qui range un dossier en désordre en lisant le contenu des fichiers : tout reste sur l'ordinateur, tu vois le plan avant que quoi que ce soit bouge, et un bouton annule le dernier rangement. Voir le plan est gratuit. Je te donne la version complète si tu veux l'essayer sur un vrai dossier, sans obligation de vidéo ni d'avis favorable. Une démo de 2 minutes est ici : [lien]. Si ça ne colle pas à ta chaîne, aucun souci.

---

## 6. Textes prêts à l'emploi

### 6.1 Page de vente (vouvoiement)

**Hero**
> **Vos Téléchargements, rangés par ce que contiennent vos fichiers**
>
> classeur lit vos PDF, documents Office et images, les renomme proprement et les range en dossiers. Sur votre ordinateur, sans compte, sans envoi dans le cloud.
>
> [Voir le plan de mon dossier : gratuit]

Sous le bouton : « Appliquer le rangement : achat unique, sans abonnement. »

**Le problème**
> Vous cherchez une facture et vous trouvez `Telechargement(7).pdf`, `scan0042.pdf`, `Document sans titre.docx`.
> Vous savez qu'il y a un devis quelque part, mais vous ne savez plus à quel client.
> Vous reportez le tri depuis des mois, car le faire à la main prend un après-midi.
> Les outils qui trient automatiquement demandent souvent d'envoyer vos documents sur un serveur, ou d'écrire des règles.

**Ce que fait classeur**
> classeur ouvre le dossier que vous choisissez et lit ce qu'il y a dedans : PDF (y compris les scans, par reconnaissance de texte), Word, Excel, PowerPoint, images. Il en tire le type de document, la date et le nom des organismes.
>
> Puis il propose un plan : de nouveaux noms (`2025-03-14 Facture Électra Énergie.pdf`) et des dossiers clairs (`Finances/Factures/Électra Énergie`, `Voyage à Lisbonne`, `Travail/Comptes rendus`). Rien ne bouge tant que vous n'avez pas cliqué sur « Appliquer ».

**Fonctions**
- **Lecture du contenu** : le tri se fait sur ce que dit le document, pas sur son nom.
- **Plan avant action** : l'arbre complet avec les nouveaux noms, visible avant tout déplacement.
- **Annulation** : un bouton annule le dernier rangement.
- **Projets protégés** : les projets de code et les pages web enregistrées restent où ils sont.
- **Identifiants intouchés** : codes de secours et clés ne sont jamais déplacés.
- **100 % local** : pas de compte, aucun fichier envoyé, fonctionne hors ligne dès l'installation.

**Comment ça marche**
1. **Choisissez un dossier** : Téléchargements, Documents, ou un autre.
2. **Regardez le plan** : l'analyse terminée, vous voyez l'arbre proposé et les nouveaux noms. C'est gratuit.
3. **Appliquez, ou annulez** : un clic pour ranger, un clic pour revenir en arrière sur le dernier rangement.

**Preuves** (à remplir avec de vrais éléments avant publication)
- Le code source est lisible sur GitHub [lien] : vous pouvez vérifier qu'aucune donnée ne sort de l'ordinateur.
- [Témoignage de bêta-testeur, avec accord et prénom] : à ajouter seulement s'il existe.
- [Aucun chiffre de précision tant qu'il n'est pas mesuré.]

**Prix**
> Voir le plan : gratuit.
> Appliquer : achat unique, sans abonnement. 5 € pour les premiers acheteurs [quota à confirmer], puis [15 à 19 €, à confirmer].
> Paiement par Polar.sh, qui gère la TVA.

**CTA de clôture**
> Essayez sur un vrai dossier. Si le plan ne vous convainc pas, vous n'avez rien payé.
> [Télécharger et voir le plan]

**FAQ**

*Mes documents sont-ils envoyés quelque part ?*
> Non. L'analyse se fait sur votre ordinateur : lecture du texte, reconnaissance de texte du système pour les scans, regroupement par similarité. Il n'y a ni compte ni envoi dans le cloud, et classeur fonctionne hors ligne dès l'installation. Le code source est lisible sur GitHub pour que vous puissiez le vérifier. Seuls le paiement (Polar.sh) et la vérification de la clé de licence passent par Internet : la clé, rien d'autre.

*Ça marche sous Windows ?*
> Pas encore. classeur est optimisé pour les Mac Apple Silicon, et la version Linux est vérifiée. Une version Windows est prévue, mais elle n'a pas encore été testée sur une vraie machine, donc nous ne la proposons pas aujourd'hui. Inscrivez-vous pour être prévenu(e) quand elle sera testée. [À CONFIRMER : formulaire]

*Et si je ne suis pas satisfait ?*
> [À CONFIRMER] Vous êtes remboursé sur simple demande dans les 14 jours suivant l'achat. De toute façon, le plan est gratuit : vous voyez le résultat avant de payer.

*Que deviennent mes fichiers ?*
> Ils sont renommés et déplacés dans des dossiers à l'intérieur du dossier que vous avez choisi. Le plan complet s'affiche avant. Après le rangement, le bouton « Annuler » remet en place le dernier rangement. Les projets de code et les pages web enregistrées ne sont pas touchés, et les fichiers d'identifiants (codes de secours, clés) non plus.

*Est-ce que l'IA se trompe ?*
> Oui, ça peut arriver : un document peu lisible ou ambigu peut être mal classé. C'est la raison d'être du plan affiché avant l'application, et du bouton d'annulation. Nous ne donnons pas de pourcentage de réussite, faute de mesure fiable à ce stade.

*Il faut combien de place et de temps ?*
> L'appli occupe environ 80 Mo et n'a rien à télécharger ensuite. Mesure réelle sur un Mac Apple Silicon : 31 documents fictifs (PDF, scans, Word, Excel, photos) analysés en 2,5 secondes. Compter plus longtemps pour des milliers de fichiers ou beaucoup de scans.

*Pourquoi payer, alors qu'il existe des outils libres ?*
> Des projets libres comme LlamaFS ou Local-File-Organizer font une chose proche et sont de bons outils si vous êtes à l'aise avec la ligne de commande. classeur est une application de bureau avec un plan visuel et un bouton d'annulation. Vous payez cette partie-là, une seule fois.

*Quelle licence pour le code ?*
> Source disponible : vous pouvez lire le code, mais ce n'est pas un logiciel libre. [Nom de la licence à confirmer.]

### 6.2 Post Show HN (anglais)

**Titre** :
`Show HN: classeur – Sort messy folders by reading what's inside the files, locally`

**Premier commentaire de l'auteur** :
> Hi HN. I built classeur because my Downloads folder was full of files named `scan0042.pdf` and `Download(7).pdf`, and I didn't want to upload my invoices and tax papers to a cloud service to fix it.
>
> It reads a folder (PDFs including scanned ones via OCR, Word, Excel, PowerPoint, images), extracts the document type, date and organization names, then proposes new names ("2025-03-14 Invoice Électra Énergie.pdf") and a folder tree (Finances/Factures/Électra Énergie, and so on). It shows the full plan before moving anything, and one button undoes the last run.
>
> How it works: small local models (Qwen3-4B for understanding, Qwen3 embeddings for grouping). No account, no network calls for analysis; it works offline once the models are downloaded (about 3 GB on first launch). It skips code projects and saved web pages, and never touches credential files such as recovery codes and keys.
>
> What's honest to say: it's a working prototype with a desktop UI that is still being finished. It's tuned for Apple Silicon Macs and verified on Linux. Windows is planned but not tested on a real machine yet, so I'm not claiming it. The interface is in French first, English to follow.
>
> Business model: viewing the plan is free, applying it is paid (one-time, no subscription). The source is readable on GitHub under the Functional Source License (each release becomes Apache 2.0 after two years), so you can check that your files never leave the machine. It is not open source and I don't want to imply it is.
>
> I'd like to hear where the plan is wrong on your real folders, and what you'd need to see before trusting it to move files.

### 6.3 Description Product Hunt (anglais)

**Nom** : classeur [name to be confirmed]

**Tagline (60 caractères max)** : `Sort messy folders by what's inside, fully offline`

**Description** :
> classeur tidies a messy folder (Downloads, Documents) by reading what's inside your files. It reads PDFs, including scans via OCR, Word, Excel and PowerPoint files, and images, then picks up the document type, date and organization names. It renames files cleanly ("2025-03-14 Invoice Électra Énergie.pdf") and groups them into clear folders.
>
> Everything runs on your computer: no account, nothing sent to the cloud, and it works offline once the models are downloaded (about 3 GB on first launch). You see the full plan before any file moves, and one button undoes the last run. Code projects and saved web pages are left alone; credential files are never touched.
>
> Optimized for Apple Silicon Macs, verified on Linux. Windows is planned, not yet tested.
>
> Viewing the plan is free. Applying it is a one-time purchase, no subscription. The source is readable on GitHub (Functional Source License, Apache 2.0 after two years).

**Premier commentaire du maker** :
> Hi, I'm the maker. I built this after wishing I could sort my own invoices and tax papers without uploading them anywhere. It's an early product: the interface is French first and English is coming. I'd love to know which folders you'd try it on and what the plan screen should tell you before you click Apply.

### 6.4 Post LinkedIn (tutoiement, voir règle ci-dessous)

> Mon dossier Téléchargements contenait 1 400 fichiers. [À REMPLACER par ton vrai chiffre.]
>
> Des `scan0042.pdf`, des `Facture(3).pdf`, des devis sans nom de client. Chaque fin de trimestre, je perdais une demi-journée à retrouver les pièces.
>
> J'ai fait un logiciel pour ça : il lit le contenu des fichiers (PDF scannés compris, Word, Excel, PowerPoint, images), repère le type de document, la date, l'organisme, et propose un rangement. Un fichier devient `2025-03-14 Facture Électra Énergie.pdf` dans `Finances/Factures/Électra Énergie`.
>
> Trois choses qui m'importaient :
> 1. Tout tourne sur l'ordinateur. Pas de compte, rien n'est envoyé.
> 2. Je vois le plan complet avant que le moindre fichier bouge.
> 3. Un bouton annule le dernier rangement.
>
> Voir le plan est gratuit, l'appliquer coûte un achat unique, sans abonnement. Le code est lisible sur GitHub pour vérifier ce qui reste en local.
>
> C'est jeune : macOS Apple Silicon et Linux aujourd'hui, Windows pas encore testé.
>
> Essaie sur un vrai dossier et dis-moi où le plan se trompe : [lien]

*Note sur le tutoiement* : le brief demande le tutoiement sur les réseaux, donc ce post tutoie. Si Camille (persona A) s'y sent moins à l'aise, tester une version au vouvoiement sur LinkedIn uniquement.

### 6.5 Post Reddit (version r/macapps, anglais, à adapter à chaque subreddit)

**Titre** : `I made a Mac app that sorts messy folders by reading file contents, all on-device (dev here)`

**Corps** :
> I'm the developer. My Downloads folder was a pile of `scan0042.pdf`-type files and I didn't want to upload tax papers and invoices anywhere to fix it.
>
> What it does: it reads PDFs (including scanned ones via OCR), Word, Excel, PowerPoint and images, extracts document type, date and organization names, then proposes clean names and a folder tree. Example: `2025-03-14 Facture Électra Énergie.pdf` goes into `Finances/Factures/Électra Énergie`.
>
> The parts I care about: it runs locally with small models (Qwen3-4B and Qwen3 embeddings), no account, no network use for analysis. It shows the whole plan before moving anything, and there's an undo for the last run. It leaves code projects and saved web pages alone and never touches credential files.
>
> Honest status: working prototype, UI being finished, Apple Silicon optimized, Linux verified, Windows not tested. Interface is in French first.
>
> Pricing: viewing the plan is free. Applying it is a one-time purchase with no subscription. Source is readable on GitHub (source-available, not open source).
>
> I'd appreciate feedback on where the plan gets things wrong. Link in comments / as the rules require.

Version francophone (si un subreddit francophone l'autorise, tutoiement) :
> Je suis le développeur. J'ai fait un logiciel qui range un dossier en désordre en lisant le contenu des fichiers (PDF scannés, Word, Excel, PowerPoint, images). Tout reste sur l'ordinateur, tu vois le plan avant que quoi que ce soit bouge, et un bouton annule le dernier rangement. Voir le plan est gratuit. Je cherche des retours sur les cas où le plan se trompe.

### 6.6 Courriel de bêta (tutoiement)

**Objet** : Ton dossier Téléchargements, rangé sur ton propre ordi (bêta)
**Objet B (variante)** : Tu veux tester un logiciel qui range tes fichiers sans rien envoyer ?
**Aperçu** : Accès à la bêta, et ce que j'attends de toi.

> Salut [Prénom],
>
> Tu as accepté de tester classeur [nom à confirmer], merci. Voici ce que tu reçois et ce que j'attends.
>
> **Le logiciel** : il range un dossier en désordre en lisant le contenu des fichiers (PDF scannés, Word, Excel, PowerPoint, images). Il renomme et classe. Tout tourne sur ton ordinateur.
>
> **Pour démarrer** : télécharge la bêta ici : [lien]. L'appli pèse environ 80 Mo et marche hors ligne dès l'installation.
>
> **Comment tester** : choisis un dossier, regarde le plan proposé, puis applique. Si ça ne te convient pas, le bouton « Annuler » remet en place le dernier rangement. Commence par un dossier dont tu as une copie.
>
> **Ce que je ne promets pas** : c'est une version de test. Sur Mac Apple Silicon et Linux, ça tourne ; sur Windows, je ne l'ai pas testé. Des erreurs de classement sont possibles.
>
> **Ce que je te demande**, en 10 minutes :
> 1. Un fichier mal nommé ou mal rangé (une capture, sans données sensibles).
> 2. Ce que tu aurais voulu voir sur l'écran du plan avant de cliquer sur « Appliquer ».
> 3. Si tu l'achèterais, et à quel prix tu hésiterais.
>
> Réponds simplement à ce courriel.
>
> [Prénom du créateur]

---

## 7. Scripts vidéo de démonstration

Parcours montré dans les trois vidéos : **choisir un dossier, analyse, arbre proposé avec nouveaux noms, « Appliquer », « Annuler »**. Toutes les captures se font avec le vrai produit sur des dossiers de démonstration (fichiers fictifs, aucun document personnel ni nom réel visible). Elles ne peuvent être tournées qu'après P1/P2 si elles montrent de vrais dossiers.

### 7.1 Vidéo verticale 30 s (réseaux)

| Temps | Plan | Texte à l'écran | Voix off |
|---|---|---|---|
| 0-3 s | Gros plan sur un dossier Téléchargements : liste interminable de `scan0042.pdf`, `Facture(3).pdf` | « 1 400 fichiers. Aucun nom utile. » | « Voilà mon dossier Téléchargements. Bon courage pour retrouver une facture. » |
| 3-8 s | Choix du dossier dans l'appli | « 1. Je choisis le dossier » | « Je pointe classeur dessus. Il lit le contenu des fichiers, pas leurs noms. » |
| 8-14 s | Écran d'analyse, avancement | « Tout reste sur le Mac. » | « Ça tourne sur mon ordinateur. Rien n'est envoyé sur Internet. » |
| 14-21 s | Arbre proposé, zoom sur `2025-03-14 Facture Électra Énergie.pdf` dans `Finances/Factures/Électra Énergie` | « Le plan, avant tout déplacement » | « Et voilà le plan. Nouveaux noms, dossiers clairs. Rien n'a bougé pour l'instant. » |
| 21-26 s | Clic sur « Appliquer », puis Finder rangé | « 2. J'applique » | « Si ça me va, j'applique. » |
| 26-30 s | Clic sur « Annuler », retour du désordre, puis écran final avec lien | « Voir le plan : gratuit. Lien en bio. » | « Et si ça ne me va pas, j'annule. Voir le plan est gratuit, appliquer est payant, une seule fois. » |

**Direction visuelle** : capture d'écran nette, zoom sur les noms de fichiers, coupes rapides, sous-titres incrustés grands. Pas de musique tapageuse. Version sans son lisible grâce aux textes.

### 7.2 Vidéo 60 s (page de vente)

| Temps | Plan | Texte à l'écran | Voix off (vouvoiement, car vidéo de la page de vente) |
|---|---|---|---|
| 0-6 s | Dossier Documents en désordre, curseur qui cherche | « Où est la facture d'électricité ? » | « Vous cherchez un justificatif. Vous avez `scan0042.pdf`, `Document(2).docx`, et plus d'idées. » |
| 6-14 s | Fenêtre classeur, choix du dossier | « Étape 1 : choisir un dossier » | « classeur range un dossier par le sens des fichiers. Vous choisissez celui que vous voulez, par exemple Documents. » |
| 14-24 s | Analyse : lecture de PDF scanné (zoom sur l'OCR), Word, tableur | « Il lit PDF, scans, Word, Excel, PowerPoint, images » | « Il lit les PDF, même scannés, les documents Office et les images, et en tire le type de document, la date et l'organisme. » |
| 24-36 s | L'arbre proposé, survol de plusieurs branches : `Finances/Factures/Électra Énergie`, `Voyage à Lisbonne`, `Travail/Comptes rendus` | « Étape 2 : le plan, avant tout déplacement » | « Il vous montre le plan complet avec les nouveaux noms. Voir ce plan est gratuit. Rien n'a bougé. » |
| 36-44 s | Mention des protections : un projet de code et une page web enregistrée laissés en place | « Projets de code et pages web : laissés en place. Identifiants : jamais touchés. » | « Les projets de code et les pages web enregistrées restent où ils sont. Les fichiers d'identifiants, comme les codes de secours, ne sont jamais touchés. » |
| 44-52 s | Clic sur « Appliquer », Finder rangé, puis clic sur « Annuler » | « Étape 3 : Appliquer. Ou annuler. » | « Vous appliquez. Et si le résultat ne vous convient pas, un bouton annule le dernier rangement. » |
| 52-60 s | Mode hors ligne (Wi-Fi coupé), puis écran de prix | « Local. Sans compte. Achat unique. » | « Tout se passe sur votre ordinateur, même sans connexion. Appliquer est un achat unique, sans abonnement. Essayez d'abord le plan. » |

**Direction visuelle** : captures calmes, curseur bien visible, coupes plus lentes que pour le format court. Intégrée en haut de la page de vente, sous-titrée, sans lecture automatique du son.

### 7.3 Tutoriel 2 min (YouTube, tutoiement)

| Temps | Plan | Texte à l'écran | Voix off |
|---|---|---|---|
| 0:00-0:12 | Visage du créateur (ou écran seul) puis dossier désordonné | « Ranger un dossier en désordre, sans cloud » | « Salut. Je te montre comment classeur range un dossier en lisant ce qu'il y a dedans. Tout se passe sur ton ordinateur. » |
| 0:12-0:30 | Installation et premier lancement | « 80 Mo, rien à télécharger ensuite » | « On l'installe comme n'importe quelle appli, et il marche hors ligne tout de suite. » |
| 0:30-0:50 | Choix du dossier (sélecteur macOS) | « 1. Choisir un dossier » | « Je choisis le dossier. Conseil : pour un premier essai, prends un dossier dont tu as une copie. » |
| 0:50-1:10 | Écran d'analyse | « 2. Analyse » | « L'analyse lit les PDF, les scans avec reconnaissance de texte, les documents Office et les images. Ça prend un peu de temps selon ta machine. » |
| 1:10-1:35 | Arbre proposé, clic sur un fichier pour voir son nouveau nom | « 3. Le plan, avec les nouveaux noms » | « Voici le plan. Chaque fichier a un nouveau nom : la date, le type, l'organisme. Et un dossier de destination. Tu peux tout regarder avant que quoi que ce soit bouge. » |
| 1:35-1:48 | Zoom sur le point faible : un fichier mal classé | « Il peut se tromper. C'est pour ça qu'on regarde. » | « Il peut se tromper. Si un fichier te semble mal rangé, tu le vois ici. » |
| 1:48-2:00 | Clic sur « Appliquer », ouverture du Finder, puis clic sur « Annuler » et retour à l'état initial, écran de prix | « 4. Appliquer, ou annuler. Voir le plan : gratuit. » | « Si ça te va, tu cliques sur Appliquer. Sinon, Annuler remet en place le dernier rangement. Voir le plan est gratuit, appliquer est un achat unique. Le lien est en description. » |

**Direction visuelle** : écran d'abord, visage en incrustation. Chapitres YouTube. Description avec liens, licence, limites (Windows non testé).

**Contrôle avant tournage** : les trois vidéos ne doivent montrer que ce que fait le produit au moment du tournage. Si « Annuler » ne remet pas tout à l'identique dans un cas, ne pas le montrer comme parfait.

---

## 8. Indicateurs, objectifs et budget

### Indicateurs
| Indicateur | Mesure | Où |
|---|---|---|
| Visites de la page de vente | Visiteurs uniques par source | Outil d'analyse respectueux de la vie privée (cohérent avec le message ; à choisir) |
| Téléchargements de l'appli | Nombre | Page de téléchargement / GitHub |
| Plans générés | Nombre d'utilisateurs qui voient un plan | À mesurer **sans télémétrie cachée** : incompatible avec le message « rien ne sort ». Alternative : compter via un questionnaire dans le courriel ou un compteur à activation volontaire (opt-in), à décider. |
| Conversion plan vers achat | Achats / utilisateurs ayant vu un plan | Polar.sh et estimation |
| Taux de remboursement | Remboursements / achats | Polar.sh |
| Sources de trafic | Chaîne, LinkedIn, Reddit, HN, presse | Liens avec paramètres |
| Retours qualitatifs | Cas où le plan se trompe | Courriel, GitHub issues |

**Point de cohérence** : mesurer sans trahir « aucun envoi ». Toute télémétrie doit être absente ou strictement volontaire, et décrite dans la FAQ.

### Objectifs à 30 jours (hypothèses prudentes, à réajuster après la bêta)
Ces chiffres sont des hypothèses de travail, pas des prévisions : l'audience de la chaîne n'est pas connue ici.

| Indicateur | Objectif bas | Objectif visé |
|---|---|---|
| Visites page de vente | 1 500 | 4 000 |
| Téléchargements | 250 | 700 |
| Utilisateurs ayant vu un plan | 150 | 450 |
| Conversion plan vers achat | 4 % | 8 % |
| Achats | 6 | 36 |
| Remboursements | moins de 15 % des achats | moins de 8 % |
| Étoiles GitHub | 100 | 400 |
| Inscrits liste d'attente (Windows, anglais) | 80 | 300 |

- **Lecture honnête** : un résultat dans la fourchette basse n'est pas un échec pour un premier produit de niche, mais il signale qu'il faut revoir l'accroche ou le chemin de téléchargement. Un taux de remboursement élevé signale un problème de produit, pas de communication.
- **Revenu** : avec une base de 5 € pour les premiers acheteurs, le revenu des 30 premiers jours sera faible. L'objectif de ces 30 jours est d'apprendre (conversion, retours), pas de rentabiliser.

### Budget
| Poste | Montant | Statut |
|---|---|---|
| Production vidéo, rédaction, publication | 0 € (temps du créateur, chaîne existante) | Prioritaire |
| Domaine | environ 10 à 15 € par an | Nécessaire |
| Polar.sh | frais prélevés sur les ventes, à vérifier | Nécessaire |
| Signature et notarisation macOS (compte développeur Apple) | environ 99 $ par an | Nécessaire pour distribuer sans avertissement bloquant |
| Outil d'analyse web respectueux de la vie privée | 0 à 10 € par mois | Optionnel |
| **Enveloppe optionnelle** : essai de publicité (Reddit, YouTube ou Meta) | 100 à 200 € maximum, après J+14 | Seulement si la conversion de base est connue et correcte |
| Rémunération de créateurs | 0 € par défaut | À décider au cas par cas, avec mention de partenariat |

**Règle** : on ne dépense en publicité qu'après avoir mesuré qu'une visite sur dix vers l'essai et un plan sur vingt vers l'achat ne s'effondrent pas. Sinon on corrige le produit ou la page.

---

## 9. Risques et réponses

### Risque 1 : la confiance (« une IA lit mes papiers ? »)
- **Peur réelle** : fiches de paie, impôts, documents d'identité. Une seule erreur de rangement ou une fuite supposée peut ruiner la réputation.
- **Réponses** :
  - Dire la vérité technique : modèles locaux, pas de compte, pas d'envoi, hors ligne dès l'installation ; seule la clé de licence est vérifiée en ligne.
  - Proposer la preuve : code source lisible sur GitHub. Suggérer un test simple dans le tutoriel : couper le Wi-Fi et lancer l'analyse.
  - Plan visible avant action, annulation du dernier rangement, exclusion des projets de code, des pages web et des identifiants.
  - Conseiller de tester d'abord sur un dossier copié.
  - Ne pas surpromettre : dire que le classement peut se tromper.
- **Garde-fou** : avant J0, faire relire le fonctionnement par une personne technique extérieure (ou un test réseau documenté) pour confirmer qu'aucun appel sortant n'a lieu pendant l'analyse. Ne pas publier « rien ne sort » sans cette vérification.

### Risque 2 : la comparaison avec les outils gratuits
- **Alternatives** : LlamaFS, Local-File-Organizer (gratuits, techniques), règles manuelles avec Hazel, ou tri à la main.
- **Réponse** : ne pas les dénigrer. Dire où classeur est différent : application de bureau, plan visuel, annulation, exclusions de sécurité, achat unique modéré. Pour les personnes à l'aise avec la ligne de commande, reconnaître que les outils libres suffisent peut-être. Le public visé est celui qui ne veut pas installer de dépendances.
- **Face aux outils payants** : FileGenius, Renamer.ai, Sortio, File Vortex. Le prix en achat unique et le fonctionnement local sont les points forts, à vérifier concurrent par concurrent avant de comparer publiquement.

### Risque 3 : Apple ou Microsoft intègrent le tri dans le système
- **Probabilité** : réelle à moyen terme, avec les fonctions d'intelligence intégrée des systèmes.
- **Réponses** :
  - Rester modeste : l'objectif est un outil de niche rentable à petite échelle, pas un marché de masse.
  - Garder des différences durables : fonctionnement transparent et vérifiable, achat unique, sortie de nommage et de dossiers configurable, Linux.
  - Ne pas construire de dépendance : prix d'achat unique, coûts de fonctionnement quasi nuls.
  - Si cela arrive : communiquer sur ce qui reste différent (contrôle, plan visible, code lisible), pas sur une guerre de fonctions.

### Autres risques
| Risque | Réponse |
|---|---|
| Un fichier est mal rangé ou perdu après « Appliquer » | Test poussé de l'annulation avant J0 (P3). Message d'excuse et correctif publiés vite. Conseiller la copie préalable. |
| Annulation qui ne couvre pas tous les cas | Dire « annule le dernier rangement », jamais plus. |
| Lancement avant que le mode « vrais dossiers » soit prêt | Règle de passage en J-14. On repousse. |
| Windows attendu par une large partie du public francophone | FAQ claire, liste d'attente, ne pas promettre de date. |
| Nom « classeur » trop générique ou déjà pris | Contrôle en section 0 avant J-21. |
| Confusion « source disponible » et « open source » | Toujours écrire « code source lisible » ; ne jamais écrire « open source ». |
| Taux de remboursement élevé | Les analyser comme des retours produit. |
| Burnout du créateur sur un lancement multi-canal | Limiter à un grand canal par jour au lancement. Ne pas ouvrir deux plateformes anglophones le même jour. |
| ~~Modèles de 3 Go : abandon au téléchargement~~ | Sans objet pour l'appli installable (moteur léger, environ 80 Mo). |

---

## Annexe : liste de contrôle avant publication
- [ ] Nom, domaine et dépôt confirmés
- [ ] Mode « vrais dossiers » opérationnel (P1)
- [ ] Test réseau : aucun appel sortant pendant l'analyse
- [ ] Annulation testée sur de vrais dossiers
- [ ] Polar.sh : achat, TVA, remboursement testés
- [ ] Prix, quota, politique de remboursement fixés
- [ ] Licence nommée correctement sur GitHub et la page de vente
- [ ] Aucune mention de Windows comme disponible
- [ ] Aucune donnée personnelle visible dans les vidéos et captures
- [ ] Règles de chaque subreddit relues le jour du post
- [ ] Les affirmations de la page de vente, des publicités et des posts sont identiques
