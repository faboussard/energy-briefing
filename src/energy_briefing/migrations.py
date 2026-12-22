"""Migrations du schéma QuestDB : la liste ordonnée de toutes les évolutions de la base.

Pourquoi : `CREATE TABLE IF NOT EXISTS` crée une table absente mais ne modifie jamais une
table existante. Ajouter une colonne demandait donc un `DROP TABLE` (perte des données).
Ici, chaque évolution est une migration numérotée ; la table `schema_migrations` mémorise
celles déjà appliquées et `db.migrate()` n'exécute que les nouvelles, dans l'ordre.

Règles :
- ne jamais modifier une migration déjà livrée : en ajouter une nouvelle à la fin ;
- écrire chaque instruction de façon rejouable : `CREATE TABLE IF NOT EXISTS`, et
  `AddColumn(...)` pour ajouter une colonne. QuestDB n'a pas de transaction sur le DDL : si
  une migration s'arrête au milieu, elle est rejouée en entier au lancement suivant, et ses
  premières instructions ne doivent pas échouer.
- ne pas écrire `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` : sur une table WAL, QuestDB 10.2
  le refuse quand la colonne existe déjà (« statement is either no-op... »). AddColumn
  vérifie d'abord la liste des colonnes.

La migration 1 reprend le schéma d'origine : sur une base existante, elle ne change rien et
sert seulement de point de départ à l'historique.
"""

from typing import NamedTuple


class AddColumn(NamedTuple):
    """Ajoute une colonne si elle n'existe pas. Ex. : AddColumn("news", "theme", "SYMBOL")."""

    table: str
    column: str
    type: str


