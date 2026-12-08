# CLAUDE.md

Contexte pour Claude Code sur ce dépôt.

## Le projet

Site « Point Énergie » : ingestion quotidienne et historique (prix day-ahead électricité FR/DE,
TTF, stockages gaz, actualités) → QuestDB → point du jour rédigé par un modèle open source →
site FastAPI avec graphiques et assistant (client MCP + modèle, serveur MCP en lecture seule).
Destiné à être montré sur LinkedIn puis mis en ligne sur un VPS OVH.

- `README.md` : architecture, rôle des fichiers, sources, choix techniques sur les données.
- `docs/PLAN.md` : audit et plan d'implémentation vers la plateforme publique (cahier des
  charges de Fanny en 7 phases). À suivre phase par phase, en validant avec elle.

Dépôt GitHub : `faboussard/energy-briefing` (compte de Fanny, **privé**), branche `main`,
remote `origin` = `git@fanny:faboussard/energy-briefing.git`.

## Comment travailler avec l'utilisatrice / l'utilisateur

- Répondre **en français**, avec des explications pédagogiques.
- Quand on demande « dis-moi pour que je le fasse », donner les commandes sans les exécuter.
- Expliquer le *pourquoi* des choix (données, SQL QuestDB, sécurité MCP).
- Ne rien acheter, publier ou pousser sans accord explicite.

## Commandes

| Tâche | Commande |
| --- | --- |
| Installer | `uv sync` |
| QuestDB seul | `docker compose up -d` |
| Tout en conteneurs (Ollama, MCP, web) | `docker compose --profile full up -d --build` |
| Données récentes | `uv run energy ingest --days 10` |
| Historique complet | `uv run energy backfill` (5 min, depuis 2015) |
| Point du jour | `uv run energy brief` (`--dry-run` : prompt seul) |
| Site + assistant | `uv run energy web` → http://127.0.0.1:8000 (`/#assistant` ouvre le chat) |
| Serveur MCP seul | `uv run energy mcp` (stdio) / `--http` (port 8001) |
| Tests / lint | `uv run pytest` / `uv run ruff check .` |
| Tests rapides (sans Docker) | `uv run pytest -m "not integration"` |
| Production (VPS) | voir `DEPLOYMENT.md` ; tâches : `scripts/job.sh daily` |

Requêtes manuelles : console QuestDB sur http://127.0.0.1:9000, ou en Python :

```python
from energy_briefing import db

db.query("SELECT * FROM power_prices LATEST ON ts PARTITION BY zone")
```

## Environnement de la machine de dev

- **Ollama installé dans le dossier utilisateur** (`~/.local/ollama`, sans sudo), modèles dans
  `~/.ollama`. Lancer : `OLLAMA_HOST=127.0.0.1:11434 ~/.local/ollama/bin/ollama serve`.
  Modèle installé : `qwen3:8b`. GPU : RTX 4090.
- **Disque presque plein** (environ 3 Go libres sur `/`). Ne pas télécharger de gros modèles ni
  d'images Docker sans vérifier `df -h /`. Un SSD de 931 Go (`nvme1n1`, exFAT, non monté)
  existe mais appartient à emip : ne pas y toucher sans accord.
- Ne jamais utiliser `pkill -f` / `pgrep -f` avec un motif présent dans la commande en cours :
  ça tue le shell lui-même. Arrêter un serveur par son port (`ss -ltnp`) ou avec `grep "[e]nergy"`.

## Points d'attention

- Clés dans `.env` (ignoré par git) : `AGSI_API_KEY`, `ENTSOE_TOKEN`, `LLM_API_KEY`. Ne jamais
  les committer ni les envoyer au navigateur.
- Modèle : API compatible OpenAI (`LLM_BASE_URL`, `LLM_MODEL`). Local = Ollama `/v1`.
  En ligne = OVHcloud AI Endpoints (`https://oai.endpoints.kepler.ai.cloud.ovh.net/v1`,
  Mistral-Small-3.2-24B testé : appels d'outils OK ; l'accès anonyme est limité à quelques
  requêtes par minute, une clé est nécessaire en production).
