# Pronos du jour

Page perso qui affiche chaque jour les matchs du jour et du lendemain (football + grands tournois de tennis), avec le **meilleur coup**, les value bets et la mise conseillée selon ta bankroll.

Un robot (GitHub Actions) tourne tout seul vers 8h et 16h. Il récupère les cotes de nombreux bookmakers (The Odds API) et les stats (API-Football : forme, prédictions, absents), puis met à jour `docs/data.json`. La page (`docs/index.html`) fait les calculs sur ton téléphone.

## Installation (une seule fois)

1. **Clés API gratuites**
   - https://the-odds-api.com : plan gratuit « Starter », la clé arrive par e-mail.
   - https://dashboard.api-football.com : inscription gratuite, la clé est dans *Account → My Access*.
2. **Ajouter les clés au dépôt** : *Settings → Secrets and variables → Actions → New repository secret*
   - `API_FOOTBALL_KEY` = ta clé API-Football (obligatoire : matchs, stats et cotes de football)
   - `ODDS_API_KEY` = ta clé The Odds API (facultatif : plus de bookmakers et le tennis)
3. **Activer la page** : *Settings → Pages → Source : Deploy from a branch → Branch `main`, dossier `/docs` → Save*.
   L'adresse s'affiche en haut de cette page au bout d'une minute (`https://<ton-pseudo>.github.io/pronos-du-jour/`).
4. **Premier lancement** : onglet *Actions → Mise à jour des matchs → Run workflow*.
5. Sur ton téléphone, ouvre l'adresse de la page puis *Partager → Sur l'écran d'accueil* pour l'avoir comme une appli.

## Réglages (facultatifs)

Dans *Settings → Secrets and variables → Actions → Variables* :
- `ODDS_MARKETS` = `h2h,totals` pour ajouter les paris plus/moins de 2,5 buts (double la consommation de crédits : plan payant conseillé).
- `ODDS_REGIONS` = `eu` (par défaut) ; ajouter `,uk` donne plus de bookmakers pour la cote juste (double aussi les crédits).

Les championnats suivis sont dans `scripts/update.py` (liste `LEAGUES`).

## Quotas

- The Odds API gratuit : 500 crédits/mois, environ 10 par mise à jour. Le robot saute la mise à jour de l'après-midi quand le quota du mois est serré.
- API-Football gratuit : 100 requêtes/jour ; le robot en utilise environ 65 le matin et 20 l'après-midi.

Aucun système ne gagne à chaque fois. Joueurs Info Service : 09 74 75 13 13.
