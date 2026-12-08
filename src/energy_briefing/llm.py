"""Appel au modèle de langage : Ollama (local, open source) par défaut, Claude en option.

Ollama fait tourner le modèle sur la machine (GPU) : aucune donnée ne sort.
LLM_PROVIDER=anthropic bascule la rédaction du point du jour sur l'API Claude
(clé ANTHROPIC_API_KEY, installer l'extra : uv sync --extra anthropic).
"""

import re

import httpx

from energy_briefing.config import settings

THINK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL)


def ollama_payload(
    messages: list[dict], tools: list[dict] | None = None, think: bool = False
) -> dict:
    payload = {
        "model": settings.ollama_model,
        "messages": messages,
        "stream": False,
        # Les modèles « qui réfléchissent » (Qwen3...) peuvent raisonner avant de répondre :
        # plus lent, mais plus rigoureux. Désactivé pour le chat, activé pour le point du jour.
        "think": think,
        "options": {"temperature": 0.2, "num_ctx": 16384},
    }
    if tools:
        payload["tools"] = tools
    return payload


def clean(text: str) -> str:
    return THINK_RE.sub("", text or "").strip()


def _ollama(system: str, user: str) -> tuple[str, str]:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    # Long délai : au premier appel, le modèle se charge en mémoire GPU.
    response = httpx.post(
        f"{settings.ollama_url}/api/chat", json=ollama_payload(messages, think=True), timeout=900
    )
    response.raise_for_status()
    return clean(response.json()["message"]["content"]), f"ollama/{settings.ollama_model}"


def _anthropic(system: str, user: str) -> tuple[str, str]:
    import anthropic  # dépendance optionnelle

    client = anthropic.Anthropic()
    response = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=4000,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    text = "\n".join(b.text for b in response.content if b.type == "text")
    return text, settings.anthropic_model


def generate(system: str, user: str) -> tuple[str, str]:
    """Renvoie (texte, nom du modèle)."""
    if settings.llm_provider == "anthropic":
        return _anthropic(system, user)
    return _ollama(system, user)
