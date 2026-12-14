# Vendre classeur et recevoir l'argent sur ton compte

L'appli est prête à vendre : elle sait activer une clé de licence, la refuser, la retirer
si elle est remboursée, et elle reste utilisable hors ligne. Il manque seulement ton compte
de vendeur. Ces étapes sont à faire **par toi** : elles demandent ton identité et ton IBAN,
que je ne saisis jamais à ta place. Compte environ 30 minutes.

## Pourquoi Polar

[Polar.sh](https://polar.sh) est « marchand officiel » (*merchant of record*) : c'est lui qui
vend juridiquement, encaisse, applique et reverse la TVA de chaque pays de l'UE, émet les
factures et gère les remboursements. Il délivre aussi les clés de licence que l'appli vérifie,
puis il te verse l'argent sur ton compte bancaire via Stripe.

Frais relevés en décembre 2026 : environ 5 % + 0,50 $ par vente, plus 1,5 % pour une carte hors
États-Unis, plus environ 0,25 % + 0,25 $ par virement vers ta banque. **Vérifie la grille à jour
sur polar.sh avant de fixer le prix.** Exemple : sur une licence payée 9 € TTC avec une carte
européenne, il te reste environ 6,40 € une fois la TVA (20 %) et les frais retirés.

## 1. Créer le compte et l'organisation

1. Crée un compte sur polar.sh, avec ton e-mail ou ton compte GitHub.
2. Crée une organisation, par exemple « classeur ».

## 2. Brancher ton compte bancaire (c'est ce qui fait arriver l'argent)

1. Dans l'organisation : **Finance → Payouts**, puis connecte un compte Stripe (Stripe Connect
   Express). Pays : France.
2. Stripe te demande ton identité et ton **IBAN**. Saisis-les toi-même sur la page de Stripe.
3. Les ventes s'accumulent sur ton solde Polar, puis tu déclenches un virement vers ton compte,
   ou tu laisses les virements automatiques.

**Statut à vérifier.** Pour vendre régulièrement en France, il te faut un statut déclaré
(une micro-entreprise suffit en général). Polar s'occupe de la TVA sur les ventes, mais tu
déclares tes revenus. À vérifier avec l'URSSAF ou un comptable.

## 3. Créer le produit

1. **Products → New product** : « classeur, licence à vie », **paiement unique** (pas
   d'abonnement), prix en euros.
2. Prix décidé le 14/12/2026 : **9 € TTC au lancement**, puis **19 €**. Vérifie si Polar
   ajoute la TVA au prix ou l'inclut : le client doit payer 9 € TTC, comme l'annonce le site.
3. Ajoute l'avantage (*benefit*) **License Keys** au produit :
   - préfixe : `CLSR` ;
   - limite d'activations : **2** (deux ordinateurs par clé ; « Libérer cet ordinateur », dans
     l'appli, rend une place) ;
   - pas de date d'expiration.
4. Copie le **lien de paiement** du produit (*Checkout link*).

## 4. Me donner deux valeurs (aucune n'est secrète)

| Valeur | Où la trouver | Où elle va |
|---|---|---|
| Identifiant de l'organisation | Settings → General (Identifiers), une suite comme `1dbfc517-…` | `ORGANIZATION_ID` dans `src/classeur/app/licence.py` |
| Lien de paiement | Le produit → Checkout link | `CHECKOUT_URL` dans `src/classeur/app/service.py` |

Les deux sont publiques par nature (le lien de paiement est fait pour être partagé). Avec ces deux
valeurs, l'appli passe du mode démonstration au mode vente :

- la clé de démonstration `CLSR-DEMO-2026` ne marche plus ;
- le bouton **Acheter** ouvre ta page de paiement ;
- une clé achetée s'active une fois en ligne, puis l'appli marche hors ligne.

## 5. Tester sans argent réel d'abord (bac à sable Polar)

Polar a un environnement de test, avec ses propres comptes et ses cartes factices.

1. Crée la même organisation et le même produit sur **sandbox.polar.sh**.
2. Lance l'appli en mode test (dans le dossier du projet) :

   ```bash
   CLASSEUR_POLAR_SANDBOX=1 CLASSEUR_POLAR_ORG=<id de l'organisation de test> CLASSEUR_CHECKOUT_URL=<lien de paiement de test> uv run classeur-app
   ```

3. Clique sur **Acheter**, paie avec la carte de test `4242 4242 4242 4242` (date future, code
   quelconque), puis colle la clé reçue par e-mail : le badge passe à « Licence activée ».
4. Révoque la clé dans le tableau de bord de test. L'appli ne revérifie qu'une fois par mois :
   pour le voir tout de suite, mets une date vieille de plus d'un mois dans `checked_at`, dans
   `licence.json` du dossier de l'appli, puis relance-la : la licence disparaît.

Quand tout marche, mets les valeurs de production (étape 4) et publie une version
(`git tag v0.1.0`, voir le README).

## Ce que l'appli envoie à Polar, et rien d'autre

- **À l'activation** : la clé, l'identifiant de ton organisation, l'étiquette
  « classeur sur Darwin » (ou Windows, Linux) et une empreinte de l'ordinateur : un SHA-256
  salé de son identifiant système. Elle ne révèle pas cet identifiant mais reste la même pour
  cet ordinateur : c'est un pseudonyme, pas de l'anonymat. Pas de nom d'ordinateur. L'empreinte lie la clé à cet ordinateur : copier le fichier de licence chez
  quelqu'un d'autre ne sert à rien.
- **Au plus une fois par mois**, au démarrage et en arrière-plan : la clé, l'identifiant
  d'activation et la même empreinte, pour retirer une clé remboursée ou révoquée. Hors ligne,
  l'appli garde la licence et reste utilisable.
- **« Libérer cet ordinateur »** : la clé et l'identifiant d'activation, pour rendre la place.
- **Jamais** : un nom de fichier, un chemin, un contenu de document.

À mettre dans la **description du produit** (page de paiement), pour que le client le sache
avant d'acheter : « Licence à vie, jusqu'à 2 ordinateurs. Avec l'agent classeur, un petit
modèle d'IA qui tourne sur ton ordinateur (530 Mo à télécharger une fois). »

## Remboursements

Polar rembourse depuis son tableau de bord, et une clé remboursée peut être révoquée. L'appli
retire la licence à sa revérification suivante (au plus un mois plus tard), si elle est en ligne.
