# Le Point Énergie

Un bot qui lit chaque matin les marchés européens de l'électricité et du gaz, rédige un point
du jour et répond aux questions, avec un **modèle open source qui tourne en local**.

- **Données** : prix day-ahead de l'électricité (FR, DE) au pas de 15 minutes, gaz TTF,
  remplissage des stockages de gaz (FR, DE, UE), actualités énergie.
- **Stockage** : [QuestDB](https://questdb.io), base de données de séries temporelles.
- **Bot** : un serveur [MCP](https://modelcontextprotocol.io) en lecture seule sur QuestDB,
  branché sur [Open WebUI](https://openwebui.com) + [Ollama](https://ollama.com)
  (Mistral Small 3.2 sur GPU), ou sur Claude Code / Claude Desktop.
- **Page web** : le point du jour en mise en page éditoriale, chiffres clés et graphiques.

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        EC[Energy-Charts / ENTSO-E<br/>prix day-ahead]
        AG[GIE AGSI+<br/>stockages gaz]
        YH[Yahoo<br/>TTF indicatif]
        RSS[Flux RSS<br/>actualités]
    end
    Sources -->|energy ingest<br/>ILP / HTTP| Q[(QuestDB)]
    Q -->|SQL : chiffres calculés| B[energy brief]
    B -->|prompt| L[Ollama<br/>Mistral Small 3.2]
    L -->|point du jour| Q
    Q -->|utilisateur lecture seule| M[Serveur MCP]
    M --> W[Open WebUI<br/>chat]
    M --> C[Claude Code / Desktop]
    Q --> P[Page web<br/>Le Point Énergie]
```

Chaque matin, `energy daily` charge les nouvelles données, calcule les chiffres du jour en SQL
(moyennes, écarts, extrêmes) et demande au modèle de les **rédiger**. Le modèle ne calcule rien :
il reçoit des faits déjà vérifiés, ce qui limite le risque de chiffres inventés.

## Sources de données

| Donnée | Source | Accès | Licence / limite |
| --- | --- | --- | --- |
| Prix day-ahead électricité | [Energy-Charts](https://api.energy-charts.info) (Fraunhofer ISE) | gratuit, sans clé | CC BY 4.0 (Bundesnetzagentur / SMARD.de) |
| Prix day-ahead électricité | [ENTSO-E Transparency Platform](https://transparency.entsoe.eu) | jeton gratuit | données publiques (règlement UE 543/2013), prioritaire si `ENTSOE_TOKEN` est défini |
| Stockages de gaz | [GIE AGSI+](https://agsi.gie.eu) | clé gratuite | citer la source |
| Gaz TTF | Yahoo Finance (`TTF=F`, contrat coté au NYMEX) | gratuit | **non officiel, indicatif, redistribution interdite**. La référence (ICE Endex) est payante |
| Actualités | Le Monde Énergies, Connaissance des Énergies, Google Actualités (RSS) | gratuit | titre, chapô et lien seulement |

Le prix du gaz français (PEG, EEX) n'a pas de source gratuite : il n'est pas suivi.

## Démarrage rapide

Prérequis : [uv](https://docs.astral.sh/uv/), Docker. Pour le modèle local : un GPU NVIDIA
avec environ 16 Go de VRAM et le NVIDIA Container Toolkit.

```bash
cp .env.example .env              # ajouter la clé AGSI (et le jeton ENTSO-E si disponible)
uv sync
docker compose up -d              # QuestDB (console sur http://127.0.0.1:9000)
uv run energy ingest --days 90    # 90 jours d'historique
uv run energy web                 # http://127.0.0.1:8000
```

Avec le modèle local et le chat :

```bash
docker compose --profile full up -d --build
docker compose exec ollama ollama pull mistral-small3.2   # environ 15 Go
uv run energy brief               # rédige le point du jour
```

Sans GPU, le point du jour peut être rédigé par Claude : `uv sync --extra anthropic`,
puis `LLM_PROVIDER=anthropic` et `ANTHROPIC_API_KEY` dans `.env`.

| Commande | Rôle |
| --- | --- |
| `uv run energy ingest --days N` | charge N jours (idempotent : relancer ne crée pas de doublons) |
| `uv run energy brief [--dry-run]` | rédige le point du jour (`--dry-run` affiche le prompt) |
| `uv run energy daily` | ingest + brief, la tâche du matin ([exemple de crontab](scripts/crontab.example)) |
| `uv run energy mcp [--http]` | serveur MCP (stdio, ou HTTP sur le port 8001) |
| `uv run energy web` | page web |
| `uv run pytest` / `uv run ruff check .` | tests / lint |

## Poser des questions au bot

**Open WebUI** (http://127.0.0.1:3000, le premier compte créé est administrateur) :
*Réglages admin → Outils externes → Ajouter une connexion*, type **MCP (Streamable HTTP)**,
URL `http://mcp:8001/mcp`. Dans une conversation, activer l'outil `energie-marches` et
choisir le modèle `mistral-small3.2`. Pour de meilleurs appels d'outils, régler l'appel de
fonctions sur **Natif** dans les paramètres avancés du modèle.

**Claude Code** (transport stdio) :

```bash
claude mcp add energie-marches -- uv --directory /chemin/vers/energy-briefing run energy mcp
```

Outils exposés : `market_snapshot`, `power_history`, `search_news`, `latest_briefing`,
et pour les questions imprévues `list_tables`, `describe_table`, `run_query`.

## Choix techniques

- **QuestDB** pour des séries horodatées : `SAMPLE BY 1d ALIGN TO CALENDAR TIME ZONE
  'Europe/Paris'` donne les moyennes par journée de livraison, `LATEST ON` la dernière valeur
  par pays. Chaque table a une clé `DEDUP UPSERT KEYS` : l'ingestion est rejouable.
- **Écriture en ILP, lecture en SQL Postgres** : le protocole d'ingestion de QuestDB pour
  écrire vite, n'importe quel client Postgres (psycopg) pour lire.
- **Sécurité du serveur MCP** : il se connecte avec l'utilisateur QuestDB **en lecture seule**.
  Un `DROP TABLE` demandé par le modèle est refusé par la base elle-même, pas par un filtre
  de mots-clés. En HTTP, les noms d'hôte sont vérifiés (protection contre le DNS rebinding).
- **Des outils métier avant le SQL libre** : un modèle local de 24 milliards de paramètres
  appelle bien `market_snapshot` mais écrit moins bien du SQL QuestDB.
- **Le Markdown du modèle est rendu côté serveur sans HTML brut** : pas d'injection de script.
- **Tout est local** : modèle, base, chat. Aucune donnée ne sort de la machine (sauf si l'on
  choisit Claude).

## Limites

- Le point du jour **explique**, il ne **prévoit** pas. Les liens entre actualités et prix sont
  présentés comme des explications possibles.
- Le TTF vient d'une source non officielle. Pour un usage professionnel, il faut une source
  sous licence (ICE, EEX, Montel…).
- Les actualités viennent de flux RSS généralistes : pas de dépêches de marché en temps réel.

## Structure

```
src/energy_briefing/
  sources/        un module par source : fetch() + parse()
  db.py           schéma QuestDB, écriture ILP, lecture SQL
  ingest.py       orchestration de l'ingestion
  facts.py        chiffres du jour calculés en SQL
  briefing.py     prompt + rédaction + stockage du point du jour
  llm.py          Ollama ou Claude
  mcp_server.py   serveur MCP (stdio / HTTP)
  web/            API FastAPI + page éditoriale (SVG, sans bibliothèque de graphiques)
  cli.py          commande energy
tests/            parseurs testés sur des réponses réelles enregistrées
```
