"""Flux temps réel du bitcoin : WebSocket des plateformes -> QuestDB, en continu.

Lancer :  uv run energy stream   (service permanent ; en production, conteneur « stream »)

Trois plateformes publient gratuitement, sans clé, chaque transaction en direct :
Kraken, Coinbase et Bitstamp. Kraken publie aussi chaque changement du meilleur prix
acheteur et vendeur de son carnet d'ordres (« BBO », best bid and offer) : des dizaines de
messages par seconde, plusieurs millions de lignes par jour.

Chaîne de traitement (outils libres seulement) :
1. une connexion WebSocket par plateforme (bibliothèque websockets), reconnectée seule avec
   une attente croissante si elle tombe ou reste muette ;
2. chaque message est converti en ligne normalisée (plateforme, paire, prix, quantité...) ;
3. les lignes sont envoyées à QuestDB par lots, une fois par seconde, par le protocole ILP
   (le plus rapide pour écrire des séries temporelles) sur une connexion gardée ouverte ;
4. QuestDB tient à jour les vues matérialisées (bougies d'une minute, écart achat-vente) et
   supprime seul les données brutes trop anciennes (TTL) ; energy ingest convertit les
   journées passées au format Parquet (archive.py).

Si QuestDB est indisponible, les lignes restent en mémoire (jusqu'à MAX_BUFFER) et repartent
au lot suivant : un redémarrage de la base ne perd rien de ce qui a été reçu.
"""

import asyncio
import contextlib
import json
import signal
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import websockets
from questdb import Sender

from energy_briefing import db
from energy_briefing.config import settings

PAIRS = ("BTC-USD", "BTC-EUR")
FLUSH_S = 1.0
STATS_S = 60.0
MAX_BUFFER = 500_000  # lignes gardées en mémoire si QuestDB ne répond plus (~100 Mo)

Rows = tuple[list[dict], list[dict]]  # (transactions, meilleurs prix)


