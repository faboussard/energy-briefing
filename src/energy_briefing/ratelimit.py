"""Limites de l'assistant public : la carte graphique est partagée par tous les visiteurs.

Quatre garde-fous, vérifiés avant d'appeler le modèle :
- par adresse IP : au plus N questions par heure (fenêtre glissante) ;
- par adresse IP : une seule question à la fois (pas de rafale en parallèle) ;
- pour tout le site : au plus N questions par jour (journée de Paris) ;
- pour tout le site : au plus N questions traitées en même temps ; au-delà, on refuse tout de
  suite au lieu de faire attendre (le modèle local traite les questions une par une).

Tout est en mémoire : pas de Redis pour un seul serveur. Un redémarrage remet les compteurs
à zéro, ce qui est acceptable ici.
"""

import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date

HOUR = 3600.0


class Limited(Exception):
    """Question refusée : message pour le visiteur et délai conseillé (en secondes)."""

    def __init__(self, message: str, retry_after: int) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


class ChatLimiter:
    def __init__(
        self,
        per_ip_per_hour: int,
        daily_quota: int,
        max_concurrent: int,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] | None = None,
    ) -> None:
        from energy_briefing.facts import paris_today

        self.per_ip_per_hour = per_ip_per_hour
        self.daily_quota = daily_quota
        self.max_concurrent = max_concurrent
        self.clock = clock
        self.today = today or paris_today
        self.hits: dict[str, deque[float]] = {}
        self.busy: set[str] = set()
        self.day: date | None = None
        self.day_count = 0

    def _check(self, ip: str) -> None:
        now = self.clock()
        if self.today() != self.day:
            self.day, self.day_count = self.today(), 0
        if len(self.hits) > 10_000:  # ménage : adresses sans question depuis une heure
            self.hits = {k: v for k, v in self.hits.items() if v and now - v[-1] < HOUR}
        recent = self.hits.setdefault(ip, deque())
        while recent and now - recent[0] >= HOUR:
            recent.popleft()

        if ip in self.busy:
            raise Limited("Une question est déjà en cours : attends sa réponse.", 10)
        if len(recent) >= self.per_ip_per_hour:
            wait = int(HOUR - (now - recent[0])) + 1
            raise Limited(
                f"Limite de {self.per_ip_per_hour} questions par heure atteinte : "
                f"réessaie dans {wait // 60 + 1} min.",
                wait,
            )
        if self.day_count >= self.daily_quota:
            raise Limited(
                "L'assistant a atteint son quota de questions pour aujourd'hui : "
                "reviens demain. Les données et le point du jour restent disponibles.",
                3600,
            )
        if len(self.busy) >= self.max_concurrent:
            raise Limited("L'assistant est très sollicité : réessaie dans une minute.", 60)
        recent.append(now)
        self.day_count += 1

    @asynccontextmanager
    async def slot(self, ip: str) -> AsyncIterator[None]:
        """Réserve une place pour la question de `ip`, ou lève Limited."""
        self._check(ip)
        self.busy.add(ip)
        try:
            yield
        finally:
            self.busy.discard(ip)
