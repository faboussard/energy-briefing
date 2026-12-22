# Point Marché

La rubrique **Agriculture** suit les prix physiques hebdomadaires du blé meunier à Rouen,
du maïs fourrager à Bordeaux et de l'orge fourragère à Rouen, en €/tonne. Les données viennent
de l'API publique de la Commission européenne (Agri-food Data Portal, CC BY 4.0 avec
attribution). Ce ne sont pas les cours des contrats à terme Euronext. Une ingestion quotidienne
charge environ un an d'historique ; `energy backfill` peut remonter plus loin.

Un site qui résume chaque matin les marchés (électricité et gaz en Europe, céréales en France,
bitcoin, or, ETF), et un
assistant qui répond aux questions en interrogeant les données en direct. Le texte est rédigé
par un **modèle de langage open source** ; tous les chiffres sont calculés en SQL.

- **Données** : prix day-ahead de l'électricité (France, Allemagne) depuis 2015, remplissage des stockages de gaz (France, Allemagne, UE) depuis 2015, actualités
  françaises et internationales (énergie, agriculture, bitcoin, or, bourse et ETF), **bitcoin en temps réel** (chaque transaction de
  Kraken, Coinbase et Bitstamp, plusieurs millions de lignes par jour), le cours de l'or et
  les ETF des grands indices (MSCI World, S&P 500…).
- **Temps réel** : flux WebSocket -> QuestDB (ILP) -> vues matérialisées d'une minute ->
  archive Parquet, uniquement avec des outils libres.