def _iso(text: str) -> datetime:
    """« 2026-12-14T14:22:41.399982Z » -> datetime UTC."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def _trade(ts, venue, pair, side, price, qty, trade_id) -> dict:
    return {
        "ts": ts,
        "venue": venue,
        "pair": pair,
        "side": side,
        "price": float(price),
        "qty": float(qty),
        "trade_id": int(trade_id),
    }


# --- Kraken (API WebSocket v2) ---------------------------------------------------------------
# Paires notées « BTC/USD ». side = sens de l'ordre qui a déclenché la transaction (taker).


def kraken_parse(msg: dict) -> Rows:
    channel = msg.get("channel")
    if msg.get("type") not in ("update", "snapshot"):
        return [], []
    if channel == "trade":
        trades = [
            _trade(
                _iso(t["timestamp"]),
                "kraken",
                t["symbol"].replace("/", "-"),
                t["side"],
                t["price"],
                t["qty"],
                t["trade_id"],
            )
            for t in msg["data"]
        ]
        return trades, []
    if channel == "ticker":
        quotes = [
            {
                "ts": _iso(q["timestamp"]),
                "venue": "kraken",
                "pair": q["symbol"].replace("/", "-"),
                "bid": float(q["bid"]),
                "bid_qty": float(q["bid_qty"]),
                "ask": float(q["ask"]),
                "ask_qty": float(q["ask_qty"]),
            }
            for q in msg["data"]
            if q.get("timestamp")  # le premier instantané n'est pas toujours horodaté
        ]
        return [], quotes
    return [], []


KRAKEN_SUBSCRIBE = [
    {
        "method": "subscribe",
        "params": {"channel": "trade", "symbol": [p.replace("-", "/") for p in PAIRS]},
    },
    {
        "method": "subscribe",
        "params": {
            "channel": "ticker",
            "symbol": [p.replace("-", "/") for p in PAIRS],
            "event_trigger": "bbo",  # un message à chaque changement du meilleur prix
        },
    },
]


# --- Coinbase Exchange -----------------------------------------------------------------------
# Canal « matches » : une transaction par message. side y est le sens de l'ordre qui attendait
# dans le carnet (maker) : on l'inverse pour garder la même convention que Kraken (taker).
# Canal « heartbeat » : un battement par seconde, pour détecter une connexion muette.


def coinbase_parse(msg: dict) -> Rows:
    if msg.get("type") not in ("match", "last_match"):
        return [], []
    taker = "sell" if msg["side"] == "buy" else "buy"
    trade = _trade(
        _iso(msg["time"]),
        "coinbase",
        msg["product_id"],
        taker,
        msg["price"],
        msg["size"],
        msg["trade_id"],
    )
    return [trade], []


COINBASE_SUBSCRIBE = [
    {"type": "subscribe", "product_ids": list(PAIRS), "channels": ["matches", "heartbeat"]}
]


# --- Bitstamp --------------------------------------------------------------------------------
# Canal « live_trades_btcusd » ; type 0 = achat, 1 = vente (taker) ; horodatage en µs.


def bitstamp_parse(msg: dict) -> Rows:
    if msg.get("event") != "trade":
        return [], []
    data = msg["data"]
    pair = msg["channel"].removeprefix("live_trades_").upper()
    pair = f"{pair[:3]}-{pair[3:]}"
    ts = datetime.fromtimestamp(int(data["microtimestamp"]) / 1_000_000, UTC)
    side = "buy" if data["type"] == 0 else "sell"
    return [_trade(ts, "bitstamp", pair, side, data["price"], data["amount"], data["id"])], []


BITSTAMP_SUBSCRIBE = [
    {"event": "bts:subscribe", "data": {"channel": f"live_trades_{p.replace('-', '').lower()}"}}
    for p in PAIRS
]


@dataclass(frozen=True)
class Venue:
    name: str
    url: str
    subscribe: list[dict]
    parse: Callable[[dict], Rows]
    # Sans message pendant ce délai (s), la connexion est jugée morte et rouverte. Kraken et
    # Coinbase envoient des battements réguliers ; Bitstamp non, et BTC/EUR peut y rester
    # calme plusieurs minutes la nuit.
    silence_s: float


VENUES = [
    Venue("kraken", "wss://ws.kraken.com/v2", KRAKEN_SUBSCRIBE, kraken_parse, 30),
    Venue(
        "coinbase", "wss://ws-feed.exchange.coinbase.com", COINBASE_SUBSCRIBE, coinbase_parse, 30
    ),
    Venue("bitstamp", "wss://ws.bitstamp.net", BITSTAMP_SUBSCRIBE, bitstamp_parse, 600),
]


@dataclass
class Buffer:
    """Lignes reçues, en attente d'écriture, et compteurs pour le journal."""

    trades: list[dict] = field(default_factory=list)
    quotes: list[dict] = field(default_factory=list)
    received: Counter = field(default_factory=Counter)
    written: int = 0
    dropped: int = 0
    rejected: int = 0  # messages illisibles (format inattendu)

    def add(self, venue: str, rows: Rows) -> None:
        trades, quotes = rows
        if len(self.trades) + len(self.quotes) >= MAX_BUFFER:
            self.dropped += len(trades) + len(quotes)
            return
        self.trades += trades
        self.quotes += quotes
        self.received[f"{venue} transactions"] += len(trades)
        self.received[f"{venue} carnet"] += len(quotes)


class Writer:
    """Écrivain ILP gardé ouvert (une connexion HTTP réutilisée), rouvert après une erreur."""

    def __init__(self) -> None:
        self._sender: Sender | None = None

    def _open(self) -> Sender:
        conf = (
            f"http::addr={settings.qdb_host}:{settings.qdb_http_port};"
            f"username={settings.qdb_admin_user};password={settings.qdb_admin_password};"
            "auto_flush=off;"
        )
        sender = Sender.from_conf(conf)
        sender.establish()
        return sender

    def write(self, trades: list[dict], quotes: list[dict]) -> None:
        if self._sender is None:
            self._sender = self._open()
        s = self._sender
        try:
            for r in trades:
                s.row(
                    "crypto_trades",
                    symbols={"venue": r["venue"], "pair": r["pair"], "side": r["side"]},
                    columns={"price": r["price"], "qty": r["qty"], "trade_id": r["trade_id"]},
                    at=r["ts"],
                )
            for r in quotes:
                s.row(
                    "crypto_quotes",
                    symbols={"venue": r["venue"], "pair": r["pair"]},
                    columns={k: r[k] for k in ("bid", "bid_qty", "ask", "ask_qty")},
                    at=r["ts"],
                )
            s.flush()
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._sender is not None:
            with contextlib.suppress(Exception):
                self._sender.close(flush=False)
            self._sender = None


