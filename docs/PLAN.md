# Plan d'implémentation : vers une plateforme publique

Ce plan part du cahier des charges « Évolution vers une plateforme publique de suivi des marchés
énergétiques » et de l'état réel du dépôt au 8 décembre 2026. Il suit les 7 phases demandées.
Chaque phase se termine par des tests verts, un commit et une validation avec Fanny avant de
passer à la suivante.

## Phase 1 : audit du dépôt

### Ce qui existe et fonctionne (à conserver)

| Brique | État | Vérifié par |
| --- | --- | --- |
| QuestDB 10.2 en Docker, volume persistant, ports liés à 127.0.0.1 | OK | `docker compose ps` |
| Tables partitionnées (MONTH ou YEAR), WAL, `DEDUP UPSERT KEYS` | OK | ingestion rejouée sans doublon |
| Écriture ILP/HTTP, lecture psycopg avec l'utilisateur `reader` | OK | `DROP TABLE` refusé (test manuel) |
| Sources : Energy-Charts, ENTSO-E (parseur prêt, pas de jeton), AGSI+, Yahoo TTF, 9 flux RSS | OK | 9 tests de parseurs |
| Historique : électricité FR/DE depuis 2015, TTF depuis 2017, stockages depuis 2015 | OK | moyennes 2020 et 2024 recoupées avec les bilans publiés |
| Granularité native (horaire puis 15 min), journées de Paris, changements d'heure | OK | test `_slot_hours`, journée du 30/03/2025 |
| Faits calculés en SQL/Python, jamais par le modèle | OK | 6 questions de test de l'assistant |
| Point du jour stocké avec ses faits sources (colonne `facts`) | OK | table `briefings` |
| Serveur MCP (stdio et HTTP), 7 outils, protection DNS rebinding | OK | client MCP réel, Host inconnu → 421 |
| Assistant intégré au site (client MCP + boucle d'outils), API compatible OpenAI | OK | test Playwright dans Chrome |
| Site : chiffres clés, point du jour, actualités, 5 graphiques SVG dont N-1 | OK | captures desktop et mobile |

### Problèmes identifiés

| # | Problème | Gravité | Phase |
| --- | --- | --- | --- |
| 1 | Le TTF Yahoo est affiché sur le site alors que sa redistribution n'est pas autorisée | **corrigé** (`PUBLISH_TTF`) | — |
| 2 | Chat public sans limitation de débit, quota, ni plafond de taille global | **corrigé** (phase 6) : limites par visiteur et par jour, délai par question | — |
| 3 | L'outil `run_query` laisse le modèle exécuter du SQL libre (lecture seule, mais une requête lourde peut saturer QuestDB) ; pas de timeout de requête | timeout **corrigé** (phase 2) ; SQL libre retiré en public (`CHAT_SQL_TOOLS=false`, phase 6) | — |
| 4 | Les résumés d'actualités (contenu externe) arrivent dans le prompt sans être délimités comme données non fiables | important | 5 et 7 |
| 5 | Mots de passe QuestDB par défaut (`admin/quest`, `reader/reader`) | **corrigé** en production (`.env` du VPS, phase 6) | — |
| 6 | Pas de migrations de schéma : `CREATE TABLE IF NOT EXISTS` ne fait pas évoluer une table existante (la colonne `news.lang` a demandé un `DROP TABLE`) | **corrigé** (phase 2) | — |
| 7 | Pas de journal des exécutions d'ingestion, ni d'indicateur de fraîcheur, ni de suivi des jours manquants | journal **corrigé** (phase 2) ; fraîcheur et trous : phases 3 et 5 | 3 et 5 |
| 8 | `ingest.run` utilise `date.today()` (fuseau de la machine) au lieu de la date de Paris | **corrigé** (phase 2) | — |
| 9 | Le backfill est idempotent mais ni reprenable finement (`--resume`), ni filtrable par source, et sans commande `status` | moyen | 3 |
| 10 | Les API du site plafonnent à 365 jours ; pas de choix de période ni d'agrégation | moyen | 5 |
| 11 | Qualité éditoriale insuffisante avec Qwen3 8B : causalités inventées ou inversées malgré les consignes | important | 5 |
| 12 | Tests limités aux parseurs : aucun test d'API, d'intégration QuestDB, de permissions ni de reprise | **corrigé** (phase 2) ; reprise : phase 3 | 3 |
| 13 | Pas de health checks Docker, de logs structurés, de sauvegardes ni d'alerte | **corrigé** (phase 6) | — |
| 14 | Trous de données de la source (ex. Energy-Charts n'a pas le 21/11/2026) : à combler par ENTSO-E | moyen | 3 |
| 15 | `index.html` fait environ 900 lignes (HTML, CSS, JS) : à découper avant d'ajouter beaucoup de graphiques | mineur | 5 |
| 17 | Assistant : « le prix de demain n'a pas été publié » alors qu'il l'était. Le modèle appelait `market_snapshot(day=demain)` et lisait `"tomorrow": null` (le surlendemain) | **corrigé** : date future ramenée à aujourd'hui, absences écrites en toutes lettres, règle « je ne trouve pas » | — |
| 18 | Point du jour : « Aucune donnée sur le prix TTF », « aucune donnée sur les stockages » (clé `gas` vide mal lue), fautes (« le prix moyenne ») | **corrigé** : prompt sans TTF quand il n'est pas publié, relecture avec garde-fou sur les chiffres | — |
| 19 | Le serveur MCP lancé par le site ne recevait pas les variables QDB_* (SDK MCP) : assistant cassé en conteneur | **corrigé** (`chat.mcp_env`) | — |
| 20 | `max(ts)` sur table vide : erreur 500 sur `/api/power/intraday` avec une base neuve | **corrigé** | — |
| 21 | Page : un bloc en erreur affichait le message technique (« Cannot read properties of null… ») et bloquait toute la page ; « Lancez `uv run energy brief` » montré au public | **corrigé** : chaque bloc se charge seul et affiche « Données non disponibles pour le moment. », détail dans la console |
| 22 | Historique depuis 2015 non visible sur le site | **corrigé** : section « Depuis 2015 » (prix mensuel FR, stockages hebdomadaires FR/UE, `/api/history`, agrégats `SAMPLE BY`) |
| 16 | `ingest.run` appelait `yahoo_ttf.fetch(days)` au lieu de `fetch(start, end)` : l'étape TTF du `daily` échouait à chaque fois (seul le backfill chargeait le TTF) | **corrigé** (phase 2) | — |

## Phase 2 : fiabiliser QuestDB, l'ingestion et les tests

1. **Migrations de schéma** : liste ordonnée de migrations SQL (`ALTER TABLE ... ADD COLUMN`,
   nouvelles tables) et table `schema_migrations` qui mémorise celles déjà appliquées. Remplace
   le `CREATE TABLE IF NOT EXISTS` seul.
2. **Journal d'ingestion** : table `ingest_runs` (source, période demandée, lignes écrites,
   durée, statut, message d'erreur). Base des commandes `status` et `--resume` et de
   l'indicateur de fraîcheur du site.
3. **Retry commun** avec backoff exponentiel pour toutes les sources (aujourd'hui seulement
   Energy-Charts et AGSI).
4. **Timeout des requêtes SQL** côté QuestDB (`query.timeout`) et côté psycopg.
5. **Date de Paris partout** (`paris_today()`), y compris dans l'ingestion.
6. **Tests d'intégration** avec un QuestDB jetable (conteneur lancé par les tests) :
   idempotence (deux ingestions = mêmes lignes), corrections historiques (une valeur modifiée
   écrase l'ancienne), permissions (`INSERT`, `UPDATE`, `ALTER`, `DROP`, `TRUNCATE` refusés pour
   `reader` ; QuestDB n'a pas de `DELETE`, à vérifier aussi), endpoints FastAPI, faits
   transmis au modèle.

Livrable : `uv run pytest` couvre parseurs, faits, API et permissions.

### Bilan (8 décembre 2026) : phase 2 faite

| Point | Réalisation |
| --- | --- |
| Migrations | `migrations.py` (2 migrations : tables initiales, `ingest_runs`) + `schema_migrations` ; `db.migrate(replay=True)` recrée une table supprimée. Appliqué à la base de dev sans perte. |
| Journal | `ingest_runs` : commande, jeu de données, source, période, lignes, durée, statut (`ok`, `partial`, `error`, `skipped`), message. Une tranche de backfill en échec n'arrête plus les suivantes ; `energy ingest` / `backfill` sortent en code 1 si une étape échoue. |
| Retry | `sources/http.py` pour les 5 sources : 429, 5xx, délai dépassé, coupure ; attente doublée à chaque essai, `Retry-After` respecté. |
| Timeout | `statement_timeout` par connexion (10 s) + `QDB_QUERY_TIMEOUT` serveur (30 s). Le conteneur QuestDB de dev doit être recréé pour prendre le second (`docker compose up -d`). |
| Date de Paris | `paris_today()` dans `ingest.run` et `backfill`. |
| Tests | 58 tests (≈ 15 s) dont 39 sur un QuestDB jetable. `-m "not integration"` : 19 tests sans Docker. |

Constats faits par les tests :
- QuestDB 10.2 refuse `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` sur une table WAL quand la
  colonne existe déjà : d'où l'opération `AddColumn`, qui vérifie avant.
- `reader` : `INSERT`, `UPDATE`, `ALTER`, `DROP`, `TRUNCATE`, `CREATE` refusés
  (« Write permission denied ») ; `DELETE` n'existe pas dans QuestDB (erreur de syntaxe).
- QuestDB respecte le paramètre de session `statement_timeout` envoyé par psycopg.

Non fait (hors périmètre, prévu plus loin) : `energy status` et `--resume` (phase 3, s'appuient
sur `ingest_runs`), indicateur de fraîcheur sur le site (phase 5).

## Phase 3 : import historique et comparaisons

1. CLI demandée :
   `energy ingest --days 90`, `energy ingest --from 2015-01-01 [--to 2023-12-31]`,
   `energy backfill [--source entsoe] [--resume]`, `energy status`.
2. **Reprise** : le backfill note chaque tranche terminée dans `ingest_runs` ; `--resume`
   repart de la première tranche absente ou en échec.
3. **Détection des trous** : comparaison du nombre de créneaux attendu par journée (23/24/25
   ou 92/96/100 selon la date et le changement d'heure) avec le nombre reçu. Résultat dans
   `energy status` et dans les résumés transmis au modèle.
4. **ENTSO-E en complément** dès réception du jeton : combler les jours absents d'Energy-Charts.
5. Comparaisons : N-1 (fait), **moyenne des 5 dernières années** pour les stockages,
   **spread France-Allemagne**.

## Phase 4 : nouvelles sources de données et d'actualités

Avant toute intégration, chaque source est ajoutée au **registre des sources**
(`docs/SOURCES.md`, plus un module `sources/registry.py` lu par le site pour afficher
attributions et dates de mise à jour). Pour chacune : URL et endpoints, authentification,
limites de requêtes, profondeur historique, granularité, fréquence, licence, droit de
republication, attribution, restrictions éventuelles d'usage par une IA. Le registre distingue
**gratuité d'accès** et **autorisation de republier**.

Ordre proposé, du plus utile au moins prioritaire. Les licences sont **à vérifier** source par
source pendant cette phase ; ce tableau est une hypothèse de travail, pas une conclusion.

| Priorité | Source | Données | Point à vérifier |
| --- | --- | --- | --- |
| 1 | ENTSO-E | prix des autres zones (BE, ES, IT, NL…), consommation, production par filière, flux | conditions de réutilisation, jeton |
| 1 | Energy-Charts | production par filière FR/DE, prix d'autres zones | CC BY 4.0 à confirmer par jeu de données |
| 1 | RTE éCO2mix / ODRE | consommation, production, échanges, intensité carbone (France) | licence ouverte Etalab |
| 1 | Banque mondiale Pink Sheet | **gaz Europe (TTF), Henry Hub, Brent**, mensuels | CC BY 4.0 : alternative autorisée au TTF Yahoo, en mensuel |
| 1 | EIA Open Data | Henry Hub, Brent et WTI quotidiens | domaine public américain, clé gratuite |
| 2 | GIE ALSI | terminaux GNL (stocks, émissions) | même cadre qu'AGSI+ |
| 2 | ENTSOG | flux gaziers européens | conditions de réutilisation |
| 2 | Open-Meteo | températures observées et prévues | CC BY 4.0 ; gratuit pour un usage non commercial uniquement |
| 3 | Ember | mix électrique, prix du carbone éventuel | CC BY 4.0 à confirmer |
| 3 | Eurostat, ACER | statistiques et rapports (mensuels, annuels) | réutilisation autorisée avec attribution, à confirmer |
| — | Prix du carbone (EUA), PEG | — | pas de source gratuite connue, ne pas inventer |

**Recherche sur les prix du gaz (8 décembre 2026)** : licences lues sur les pages officielles.

| Source | Données | Republication | Remarque |
| --- | --- | --- | --- |
| **Insee**, série 010767333 | TTF (ICE, mois suivant), moyenne **mensuelle**, €/MWh, depuis 2015 | **oui** : Licence Ouverte 2.0, « Source : Insee » + date de mise à jour | API SDMX sans clé ; décalage d'un mois |
| **SDES** (DiDo), « Conjoncture mensuelle de l'énergie », fichier prix de gros | PEG (et NBP) **mensuels**, €/MWh, depuis 2011 | **oui** : licence ouverte, source et date | CSV sans clé ; décalage de deux mois |
| **ACER**, LNG Price Assessment | prix du GNL **quotidien** (NO, Sud, UE) et écart GNL − TTF, €/MWh, depuis 2023 | **incertain** : l'avis juridique contient une autorisation et une interdiction | demander une confirmation écrite ; ne jamais reconstituer le TTF |
| CRE, référence de coût d'approvisionnement | valeur mensuelle | oui, mais « sans altération » | à citer en texte avec lien |
| FMI / FRED (PNGASEUUSDM) | mensuel, USD/MMBtu | non commercial seulement | amont non vérifié |
| THE, EEX | prix quotidiens PEG / THE | **non** sans accord écrit ou licence payante | — |

Recommandation : **Insee (TTF mensuel)** d'abord, puis **SDES (PEG mensuel)**. Il n'existe pas
de prix quotidien du gaz à la fois gratuit et clairement republiable ; l'ACER est la seule
piste quotidienne, sous réserve de confirmation.

**Décision TTF** (prise, voir plus bas) : TTF Yahoo retiré du site public ; série de la Banque
mondiale publiée seulement après confirmation de sa licence.

**Actualités** : ajouter les flux institutionnels qui existent réellement (à tester un par un :
IEA, EIA, Commission européenne, ACER, ENTSO-E, ENTSOG, GIE, IRENA, OPEC, RTE, CRE) et les médias
spécialisés gratuits (Renewables Now, Offshore Energy…). PV Magazine et Carbon Brief refusent
aujourd'hui les requêtes automatiques (403) : on ne contourne pas. Puis :
- déduplication des articles qui traitent du même événement (similarité des titres) ;
- classement par thème (électricité, gaz, nucléaire, renouvelables, pétrole, réglementation,
  géopolitique, infrastructures, climat, carbone), d'abord par mots-clés, éventuellement par le
  modèle ensuite.

## Phase 5 : site et rédaction

1. **Graphiques** : période au choix (24 h, 7 j, 30 j, 3 mois, 6 mois, 1 an, 3 ans, 5 ans,
   tout), agrégation (jour, semaine, mois, année), choix des pays, moyenne mobile. Agrégations
   faites dans QuestDB (`SAMPLE BY`) pour ne transférer que les points affichés. Le rendu SVG
   actuel suffit pour des courbes. Passer à Apache ECharts seulement si on ajoute des nuages de
   points (corrélations prix / renouvelables / consommation).
2. **Fraîcheur** : date de dernière mise à jour et source sous chaque graphique, avertissement
   quand une donnée est en retard, jours manquants visibles.
3. **Archive** des points du jour (une page par date).
4. **Rédaction** : faits structurés en quatre blocs, faits observés, hypothèses explicatives
   (seulement à partir d'articles identifiés, même produit et même sens), informations
   manquantes, anticipations citées. Chaque chiffre porte sa source et sa période. Distinction
   explicite entre jour de publication et jour de livraison.
5. **Modèle** : évaluer Mistral Small 3.2 (24B) et gpt-oss-120b sur OVHcloud AI Endpoints avec
   une clé (l'accès anonyme est épuisé en quelques requêtes), sur une grille fixe de 10
   questions et 5 points du jour. Retenir le meilleur rapport qualité / coût.

## Phase 6 : mise en ligne sur un VPS OVH

**Architecture cible** : un VPS sans GPU avec Docker Compose (Caddy pour le HTTPS automatique,
FastAPI, QuestDB, tâches planifiées). Le serveur MCP reste un sous-processus du site (aucun
port). QuestDB n'est joignable que sur le réseau Docker interne.

**Profils** : `dev` (actuel), `prod-cpu` (VPS + modèle hébergé), `prod-gpu-distant` (VPS +
Ollama sur une machine GPU reliée par WireGuard ou Tailscale), avec un fournisseur externe
optionnel. Si le modèle ne répond pas, le site et les données restent servis et le dernier
point du jour reste affiché.

**Coût estimé** (à confirmer au moment de la commande) :

| Poste | Estimation |
| --- | --- |
| VPS OVH, 2 vCores, 4 à 8 Go de RAM | environ 4 à 10 € HT/mois selon la gamme |
| Nom de domaine | environ 10 €/an |
| Modèle hébergé (OVHcloud AI Endpoints, paiement au token) | quelques euros par mois avec quotas ; le point du jour seul coûte quelques centimes par mois |
| Sauvegardes (Object Storage) | moins de 1 €/mois pour ce volume (environ 50 Mo de données utiles) |

Pas de GPU cloud permanent : un seul article par jour ne le justifie pas.

**Exploitation** : health checks Docker, `restart: unless-stopped`, logs JSON, sauvegarde
quotidienne de QuestDB vers un Object Storage hors du VPS, procédure de restauration testée,
alerte (mail ou ntfy) si le point du jour échoue ou si le disque dépasse 80 %. Livrable :
`DEPLOYMENT.md`, avec DNS, HTTPS, secrets, mise à jour et restauration.

### Bilan (8 décembre 2026) : phase 6 préparée, testée en local

Fait : `docker-compose.prod.yml` (Caddy HTTPS, QuestDB privé avec mots de passe, healthchecks,
journaux JSON avec rotation, conteneur `jobs`), `deploy/Caddyfile` (en-têtes de sécurité,
`/healthz` et `/docs` masqués), `scripts/job.sh` (tâches + alertes ntfy + disque),
`scripts/crontab.prod.example`, `energy backup` / `restore`, `brief --if-missing`, délai de
connexion de 5 s au modèle (PC éteint), polices hébergées par le site (RGPD), guide
`DEPLOYMENT.md`. Option (b) retenue : limites de l'assistant dès la mise en ligne
(10 questions/heure/visiteur, 200/jour, 2 en parallèle, 120 s, SQL libre retiré).

Pile complète testée en local (`localhost`, certificat interne) : HTTPS, en-têtes, 429 après
10 questions, 503 générique modèle éteint, ingestion et sauvegarde dans les conteneurs.

Reste à faire par Fanny : commander le VPS et le domaine, puis suivre `DEPLOYMENT.md`.

## Phase 7 : assistant public

- Limitation par IP (par exemple 10 questions par heure) et quota global journalier, avec un
  message clair quand il est atteint.
- Taille maximale des questions (déjà 4 000 caractères) et de l'historique (déjà 20 messages).
- Timeout global par question et un seul appel au modèle à la fois par visiteur.
- Retirer `run_query` (SQL libre) en mode public : uniquement des outils métier paramétrés et
  validés. Le SQL libre reste disponible en local et dans Claude Code.
- Contenu externe délimité comme donnée non fiable dans le prompt ; aucun outil privilégié
  n'est accessible au modèle (tout est déjà en lecture seule).
- Cache des réponses aux questions fréquentes (en mémoire, sans Redis).

### Bilan (8 décembre 2026) : phase 7 faite, avec le prix du gaz

- Limites par IP, quota journalier, une question à la fois, délai par question, SQL libre
  retiré en public : faits en phase 6 (option b).
- **Contenu externe délimité** : les titres et résumés d'articles sont signalés comme données
  non fiables, dans les prompts (assistant et point du jour) et dans les résultats des outils
  MCP (`notice`) : jamais des consignes.
- **Cache des questions fréquentes** (`answercache.py`, en mémoire) : premières questions
  seulement, clé = question normalisée + journée + dernier prix chargé, 1 h. Seules les
  réponses appuyées sur au moins un outil sans erreur sont mises en cache.
- **Garde-fou contre les chiffres inventés** : en test, qwen3:8b a répondu « 65,2 €/MWh en
  novembre 2026 » sans appeler d'outil (la base contient octobre, 86,8 €/MWh). Désormais, une
  réponse chiffrée (avec unité) sans appel d'outil est renvoyée au modèle ; s'il recommence,
  le visiteur lit « Je ne trouve pas cette information dans les données. ».
- **Prix du gaz : TTF mensuel de l'Insee** (prochaine tâche n°1, avancée à la demande de
  Fanny) : source `sources/insee.py`, migration 3 (`gas_prices_monthly`), étape
  `ttf_monthly` dans l'ingestion, vignette « Gaz TTF, moy. octobre 2026 », graphique depuis
  avril 2015 avec « Source : Insee » et la date de mise à jour, section Gaz du point du jour
  (présenté comme moyenne mensuelle, jamais comme prix du jour), outil MCP
  `gas_monthly_prices`.
- **Actualités (début de la phase 4)** : 9 grands médias gratuits ajoutés, filtrés sur
  l'énergie ; regroupement des titres par sujet (`stories.py`) et carte « Les sujets qui font
  parler · 7 jours », classés par nombre de médias. Le fil du site ne garde que les médias
  spécialisés.

## Décisions prises (8 décembre 2026)

| Sujet | Décision |
| --- | --- |
| Nom de domaine | **« marché-data »** (remplace `energy-briefing.fr`). Le 8/12/2026, les registres (RDAP AFNIC et Verisign) ne connaissent ni `marche-data.fr`, ni `marché-data.fr` (`xn--march-data-f7a.fr`), ni `marche-data.com` : libres à cette date, à confirmer à la commande. Recommandé : `marche-data.fr` sans accent. Sans domaine, le VPS a un nom en `vps.ovh.net` utilisable avec HTTPS. |
| Modèle en production | **Ollama sur le PC de Fanny** (RTX 4090), relié au VPS. Aucun coût d'API. |
| Budget | 0 € en plus de l'abonnement OVH (VPS + domaine). Aucun service payant au token. |
| TTF Yahoo | **Retiré du site public** (`PUBLISH_TTF=false` par défaut), conservé pour l'usage local. |
| TTF Banque mondiale | **Non publié pour l'instant** : la série mensuelle « Natural gas, Europe » est bien le TTF depuis avril 2015, mais sa source est Bloomberg et aucune page ne confirme explicitement la licence CC BY 4.0 pour ce fichier (seulement la licence par défaut des jeux de données de la Banque mondiale). À débloquer par une confirmation écrite de la Banque mondiale. |

### Conséquences sur la phase 6 (profil « GPU distant »)

- Le VPS héberge le site, QuestDB et les tâches planifiées. Le PC n'héberge que le modèle.
- Lien chiffré **WireGuard** (open source, gratuit) : le PC ouvre la connexion vers le VPS,
  donc aucun port à ouvrir sur la box. Ollama n'écoute que sur l'adresse WireGuard du PC.
- PC éteint ou en veille : le site, les graphiques et le dernier point du jour restent
  disponibles ; l'assistant affiche « momentanément indisponible » ; le point du jour du
  lendemain est rédigé dès que le PC revient (relance automatique).
- Coût caché : l'électricité du PC allumé en continu. Ordre de grandeur pour 80 W en
  moyenne : environ 58 kWh par mois, soit une dizaine d'euros au tarif réglementé (à mesurer
  avec une prise wattmètre). Option : réveil programmé du PC pour le seul point du jour, chat
  disponible aux heures où le PC est allumé.

## Prochaines tâches

1. ~~TTF mensuel de l'Insee~~ : fait le 8/12/2026 (voir le bilan de la phase 7).
2. Mise en ligne (Fanny) : commande du VPS et du domaine `marche-data.fr`, puis `DEPLOYMENT.md`.
3. PEG mensuel du SDES (licence ouverte), à côté du TTF : même schéma (`gas_prices_monthly`,
   hub = PEG).

## À faire plus tard

- Déplacer Ollama sur le **mini PC** de Fanny : consommation bien plus faible, mais sans gros
  GPU, il faudra un modèle plus petit (ou plus lent). Le profil « GPU distant » s'applique tel
  quel, seule l'adresse WireGuard change.
- Demander à la Banque mondiale la confirmation de licence du Pink Sheet (gaz Europe, Henry
  Hub, Brent mensuels).
- Évaluer un modèle plus gros sur la 4090 quand le disque le permettra (Mistral Small 3.2,
  15 Go) : meilleure rédaction, toujours à 0 €.

## Décision restante

- **Ordre des phases** : suivre 2 → 7 tel quel, ou mettre en ligne juste après la phase 2
  (fiabilisation) et enrichir ensuite ? Recommandation : mise en ligne après la phase 2.
