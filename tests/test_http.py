"""Nouvel essai avec attente croissante (sources/http.py), sur un faux serveur HTTP.

Aucun appel réseau : httpx.MockTransport répond à la place du serveur, et time.sleep est
remplacé pour noter les attentes au lieu d'attendre vraiment.
"""

import httpx
import pytest

from energy_briefing.sources import http


@pytest.fixture
def waits(monkeypatch):
    recorded: list[float] = []
    monkeypatch.setattr(http.time, "sleep", recorded.append)
    return recorded


def client(*replies):
    """Client dont le serveur renvoie les réponses données, dans l'ordre."""
    queue = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_success_without_retry(waits):
    response = http.get("https://x.test", client=client(httpx.Response(200, json={"ok": 1})))
    assert response.json() == {"ok": 1}
    assert waits == []


def test_rate_limit_then_success_doubles_the_wait(waits):
    c = client(httpx.Response(429), httpx.Response(503), httpx.Response(200))
    assert http.get("https://x.test", client=c, base_delay=5).status_code == 200
    assert waits == [5, 10]


def test_retry_after_header_is_respected(waits):
    c = client(httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200))
    http.get("https://x.test", client=c, base_delay=1)
    assert waits == [7]


def test_wait_is_capped(waits):
    c = client(*[httpx.Response(503)] * 4)
    http.get("https://x.test", client=c, attempts=4, base_delay=10, max_delay=15)
    assert waits == [10, 15, 15]


def test_gives_up_and_returns_last_error_response(waits):
    c = client(*[httpx.Response(503)] * 3)
    response = http.get("https://x.test", client=c, attempts=3)
    assert response.status_code == 503
    assert len(waits) == 2  # pas d'attente après le dernier essai


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_not_retried(waits, status):
    assert http.get("https://x.test", client=client(httpx.Response(status))).status_code == status
    assert waits == []


def test_network_errors_are_retried_then_raised(waits):
    timeout = httpx.ReadTimeout("lent")
    c = client(timeout, httpx.Response(200))
    assert http.get("https://x.test", client=c).status_code == 200

    c = client(*[httpx.ConnectError("refusé")] * 2)
    with pytest.raises(httpx.ConnectError):
        http.get("https://x.test", client=c, attempts=2)