# (numéro, description, instructions : SQL ou AddColumn)
MIGRATIONS: list[tuple[int, str, list[str | AddColumn]]] = [
    (
        1,
        "tables initiales",
        [
            """
            CREATE TABLE IF NOT EXISTS power_prices (
                ts TIMESTAMP,
                zone SYMBOL,
                price_eur_mwh DOUBLE,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY MONTH WAL
            DEDUP UPSERT KEYS(ts, zone)
            """,
            """
            CREATE TABLE IF NOT EXISTS gas_prices (
                ts TIMESTAMP,
                contract SYMBOL,
                open DOUBLE,
                high DOUBLE,
                low DOUBLE,
                close DOUBLE,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, contract)
            """,
            """
            CREATE TABLE IF NOT EXISTS gas_storage (
                ts TIMESTAMP,
                country SYMBOL,
                full_pct DOUBLE,
                gas_twh DOUBLE,
                injection_gwh DOUBLE,
                withdrawal_gwh DOUBLE,
                trend_pct DOUBLE,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, country)
            """,
            """
            CREATE TABLE IF NOT EXISTS news (
                ts TIMESTAMP,
                source SYMBOL,
                lang SYMBOL,
                title VARCHAR,
                link VARCHAR,
                summary VARCHAR
            ) TIMESTAMP(ts) PARTITION BY MONTH WAL
            DEDUP UPSERT KEYS(ts, link)
            """,
            """
            CREATE TABLE IF NOT EXISTS briefings (
                ts TIMESTAMP,
                model SYMBOL,
                created_at TIMESTAMP,
                content VARCHAR,
                facts VARCHAR
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts)
            """,
        ],
    ),
    (
        2,
        "journal des ingestions",
        [
            # Une ligne par étape d'ingestion (une source, une zone ou un pays, une période).
            # period_start / period_end : journées calendaires demandées (à minuit), incluses.
            # status : ok, partial (quelques flux RSS en échec), error, skipped (clé absente).
            """
            CREATE TABLE IF NOT EXISTS ingest_runs (
                ts TIMESTAMP,
                command SYMBOL,
                dataset SYMBOL,
                source SYMBOL,
                period_start TIMESTAMP,
                period_end TIMESTAMP,
                rows_written LONG,
                duration_s DOUBLE,
                status SYMBOL,
                message VARCHAR
            ) TIMESTAMP(ts) PARTITION BY MONTH WAL
            DEDUP UPSERT KEYS(ts, dataset)
            """,
        ],
    ),
    (
        3,
        "prix du gaz mensuels (Insee)",
        [
            # Une ligne par mois et par marché : ts = 1er du mois, price = moyenne du mois
            # (€/MWh), updated = date de mise à jour de la série chez l'éditeur (à afficher
            # avec la source). Table distincte de gas_prices : une moyenne mensuelle ne se
            # mélange pas avec des cours quotidiens.
            """
            CREATE TABLE IF NOT EXISTS gas_prices_monthly (
                ts TIMESTAMP,
                hub SYMBOL,
                price DOUBLE,
                updated TIMESTAMP,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, hub)
            """,
        ],
    ),
    (
        4,
        "bitcoin (flux temps réel, cours quotidien) et ETF",
        [
            # Chaque transaction reçue en direct des plateformes (stream.py). Volume : de
            # l'ordre de 100 000 lignes par jour. Partition par jour et TTL : QuestDB supprime
            # seul les journées de plus de 30 jours ; les bougies d'une minute (vue
            # matérialisée ci-dessous) restent. trade_id : numéro de la transaction chez la
            # plateforme, pour ne pas doubler une transaction renvoyée après une reconnexion.
            """
            CREATE TABLE IF NOT EXISTS crypto_trades (
                ts TIMESTAMP,
                venue SYMBOL,
                pair SYMBOL,
                side SYMBOL,
                price DOUBLE,
                qty DOUBLE,
                trade_id LONG
            ) TIMESTAMP(ts) PARTITION BY DAY TTL 30 DAYS WAL
            DEDUP UPSERT KEYS(ts, venue, pair, trade_id)
            """,
            # Meilleur prix acheteur (bid) et vendeur (ask) du carnet d'ordres, à chaque
            # changement : des dizaines de lignes par seconde, plusieurs millions par jour.
            # Pas de déduplication (coûteuse à ce débit, et sans objet : pas de renvoi).
            """
            CREATE TABLE IF NOT EXISTS crypto_quotes (
                ts TIMESTAMP,
                venue SYMBOL,
                pair SYMBOL,
                bid DOUBLE,
                bid_qty DOUBLE,
                ask DOUBLE,
                ask_qty DOUBLE
            ) TIMESTAMP(ts) PARTITION BY DAY TTL 7 DAYS WAL
            """,
            # Vues matérialisées : QuestDB tient ces agrégats à jour à chaque écriture, le site
            # lit 1 440 lignes par jour et par plateforme au lieu de millions. On garde la
            # somme prix x quantité (notional) plutôt que le prix moyen pondéré : elle
            # s'additionne, donc se ré-agrège à toute échelle (5 min, 1 h, 1 jour).
            """
            CREATE MATERIALIZED VIEW IF NOT EXISTS crypto_trades_1m AS (
                SELECT ts, venue, pair,
                       first(price) open, max(price) high, min(price) low, last(price) close,
                       sum(qty) volume, sum(price * qty) notional, count() trades
                FROM crypto_trades
                SAMPLE BY 1m
            ) PARTITION BY MONTH
            """,
            """
            CREATE MATERIALIZED VIEW IF NOT EXISTS crypto_quotes_1m AS (
                SELECT ts, venue, pair,
                       avg((ask - bid) / ((ask + bid) / 2) * 10000) spread_bps,
                       last((ask + bid) / 2) mid,
                       count() updates
                FROM crypto_quotes
                SAMPLE BY 1m
            ) PARTITION BY MONTH
            """,
            # Cours quotidien (CoinGecko) : l'historique d'un an, et la référence quand le
            # flux est arrêté. currency : EUR ou USD.
            """
            CREATE TABLE IF NOT EXISTS crypto_daily (
                ts TIMESTAMP,
                asset SYMBOL,
                currency SYMBOL,
                price DOUBLE,
                market_cap DOUBLE,
                volume DOUBLE,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, asset, currency)
            """,
            # Clôture quotidienne des ETF suivis (sources/yahoo_etf.py), dans leur devise.
            """
            CREATE TABLE IF NOT EXISTS etf_prices (
                ts TIMESTAMP,
                symbol SYMBOL,
                close DOUBLE,
                currency SYMBOL,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, symbol)
            """,
        ],
    ),
    (
        5,
        "matières premières (or)",
        [
            # Clôture quotidienne des matières premières suivies (sources/yahoo_etf.py,
            # COMMODITIES) : l'or pour commencer. Table à part des ETF : ce ne sont pas des
            # fonds, et l'assistant ne doit pas les mélanger dans une moyenne.
            """
            CREATE TABLE IF NOT EXISTS commodity_prices (
                ts TIMESTAMP,
                symbol SYMBOL,
                close DOUBLE,
                currency SYMBOL,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, symbol)
            """,
        ],
    ),
    (
        6,
        "prix hebdomadaires des céréales françaises (Commission européenne)",
        [
            """
            CREATE TABLE IF NOT EXISTS cereal_prices (
                ts TIMESTAMP,
                product SYMBOL,
                market SYMBOL,
                price_eur_t DOUBLE,
                updated TIMESTAMP,
                source SYMBOL
            ) TIMESTAMP(ts) PARTITION BY YEAR WAL
            DEDUP UPSERT KEYS(ts, product, market)
            """,
        ],
    ),
]

# Table sans horodatage désigné, donc sans WAL : une insertion y est visible immédiatement
# (une table WAL applique les écritures en différé, de l'ordre de la milliseconde).
BOOKKEEPING = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INT,
    name VARCHAR,
    applied_at TIMESTAMP
)
"""
