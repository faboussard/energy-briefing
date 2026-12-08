"""Requêtes HTTP des sources, avec nouvel essai et attente croissante (backoff exponentiel).

Les API publiques échouent souvent de façon passagère : limite de débit (429), serveur
surchargé (500, 502, 503, 504), délai dépassé, connexion coupée. Dans ces cas seulement,
on attend puis on réessaie, en doublant l'attente à chaque fois (base, 2 x base, 4 x base...)
pour laisser le serveur se rétablir au lieu de le marteler. Si le serveur indique lui-même
combien attendre (en-tête Retry-After, en secondes), on le respecte.

Les autres erreurs (400, 401, 403, 404...) ne se corrigent pas en réessayant : la réponse est
rendue tout de suite à la source, qui décide (404 d'Energy-Charts = journée absente,
erreur métier XML d'ENTSO-E...).

Pas d'aléa (jitter) dans l'attente : il sert à étaler des milliers de clients qui
réessaieraient en même temps, ce qui n'est pas notre cas (une tâche planifiée par jour).
"""

import time

import httpx

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After", "")
    return float(value) if value.isdigit() else None


def get(
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float = 60,
    attempts: int = 4,
    base_delay: float = 2.0,
    max_delay: float = 60.0,
    client: httpx.Client | None = None,
) -> httpx.Response:
    """GET avec au plus `attempts` essais ; attentes : base_delay x 1, 2, 4... (plafonnées).

    Renvoie la dernière réponse, même en erreur : à la source d'appeler raise_for_status().
    Lève l'exception réseau si le dernier essai échoue sans réponse.
    """
    owned = client is None
    client = client or httpx.Client(follow_redirects=True)
    try:
        for attempt in range(attempts):
            last = attempt == attempts - 1
            delay = min(base_delay * 2**attempt, max_delay)
            try:
                response = client.get(url, params=params, headers=headers, timeout=timeout)
            except httpx.TransportError:  # délai dépassé, connexion refusée ou coupée
                if last:
                    raise
            else:
                if response.status_code not in RETRY_STATUSES or last:
                    return response
                delay = min(_retry_after(response) or delay, max_delay)
            time.sleep(delay)
        raise AssertionError("inaccessible")  # la boucle rend ou lève toujours
    finally:
        if owned:
            client.close()
