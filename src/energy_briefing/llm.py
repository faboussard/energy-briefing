"""Appel au modèle de langage par l'API « compatible OpenAI » (/chat/completions).

C'est devenu le format standard : Ollama (local), OVHcloud AI Endpoints, Mistral, vLLM...
le parlent tous. Changer de modèle ou d'hébergeur = changer LLM_BASE_URL et LLM_MODEL,
sans toucher au code.
"""

import re

import httpx

from energy_briefing.config import settings

THINK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL)


class LLMUnavailable(RuntimeError):
    """Le modèle ne répond pas (serveur arrêté, modèle absent, quota dépassé...)."""


# Connexion : 5 s. Si le PC du modèle est éteint, le tunnel WireGuard ne répond pas du tout
# (pas de refus, les paquets se perdent) : sans ce délai court, on attendrait 15 minutes.
# Réponse : long délai, le premier appel charge le modèle en mémoire GPU.
TIMEOUT = httpx.Timeout(900, connect=5)
UNREACHABLE = (httpx.ConnectError, httpx.ConnectTimeout)


def request_body(messages: list[dict], tools: list[dict] | None, reasoning: str) -> dict:
    body = {"model": settings.llm_model, "messages": messages, "temperature": 0.2}
    if tools:
        body["tools"] = tools
    if reasoning:
        body["reasoning_effort"] = reasoning
    return body


def headers() -> dict:
    return {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}


def check(response: httpx.Response) -> dict:
    """Traduit les erreurs courantes en message lisible, renvoie le message du modèle."""
    if response.status_code == 429:
        raise LLMUnavailable("Quota du modèle dépassé, réessaie dans une minute.")
    if response.status_code in (401, 403):
        raise LLMUnavailable("Clé API du modèle absente ou invalide (LLM_API_KEY).")
    if response.status_code == 404:
        raise LLMUnavailable(
            f"Modèle {settings.llm_model} introuvable sur {settings.llm_base_url}."
        )
    response.raise_for_status()
    return response.json()["choices"][0]["message"]


def clean(text: str | None) -> str:
    # Certains modèles écrivent leur raisonnement entre balises <think> dans la réponse.
    return THINK_RE.sub("", text or "").strip()


def generate(system: str, user: str) -> tuple[str, str]:
    """Une réponse simple, sans outils. Renvoie (texte, nom du modèle)."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        response = httpx.post(
            f"{settings.llm_base_url}/chat/completions",
            json=request_body(messages, None, settings.llm_reasoning_brief),
            headers=headers(),
            timeout=TIMEOUT,
        )
    except UNREACHABLE as exc:
        raise LLMUnavailable(f"Le modèle ne répond pas sur {settings.llm_base_url}.") from exc
    return clean(check(response).get("content")), settings.llm_model
