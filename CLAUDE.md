# CLAUDE.md

Contexte pour Claude Code sur ce dépôt.

## Le projet

Bot du marché de l'énergie : ingestion quotidienne (prix électricité, TTF, stockages gaz,
actualités) → QuestDB → point du jour rédigé par un modèle local (Ollama) → serveur MCP
en lecture seule (Open WebUI, Claude Code) + page web éditoriale. Destiné à être montré sur
LinkedIn. Voir `README.md`.

Dépôt GitHub prévu : `faboussard/energy-briefing` (compte de Fanny), branche `main`.

## Comment travailler avec l'utilisatrice / l'utilisateur

- Répondre **en français**, avec des explications pédagogiques.
- Quand on demande « dis-moi pour que je le fasse », donner les commandes sans les exécuter.
- Expliquer le *pourquoi* des choix (données, SQL QuestDB, sécurité MCP).

## Commandes

| Tâche | Commande |
| --- | --- |
| Installer | `uv sync` |
| QuestDB seul | `docker compose up -d` |
| Tout (Ollama, MCP, web, Open WebUI) | `docker compose --profile full up -d --build` |
| Charger les données | `uv run energy ingest --days 90` |
| Rédiger le point du jour | `uv run energy brief` (`--dry-run` : prompt seul) |
| Serveur MCP | `uv run energy mcp` (stdio) / `--http` (port 8001) |
| Page web | `uv run energy web` → http://127.0.0.1:8000 |
| Tests / lint | `uv run pytest` / `uv run ruff check .` |

Requêtes manuelles : console QuestDB sur http://127.0.0.1:9000, ou en Python :

```python
from energy_briefing import db

db.query("SELECT * FROM power_prices LATEST ON ts PARTITION BY zone")
```

## Points d'attention

- Clés API dans `.env` (ignoré par git) : `AGSI_API_KEY`, `ENTSOE_TOKEN`. Ne jamais les committer.
- Sans `ENTSOE_TOKEN`, l'électricité vient d'Energy-Charts. Avec, d'ENTSO-E (parseur XML
  maison, courbes A03 : point absent = prix précédent répété).
- Le TTF (Yahoo) est non officiel : toujours le présenter comme indicatif.
- Journées de marché = journées de Paris (`ALIGN TO CALENDAR TIME ZONE 'Europe/Paris'`),
  horodatages stockés en UTC.
- QuestDB n'accepte pas de paramètre lié dans `table_columns(...)` : liste blanche puis littéral.
- Le serveur MCP lit avec l'utilisateur `reader` (lecture seule, imposé par QuestDB).
- Disque presque plein sur la machine de dev : Ollama + Open WebUI + modèle ≈ 20-25 Go.

## Git

Commits **au nom de Fanny, sans signature GPG** (sinon la clé d'emip serait utilisée).
Config locale à refaire après chaque clone :

```
git config --local user.name "Fanny_BOUSSARD"
git config --local user.email "124007165+faboussard@users.noreply.github.com"
git config --local commit.gpgsign false
```

Remote via l'alias SSH `fanny` : `git@fanny:faboussard/energy-briefing.git`.
