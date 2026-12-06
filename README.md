# JamHit — collecte de l'annuaire

Tâches automatiques de [jamhit.fr](https://jamhit.fr), placées dans ce dépôt public (minutes GitHub Actions gratuites) :

- **Lieux de l'annuaire** (`lieux.yml`, chaque nuit) : lieux de musique d'OpenStreetMap, listes fournies (`tools/data/`), lieux de répétition, groupes publics (Wikidata, MusicBrainz), photos libres (Wikimedia Commons, Panoramax), adresses publiées sur les sites des lieux, et agent des liens entrants (`tools/liens.py`) : annuaires, plateformes musicales et pages de ressources analysés avec Gemini, score SEO estimé, descriptions et message préparés ; **rien n'est envoyé ni soumis automatiquement** (relecture et envoi, ou inscription faite à la main, dans l'administration de jamhit.fr). Les résultats sont envoyés directement au serveur de jamhit.fr : **aucune donnée n'est écrite dans ce dépôt**.
- **Rappels de l'agenda** (`rappels.yml`, toutes les 30 minutes) : réveille `api/cron.php`.
- **Maintien en activité** (`eveil.yml`, le 1er de chaque mois) : évite la suspension des tâches programmées après 60 jours sans activité.

## Secrets nécessaires

- `COLLECTE_TOKEN` : jeton propre à la collecte (24 caractères au moins), **identique** à celui du dépôt du site. Il ne permet que la collecte (pas l'administration).
- `GEMINI_API_KEY` (et facultatif `GEMINI_MODEL`) : recherche des lieux de répétition, agent des liens entrants.

## Sources et licences des données

OpenStreetMap (© contributeurs, ODbL), GeoNames (CC BY 4.0, `tools/data/communes.json`), Wikidata (CC0), MusicBrainz (CC0), Wikimedia Commons et Panoramax (licence de chaque photo, mentionnée sur le site).