- **Stockage** : [QuestDB](https://questdb.io), base de données de séries temporelles.
- **Assistant** : un serveur [MCP](https://modelcontextprotocol.io) en lecture seule sur
  QuestDB, piloté par un modèle open source (Qwen3 en local via [Ollama](https://ollama.com),
  ou Mistral Small hébergé en France par OVHcloud AI Endpoints).
- **Site** : point du jour, chiffres clés, graphiques interactifs (dont la comparaison avec
  l'année précédente), actualités classées par thème et chat intégré. Rubriques : Aujourd'hui,
  Énergie, Agriculture, Bitcoin, Or, ETF, Actualités.

## Architecture

![Infrastructure data de Point Marché : sources, ingestion Python, QuestDB, calcul et IA, diffusion](docs/infra-data.png)

Image générée à partir de [docs/infra-data.html](docs/infra-data.html) (capture d'un navigateur
en 1600 × 900, échelle 2). Le schéma détaillé :

```mermaid
flowchart LR
    subgraph Sources gratuites
        EC[Energy-Charts / ENTSO-E<br/>prix day-ahead]
        AG[GIE AGSI+<br/>stockages gaz]
        IN[Insee<br/>TTF mensuel]
        YH[Yahoo<br/>TTF indicatif, local]
        RSS[Flux RSS<br/>FR + international]
        CER[Commission européenne<br/>céréales hebdomadaires]
        CG[CoinGecko<br/>bitcoin quotidien]
        ETF[Yahoo<br/>ETF et or, si PUBLISH_ETF]
    end
    subgraph Temps réel
        WS[Kraken, Coinbase, Bitstamp<br/>WebSocket]
    end
    Sources -->|energy ingest / backfill<br/>ILP sur HTTP| Q[(QuestDB)]
    WS -->|energy stream<br/>lots d'une seconde, ILP| Q
    Q -->|vues matérialisées 1 min<br/>TTL, Parquet| Q
    Q -->|faits calculés en SQL| B[energy brief]
    B --> L[Modèle de langage<br/>API compatible OpenAI]
    L -->|point du jour| Q
    Q -->|utilisateur lecture seule| M[Serveur MCP]
    M <--> C[Assistant<br/>boucle d'outils]
    C <--> L
    Q --> W[Site FastAPI]
    C --> W
```

Chaque matin, `energy daily` charge les nouvelles données, calcule les chiffres du jour en SQL
(moyennes, écarts, extrêmes, comparaisons) et demande au modèle de les **rédiger**. Quand un
visiteur pose une question, le modèle choisit un outil MCP (`market_snapshot`,
`power_history`…), le serveur MCP l'exécute en lecture seule sur QuestDB, et le modèle rédige
la réponse à partir du résultat.

## Démarrage rapide

Prérequis : [uv](https://docs.astral.sh/uv/) et Docker. Pour le modèle local : Ollama et un GPU
(Qwen3 8B demande environ 6 Go de VRAM).

```bash
cp .env.example .env               # clé AGSI+ (gratuite), jeton ENTSO-E (optionnel)
uv sync
docker compose up -d               # QuestDB, console sur http://127.0.0.1:9000
uv run energy backfill             # tout l'historique (5 minutes environ)
ollama pull qwen3:8b               # modèle local (5,2 Go)
uv run energy brief                # rédige le point du jour
uv run energy web                  # http://127.0.0.1:8000
```

Sans GPU : dans `.env`, faire pointer `LLM_BASE_URL` vers une API compatible OpenAI (OVHcloud
AI Endpoints, Mistral…) avec sa clé `LLM_API_KEY`. Le code ne change pas.

| Commande | Rôle |
| --- | --- |
| `uv run energy ingest --days N` | charge les N derniers jours (idempotent) ; code de sortie 1 si une étape échoue |
| `uv run energy backfill [--since AAAA-MM-JJ]` | charge tout l'historique, année par année |
| `uv run energy brief [--dry-run] [--if-missing]` | rédige le point du jour (`--dry-run` : affiche le prompt ; `--if-missing` : seulement s'il manque) |
| `uv run energy backup` / `restore <dossier>` | sauvegarde / restaure les points du jour, actualités et journal |
| `uv run energy daily` | ingest + brief, la tâche du matin ([crontab d'exemple](scripts/crontab.example)) |
| `uv run energy mcp [--http]` | serveur MCP seul (stdio, ou HTTP sur le port 8001) |
| `uv run energy web` | site + assistant |
| `uv run energy stream` | flux temps réel du bitcoin vers QuestDB (service permanent) |
| `uv run pytest` / `uv run ruff check .` | tests (dont intégration sur un QuestDB jetable, environ 15 s) / lint |
| `uv run pytest -m "not integration"` | tests rapides seuls, sans Docker |

Le serveur MCP se branche aussi sur Claude Code :
`claude mcp add energie-marches -- uv --directory /chemin/vers/energy-briefing run energy mcp`.

## Les fichiers et leur rôle

| Fichier | Rôle |
| --- | --- |
| `src/energy_briefing/config.py` | Réglages lus dans les variables d'environnement et `.env` (clés, zones, modèle). |
| `src/energy_briefing/sources/http.py` | Requêtes des sources : nouvel essai avec attente croissante sur 429, 5xx, délai dépassé ou coupure réseau. |
| `src/energy_briefing/sources/energy_charts.py` | Prix day-ahead via Energy-Charts (sans clé). Gère le changement de zone allemande de 2018. |
| `src/energy_briefing/sources/entsoe.py` | Prix day-ahead via ENTSO-E (jeton gratuit). Parseur XML maison, gère les courbes A03. |
| `src/energy_briefing/sources/agsi.py` | Stockages de gaz par pays et UE via GIE AGSI+. |
| `src/energy_briefing/sources/yahoo_ttf.py` | Clôtures TTF via Yahoo Finance (indicatif, non officiel). |
| `src/energy_briefing/sources/insee.py` | TTF, moyenne mensuelle depuis avril 2015 (Insee, série 010767333, Licence Ouverte 2.0) : le prix du gaz publié sur le site. |
| `src/energy_briefing/sources/coingecko.py` | Cours quotidien du bitcoin en euros et en dollars (un an, sans clé ; mention « Data provided by CoinGecko »). |
| `src/energy_briefing/sources/eu_cereals.py` | Prix physiques hebdomadaires du blé, du maïs et de l'orge en France (Commission européenne). |
| `src/energy_briefing/sources/yahoo_etf.py` | Clôtures des 8 ETF de grands indices (MSCI World, S&P 500, Nasdaq-100, émergents, STOXX 600, CAC 40, DAX) et de l'or (`GC=F`), seulement si `PUBLISH_ETF=true`. |
| `src/energy_briefing/stream.py` | Flux temps réel : une connexion WebSocket par plateforme (reconnexion automatique), lignes normalisées, écriture ILP par lots d'une seconde, tampon en mémoire si la base ne répond plus. |
| `src/energy_briefing/archive.py` | Conversion des journées closes du flux au format Parquet ; statistiques de stockage. |
| `src/energy_briefing/sources/news.py` | Flux RSS gratuits, dont Terre-net pour l'agriculture : titre, chapô, lien, langue. |
| `src/energy_briefing/stories.py` | « À la une » : regroupe les titres qui parlent du même événement (similarité cosinus TF-IDF), classés par nombre de médias. Rubriques de la page Actualités (nucléaire, renouvelables, pétrole et gaz…) par mots-clés, trois sujets par rubrique. Filtre énergie des flux généralistes. |
| `src/energy_briefing/migrations.py` | Liste ordonnée des évolutions du schéma (tables, colonnes). |
| `src/energy_briefing/ratelimit.py` | Limites de l'assistant public : questions par heure et par visiteur, quota journalier, une question à la fois. |
| `src/energy_briefing/answercache.py` | Cache en mémoire des réponses aux premières questions (questions fréquentes), invalidé à chaque nouvelle donnée. |
| `src/energy_briefing/backup.py` | Sauvegarde et restauration des données non rechargeables depuis les sources. |
| `src/energy_briefing/db.py` | Application des migrations, écriture ILP, lecture SQL avec l'utilisateur en lecture seule et un délai maximal par requête. |
| `src/energy_briefing/ingest.py` | Ingestion quotidienne (`run`) et import historique (`backfill`). Une source en panne n'arrête pas les autres ; chaque étape est notée dans `ingest_runs`. |
| `src/energy_briefing/facts.py` | Tous les calculs : moyennes journalières, extrêmes, écarts, résumés de période, comparaisons N-1. |
| `src/energy_briefing/briefing.py` | Prompt du point du jour, appel au modèle, stockage du texte et des faits utilisés. |
| `src/energy_briefing/llm.py` | Client de l'API compatible OpenAI, avec messages d'erreur lisibles (quota, clé, modèle absent). |
| `src/energy_briefing/mcp_server.py` | Serveur MCP : 5 outils métier et 3 outils SQL, en lecture seule. |
| `src/energy_briefing/chat.py` | Assistant : client MCP + boucle d'appels d'outils avec le modèle. Garde-fou : une réponse chiffrée sans appel d'outil est renvoyée au modèle, puis remplacée par « je ne trouve pas ». |
| `src/energy_briefing/web/app.py` | API FastAPI : données des graphiques, point du jour, chat. |
| `src/energy_briefing/web/static/index.html` | Le site : HTML, CSS et JavaScript sans framework, graphiques SVG dessinés à la main. |
| `src/energy_briefing/web/blog.py` | Blog et référencement : articles Markdown (`web/blog/*.md`) rendus côté serveur sur `/blog/<article>`, `sitemap.xml`, `robots.txt`, flux RSS, balises canoniques, aperçus et données structurées schema.org. |
| `src/energy_briefing/cli.py` | La commande `energy`. |
| `tests/` | Parseurs (réponses enregistrées), retry HTTP, et tests d'intégration sur un QuestDB jetable lancé par Docker : migrations, idempotence, corrections, permissions, délais, journal, faits, routes du site, outils MCP. |
| `docker-compose.yml` / `Dockerfile` | QuestDB ; profil `full` avec Ollama, serveur MCP et site en conteneurs. |
| `scripts/crontab.example` | Planification : point du jour à 7 h, prix du lendemain à 13 h 30. |

## Les données : sources et choix techniques

### Sources

| Donnée | Source | Historique | Granularité | Licence / limite |
| --- | --- | --- | --- | --- |
| Prix day-ahead FR, DE | [Energy-Charts](https://api.energy-charts.info) (Fraunhofer ISE) | 2015 → | horaire jusqu'au 30/09/2025, puis 15 min | CC BY 4.0 (Bundesnetzagentur / SMARD.de) |
| Prix day-ahead (alternative) | [ENTSO-E Transparency Platform](https://transparency.entsoe.eu) | 2015 → | idem | données publiques (règlement UE 543/2013), prioritaire si `ENTSOE_TOKEN` est défini |
| Stockages de gaz | [GIE AGSI+](https://agsi.gie.eu) | 2011 → (chargé depuis 2015) | journalière | gratuit avec clé, citer la source |
| Gaz TTF, moyenne mensuelle | [Insee](https://www.insee.fr/fr/statistiques/serie/010767333), série 010767333 (ICE Futures Europe, contrat du mois suivant) | 04/2015 → | mensuelle, publiée vers la fin du mois suivant | Licence Ouverte 2.0 : republication autorisée avec « Source : Insee » et la date de mise à jour |
| Blé, maïs et orge en France | [Commission européenne](https://agridata.ec.europa.eu/extensions/Dataportal/cereals.html), prix physiques à Rouen et Bordeaux | environ un an chargé au quotidien | hebdomadaire, avec semaines parfois absentes | CC BY 4.0 avec attribution ; prix par marché, sans interpolation |
| Gaz TTF | Yahoo Finance (`TTF=F`, contrat coté au NYMEX) | 10/2017 → | clôture quotidienne | **non officiel, redistribution interdite** : collecté pour l'usage local, jamais publié (`PUBLISH_TTF=false` par défaut) |
| Bitcoin, transactions | API WebSocket publiques de [Kraken](https://docs.kraken.com), [Coinbase Exchange](https://docs.cdp.coinbase.com/exchange) et [Bitstamp](https://www.bitstamp.net/websocket/v2/) | depuis le lancement du flux (transactions : 30 jours, carnet : 7 jours ; bougies d'une minute : sans limite) | chaque transaction, chaque changement du meilleur prix (Kraken) | données de marché publiques, sans clé ; le site n'affiche que des agrégats |
| Bitcoin, cours quotidien | [CoinGecko](https://www.coingecko.com) | 365 jours (limite de l'API sans clé) | quotidienne (0 h UTC) | gratuit, mention « Data provided by CoinGecko » avec lien obligatoire |
| ETF (8 fonds de grands indices) | Yahoo Finance | 2015 → | clôture quotidienne | **redistribution interdite par les conditions de Yahoo** : publié seulement si `PUBLISH_ETF=true` (décision de l'éditrice du site) |
| Or | Yahoo Finance (`GC=F`, contrat à terme COMEX le plus proche, $/once troy) | 2015 → | clôture quotidienne | même statut et même réglage que les ETF (`PUBLISH_ETF`) |
| Actualités | Spécialisés : Connaissance des Énergies, Révolution Énergétique, L'EnerGeek, Le Monde Énergies, Clean Energy Wire, Energy Monitor, LNG Prime, World Nuclear News, The Guardian. Généralistes, filtrés sur l'énergie : OilPrice.com, Le Figaro, Le Parisien, franceinfo, BFM, Libération, L'Express, 20 Minutes, Reporterre | flux du moment | — | titre, chapô et lien seulement ; certains articles des grands médias sont réservés aux abonnés. Le fil du site ne montre que les spécialisés ; tous comptent pour « les sujets qui font parler » |

Le prix du gaz français (PEG) n'est pas suivi : aucun prix quotidien n'est à la fois gratuit et
republiable. Le SDES publie une moyenne mensuelle sous licence ouverte (piste suivante, voir
`docs/PLAN.md`).

### Choix techniques, et pourquoi

**QuestDB plutôt que DuckDB.** Le projet précédent utilisait DuckDB, parfait pour de
l'analyse ponctuelle, mais qui n'accepte qu'un seul processus en écriture. Ici, l'ingestion
écrit pendant que le site et le serveur MCP lisent en continu : il faut une vraie base serveur.
QuestDB est conçue pour les séries horodatées et apporte les fonctions dont on a besoin :
`SAMPLE BY` (agrégats par période), `LATEST ON` (dernière valeur par pays), la déduplication
à l'écriture, et un utilisateur en lecture seule.

**Écrire en ILP, lire en SQL Postgres.** L'ingestion utilise le protocole ILP de QuestDB
(rapide, par lots). La lecture passe par le protocole PostgreSQL avec psycopg : n'importe quel
client Postgres fonctionne, sans dépendance propriétaire.

**Ingestion idempotente.** Chaque table a une clé `DEDUP UPSERT KEYS` (par exemple `ts, zone`
pour les prix). Recharger une période remplace les lignes au lieu de les dupliquer : on peut
relancer `ingest` ou `backfill` à volonté, et une correction publiée par une source écrase
l'ancienne valeur.

**Migrations de schéma.** `CREATE TABLE IF NOT EXISTS` ne fait jamais évoluer une table
existante. Les évolutions sont donc des migrations numérotées (`migrations.py`), et la table
`schema_migrations` retient celles déjà appliquées. QuestDB n'a pas de transaction sur le DDL :
chaque instruction est écrite pour pouvoir être rejouée. Piège trouvé par les tests : sur une
table WAL, QuestDB refuse `ADD COLUMN IF NOT EXISTS` quand la colonne existe déjà ; l'opération
`AddColumn` vérifie donc la liste des colonnes avant l'`ALTER`.

**Journal d'ingestion.** Chaque étape (une source, une zone ou un pays, une période) écrit une
ligne dans `ingest_runs` : lignes écrites, durée, statut (`ok`, `partial`, `error`, `skipped`)
et message d'erreur. Une tranche de backfill en échec n'arrête plus les suivantes.

**Nouvel essai avec attente croissante.** Toutes les sources passent par `sources/http.py` :
sur une erreur passagère (429, 500, 502, 503, 504, délai dépassé, connexion coupée), on attend
puis on réessaie en doublant l'attente, en respectant l'en-tête `Retry-After`. Les autres
erreurs (401, 404…) ne sont pas réessayées : elles ne se corrigent pas seules.

**Délais des requêtes SQL.** Chaque connexion fixe `statement_timeout` (10 s par défaut,
`QDB_STATEMENT_TIMEOUT_MS`) : QuestDB interrompt la requête au-delà. Le serveur a en plus un
plafond pour tous les clients (`QDB_QUERY_TIMEOUT`, 30 s dans `docker-compose.yml`). Une
requête lourde écrite par le modèle ne peut donc pas saturer la base.

**Horodatages en UTC, journées de Paris.** On stocke tout en UTC, sans ambiguïté aux
changements d'heure. Les agrégats journaliers utilisent
`SAMPLE BY 1d ALIGN TO CALENDAR TIME ZONE 'Europe/Paris'` : une journée de livraison commence
à minuit heure de Paris (23 h UTC en hiver, 22 h en été). Les fenêtres « N derniers jours »
partent aussi de minuit heure de Paris, sinon le premier jour serait partiel et sa moyenne
fausse.

**Granularité native, sans interpolation.** Le marché day-ahead européen est passé de l'heure
au quart d'heure le 1er octobre 2025. On stocke chaque prix à son pas d'origine ; on ne
fabrique pas de quarts d'heure à partir de l'historique horaire. Les calculs qui dépendent de
la durée (heures de prix négatifs) déduisent la durée d'un créneau du nombre de créneaux de la
journée : 23 à 25 = horaire, 92 à 100 = quart d'heure.

**Import historique par année.** Energy-Charts limite le nombre de requêtes, pas leur taille :
une année entière passe en une requête. Le backfill charge donc année par année (24 requêtes
pour FR et DE depuis 2015), avec des pauses croissantes en cas d'erreur 429 (jusqu'à 6 essais). La zone allemande
change le 1er octobre 2018 (DE-AT-LU puis DE-LU) : le découpage coupe à cette date.

**Données manquantes signalées, jamais comblées.** Si une source n'a pas de données pour un
jour (par exemple le 21 novembre 2026 sur Energy-Charts), le jour reste vide et les résumés le
listent dans `missing_days`. L'assistant peut ainsi le dire au lieu d'inventer.

**Le modèle ne calcule rien.** Les petits modèles se trompent en arithmétique : en test,
Qwen3 8B confondait les écarts à 7 jours et à un an. Tous les chiffres (moyennes, écarts en %
et en points, jour le plus cher, heures de prix négatifs) sont donc calculés en SQL ou en
Python et transmis tout prêts. Le point du jour enregistre aussi les faits utilisés (colonne
`facts`), pour pouvoir vérifier chaque chiffre a posteriori.

**Comparaison N-1.** Électricité : décalage de 364 jours (52 semaines) pour comparer un lundi
à un lundi, avec une moyenne mobile sur 7 jours qui lisse l'effet semaine / week-end. Gaz et
stockages : même date calendaire.

**Vérification de l'historique.** Les ordres de grandeur ont été recoupés avec les bilans
publiés : prix moyen France 2024 = 58,0 €/MWh, 2020 = 32,2 €/MWh ; 352 heures de prix
négatifs en 2024 (les bilans de marché donnent environ 359 h).

**Sécurité de l'assistant.** Le serveur MCP lit avec l'utilisateur QuestDB en lecture seule :
un `DROP TABLE` demandé par le modèle est refusé par la base elle-même, pas par un filtre de
mots-clés. Le Markdown produit par le modèle est converti en HTML côté serveur sans HTML
brut : pas d'injection de script dans la page. En HTTP, le serveur MCP vérifie le nom d'hôte
(protection contre le DNS rebinding).

**Relecture du point du jour.** Un second appel au modèle corrige le français (« le prix
moyenne » → « le prix moyen »). Garde-fou : si la relecture change un seul chiffre ou un seul
lien, elle est rejetée et le texte d'origine est gardé (`BRIEF_PROOFREAD=false` pour la couper).

**Assistant : dire « je ne trouve pas ».** Le modèle ne doit jamais affirmer qu'une donnée
n'existe pas : un petit modèle lit mal un `null`. Les outils écrivent donc l'absence en toutes
lettres (« aucun prix trouvé dans la base pour le … »), et `market_snapshot` ramène une date
future à aujourd'hui : demander « demain » renvoie les prix de demain dans le champ `tomorrow`.

**Actualités.** Uniquement des sources gratuites et sans paywall, françaises et
internationales. On ne garde que le titre, le chapô et le lien, jamais l'article.

**API compatible OpenAI.** Ollama, OVHcloud AI Endpoints, Mistral ou vLLM parlent tous ce
format. Passer d'un modèle local à un modèle hébergé revient à changer deux variables
d'environnement.

## Limites connues

- Le point du jour décrit et explique ; il ne prévoit pas. Avec un modèle 8B, les explications
  causales restent fragiles (attribution d'un mouvement de prix à une actualité sans rapport) :
  un modèle plus gros (Mistral Small 24B, par exemple) est recommandé pour la mise en ligne.
- Prix du gaz publié en **moyenne mensuelle** seulement (Insee, avec un mois de décalage) : il
  n'existe pas de prix quotidien du gaz à la fois gratuit et republiable. Le TTF Yahoo
  (quotidien) reste réservé à l'usage local.
- « À la une » : regroupement par mots des titres, sans modèle de langage.
  Deux sujets voisins (deux annonces nucléaires du même discours) peuvent être fusionnés.
- Rubriques des actualités : par mots-clés (`stories.THEMES`), explicables mais imparfaites
  (« bombe à hydrogène » finit dans l'énergie). Quatre rubriques : Énergie, Bitcoin et cryptos, Or
  et métaux précieux, Bourse et ETF ; deux sujets chacune. Un sujet sans mot-clé n'apparaît pas.
- Limites et cache de l'assistant public en mémoire : ils repartent de zéro au redémarrage du site.
- Bitcoin : les statistiques « sur 24 h » et la variation sur 24 h n'apparaissent qu'après
  24 h de flux ; avant, le site affiche la durée réellement couverte. Le cours quotidien
  CoinGecko ne remonte qu'à un an (API sans clé).
- ETF et or : aucune source gratuite trouvée qui autorise la republication (Stooq protège
  désormais ses fichiers par un test anti-robot, que le projet ne contourne pas).

Mise en ligne : [DEPLOYMENT.md](DEPLOYMENT.md) (`docker-compose.prod.yml`, `deploy/Caddyfile`).
La suite ( nouvelles sources, périodes au choix sur les graphiques,
sécurité du chat public) est décrite dans [docs/PLAN.md](docs/PLAN.md).