async def run_venue(venue: Venue, buffer: Buffer, stop: asyncio.Event, log) -> None:
    """Une plateforme : connexion, abonnement, lecture ; reconnexion avec attente croissante."""
    delay = 1.0
    while not stop.is_set():
        try:
            async with websockets.connect(venue.url, open_timeout=15, max_size=2**22) as ws:
                for message in venue.subscribe:
                    await ws.send(json.dumps(message))
                log(f"{venue.name} : connecté")
                delay = 1.0
                while not stop.is_set():
                    raw = await asyncio.wait_for(ws.recv(), timeout=venue.silence_s)
                    try:
                        buffer.add(venue.name, venue.parse(json.loads(raw)))
                    except (KeyError, ValueError, TypeError):  # format inattendu : on ignore
                        buffer.rejected += 1
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            log(
                f"{venue.name} : connexion perdue ({type(exc).__name__}), nouvel essai dans "
                f"{delay:.0f} s"
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - imprévu : on le note et on se reconnecte
            log(f"{venue.name} : erreur inattendue {type(exc).__name__} : {exc}")
        if not stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=delay)
            delay = min(delay * 2, 60)


async def run_writer(buffer: Buffer, writer: Writer, stop: asyncio.Event, log) -> None:
    """Écrit le contenu du tampon toutes les FLUSH_S secondes ; garde les lignes en cas d'échec."""
    last_stats, last_error = time.monotonic(), ""
    while True:
        stopping = stop.is_set()
        trades, quotes = buffer.trades, buffer.quotes
        buffer.trades, buffer.quotes = [], []
        if trades or quotes:
            try:
                await asyncio.to_thread(writer.write, trades, quotes)
                buffer.written += len(trades) + len(quotes)
                last_error = ""
            except Exception as exc:  # noqa: BLE001 - base indisponible : on réessaie
                # Remises en tête du tampon, dans l'ordre (dans la limite de MAX_BUFFER).
                buffer.trades[:0], buffer.quotes[:0] = trades, quotes
                excess = len(buffer.trades) + len(buffer.quotes) - MAX_BUFFER
                if excess > 0:
                    del buffer.quotes[: min(excess, len(buffer.quotes))]
                    buffer.dropped += excess
                if str(exc) != last_error:  # une ligne par panne, pas une par seconde
                    log(f"QuestDB indisponible, lignes gardées en mémoire : {exc}")
                    last_error = str(exc)
        if stopping:
            return
        if time.monotonic() - last_stats >= STATS_S:
            parts = ", ".join(f"{k} {v}" for k, v in sorted(buffer.received.items()))
            log(
                f"dernière minute : {parts or 'rien reçu'} ; écrit depuis le début : "
                f"{buffer.written} ; perdu : {buffer.dropped} ; illisible : {buffer.rejected}"
            )
            buffer.received.clear()
            last_stats = time.monotonic()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=FLUSH_S)


async def run(venues: list[Venue] = VENUES, log=print) -> None:
    """Lance toutes les plateformes et l'écrivain ; s'arrête proprement sur SIGINT / SIGTERM
    (docker stop) après un dernier lot."""
    await asyncio.to_thread(db.migrate, log=log)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows
            loop.add_signal_handler(sig, stop.set)
    buffer, writer = Buffer(), Writer()
    log(
        f"flux bitcoin : {', '.join(v.name for v in venues)} -> QuestDB "
        f"({settings.qdb_host}:{settings.qdb_http_port})"
    )
    readers = [asyncio.create_task(run_venue(v, buffer, stop, log)) for v in venues]
    writing = asyncio.create_task(run_writer(buffer, writer, stop, log))
    try:
        await stop.wait()
        # Une connexion calme (Bitstamp la nuit) attendrait jusqu'à 10 min : on l'interrompt,
        # puis l'écrivain envoie le dernier lot (docker stop laisse 10 s avant de tuer).
        for task in readers:
            task.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        await writing
    finally:
        writer.close()
        log(f"flux arrêté ; lignes écrites : {buffer.written}")
