"""Cache en mémoire des réponses de l'assistant aux questions fréquentes.

Les questions proposées sur le site (« Quel est le prix de l'électricité demain ? ») sont
posées par beaucoup de visiteurs, avec la même réponse tant que les données ne changent pas.
Les servir depuis la mémoire évite d'occuper le modèle (un seul GPU, sur le PC de Fanny) et
ne consomme pas le quota du visiteur.

Seules les premières questions d'une conversation sont mises en cache : une question de suivi
(« et la semaine dernière ? ») dépend de ce qui précède. La clé contient la journée et la
dernière donnée de prix chargée : dès que l'ingestion apporte les prix de demain, l'ancienne
réponse n'est plus servie. Pas de Redis : un seul processus web, un redémarrage vide le cache.
"""

import re
import time
from collections import OrderedDict
from collections.abc import Callable

from energy_briefing.stories import fold


def normalize(question: str) -> str:
    """« Quel est le prix de demain ? » et « quel est le prix de demain » : même question."""
    return re.sub(r"[^a-z0-9]+", " ", fold(question)).strip()


class AnswerCache:
    def __init__(
        self, ttl_s: int = 3600, max_entries: int = 200, clock: Callable[[], float] = time.monotonic
    ):
        self.ttl_s, self.max_entries, self.clock = ttl_s, max_entries, clock
        self._items: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()

    @staticmethod
    def key(history: list[dict], version: str) -> tuple | None:
        """None si la conversation n'est pas une première question (pas de cache)."""
        if len(history) != 1 or history[0]["role"] != "user":
            return None
        question = normalize(history[0]["content"])
        return (version, question) if question else None

    def get(self, key: tuple | None) -> dict | None:
        if key is None or self.ttl_s <= 0 or key not in self._items:
            return None
        stored_at, value = self._items[key]
        if self.clock() - stored_at > self.ttl_s:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    def put(self, key: tuple | None, value: dict) -> None:
        if key is None or self.ttl_s <= 0:
            return
        self._items[key] = (self.clock(), value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_entries:
            self._items.popitem(last=False)  # la moins récemment servie
