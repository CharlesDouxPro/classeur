# Mettre classeur en vente : la liste du lancement

Décidé le 14/12/2026 : domaine **getclasseur.com**, site sur **GitHub Pages** (0 €, rien à
maintenir), licence à **9 € TTC au lancement, puis 19 €**, et tout s'ouvre le même jour :
site, version téléchargeable et achat. Pas de page « bientôt » avant.

Le site est prêt dans `site/`. Pour le voir sur ton Mac :

```bash
python3 -m http.server 8642 --bind 127.0.0.1 --directory site
```

puis ouvre http://127.0.0.1:8642.

## 1. Ce que toi seul peux faire

1. **Acheter getclasseur.com** chez un registraire (environ 10 à 15 € par an). Prends le
   masquage de tes coordonnées dans l'annuaire WHOIS (souvent gratuit) et, si le registraire le
   propose, un renvoi gratuit de **contact@getclasseur.com** vers ta boîte : c'est l'adresse à
   afficher sur le site, plutôt que ton e-mail personnel.
2. **Polar** : suis [vendre-avec-polar.md](vendre-avec-polar.md) (compte, Stripe, IBAN, produit à
   9 € TTC, clés de licence). Donne-moi ensuite l'identifiant d'organisation et le lien de paiement.
3. **Mentions légales**, obligatoires pour vendre en ligne en France : donne-moi ton numéro SIRET,
   une adresse postale (une domiciliation convient si tu ne veux pas afficher la tienne) et
   l'adresse e-mail de contact.
4. **Vérifier le domaine sur GitHub**, pour que personne d'autre ne puisse l'utiliser :
   github.com/settings/pages (compte CharlesDouxPro) → *Add a domain* → `getclasseur.com`, puis
   ajoute chez ton registraire l'enregistrement TXT que GitHub affiche.
5. **Pointer le domaine vers GitHub Pages**, dans la zone DNS du registraire :

   | Type | Nom | Valeur |
   |---|---|---|
   | A | `@` | `185.199.108.153` |
   | A | `@` | `185.199.109.153` |
   | A | `@` | `185.199.110.153` |
   | A | `@` | `185.199.111.153` |
   | AAAA | `@` | `2606:50c0:8000::153` |
   | AAAA | `@` | `2606:50c0:8001::153` |
   | AAAA | `@` | `2606:50c0:8002::153` |
   | AAAA | `@` | `2606:50c0:8003::153` |
   | CNAME | `www` | `charlesdouxpro.github.io` |

   Supprime les enregistrements A ou CNAME « parking » que le registraire a mis par défaut.

## 2. Ce que Claude fait ensuite, avec ton accord à chaque publication

1. Inscrire l'identifiant Polar (`ORGANIZATION_ID`, `src/classeur/app/licence.py`) et le lien de
   paiement (`CHECKOUT_URL`, `src/classeur/app/service.py` ; `checkoutUrl`, `site/site.js`).
   La clé de démonstration cesse alors de marcher.
2. Compléter `site/mentions-legales.html` (les champs surlignés « à compléter »).
3. Retourner les vidéos de démonstration : l'actuelle montre le message « Prototype : la vente
   n'est pas encore ouverte ». Puis refaire l'affiche de la vidéo et l'image de partage.
4. Faire un achat test dans le bac à sable de Polar, puis l'activer dans l'appli.
5. Publier la version : `git tag v0.1.0`, la CI construit les quatre installeurs dans un
   brouillon de version, que tu publies sur GitHub.
6. Mettre le site en ligne : Settings → Pages → Source « GitHub Actions », domaine
   `getclasseur.com`, « Enforce HTTPS » dès que le certificat est prêt (quelques minutes à une
   heure). Puis créer la variable du dépôt `SITE_LIVE` = `true` : sans elle, le workflow
   `.github/workflows/site.yml` ne publie rien. Ensuite, il publie `site/` à chaque changement.
7. Vérifier en vrai : le site sur ordinateur et téléphone, les boutons de téléchargement (ils
   trouvent seuls la dernière version publiée), un achat réel à 9 €, puis son remboursement.

## 3. Après l'ouverture

- **Passage à 19 €** : change le prix du produit dans Polar, puis dis-le à Claude, qui met à jour
  les deux mentions du site (`site/index.html`, en haut et dans « Prix »).
- **Nouvelle version** : un nouveau tag `v…` suffit ; le site propose automatiquement les
  nouveaux installeurs.