- `LLM_REASONING_CHAT=none` coupe le raisonnement de Qwen3 (1,5 s au lieu de 5,5 s). À vider
  pour un modèle qui ne connaît pas `reasoning_effort`.
- **Le modèle ne calcule jamais** : tout écart, moyenne ou cumul est calculé dans `facts.py` et
  transmis tout prêt. Si une réponse de l'assistant contient un chiffre faux, ajouter le calcul
  dans l'outil MCP plutôt que corriger le prompt.
- Sans `ENTSOE_TOKEN`, l'électricité vient d'Energy-Charts (CC BY 4.0). Energy-Charts limite le
  nombre de requêtes : charger par année, pas par mois.
- Prix horaires jusqu'au 30/09/2025, puis au quart d'heure : ne pas supposer 4 créneaux par
  heure (voir `facts._slot_hours`).
- Zone allemande : DE-AT-LU jusqu'au 30/09/2018, DE-LU ensuite (`energy_charts.bidding_zone`).
- Journées de marché = journées de Paris ; horodatages stockés en UTC naïf. Utiliser
  `facts.paris_midnight_utc(day)` pour les bornes.
- QuestDB n'accepte pas de paramètre lié dans `table_columns(...)` : liste blanche puis littéral.
- Pas de `DELETE` dans QuestDB : pour vider une table de travail, `DROP TABLE` puis
  `db.migrate(replay=True)` (sans `replay`, la table supprimée n'est pas recréée).
- Schéma : toute évolution = nouvelle migration en fin de `migrations.py`, jamais modifier
  une migration livrée. Colonne : `AddColumn(...)`, pas `ADD COLUMN IF NOT EXISTS` (refusé
  par QuestDB sur une table WAL quand la colonne existe).
- Tables WAL : une écriture ILP est visible après quelques ms. Dans les tests, utiliser
  `conftest.write` / `wait_applied()` avant de relire.
- Tests d'intégration : conteneur `questdb/questdb:10.2.0` jetable, ports aléatoires (ne touche
  pas la base de dev). L'image doit être présente : les tests ne la téléchargent pas.
- QuestDB renvoie **zéro ligne** pour `SELECT max(ts)` sur une table vide (PostgreSQL : une
  ligne NULL) : toujours tester `if rows`.
- Le SDK MCP ne transmet au serveur lancé que PATH, HOME… : les variables utiles passent par
  `chat.mcp_env()` (sinon, en conteneur, le serveur MCP ignore QDB_HOST et le mot de passe).
- Avec `QDB_HTTP_PASSWORD`, QuestDB protège aussi son port de santé 9003 (401) : le
  healthcheck s'authentifie.
- Le modèle lit mal `null` et les libellés relatifs (« today », « tomorrow ») : écrire
  l'absence en toutes lettres dans les outils MCP, dates explicites dans les prompts.
- Toute nouvelle source passe par `sources/http.get` (retry) et s'enregistre dans le journal
  via `ingest.Journal.step`.
- Le TTF (Yahoo) est non officiel et non redistribuable : `PUBLISH_TTF=false` par défaut le retire du site, du point du jour et du SQL de l'assistant. Ne pas le réactiver en production.

## Git

Commits **au nom de Fanny, sans signature GPG** (sinon la clé d'emip serait utilisée).
Config locale à refaire après chaque clone :

```
git config --local user.name "Fanny_BOUSSARD"
git config --local user.email "124007165+faboussard@users.noreply.github.com"
git config --local commit.gpgsign false
```

Remote via l'alias SSH `fanny` (clé `~/.ssh/github_fanny`) : `git@fanny:faboussard/energy-briefing.git`.
Garde-fou local `.git/hooks/pre-push` (non versionné, à recopier après un clone) : refuse tout
push vers une autre adresse et tout commit à l'identité d'emip. Ne jamais pousser en HTTPS
(les identifiants `gh` pourraient être ceux d'un autre compte).
- Page web : aucune erreur technique à l'écran. Chaque bloc passe par `section(id, ...)` dans
  `index.html` et affiche « Données non disponibles pour le moment. » en cas d'échec.
