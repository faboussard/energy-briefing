"""Appel au modèle de langage : Ollama (local, open source) par défaut, Claude en option.

Ollama fait tourner le modèle sur la machine (GPU) : aucune donnée ne sort.
LLM_PROVIDER=anthropic bascule sur l'API Claude (clé ANTHROPIC_API_KEY,
installer l'extra : uv sync --extra anthropic).
"""

import re

import httpx

from energy_briefing.config import settings


def _ollama(system: str, user: str) -> tuple[str, str]:
    response = httpx.post(
        f"{settings.ollama_url}/api/chat",
        json={
            "model": settings.ollama_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "options": {"temperature": 0.3, "num_ctx": 16384},
        },
        timeout=600,  # premier appel : le modèle se charge en mémoire GPU
    )
    response.raise_for_status()
    text = response.json()["message"]["content"]
    # Certains modèles (Qwen3...) écrivent leur raisonnement entre balises <think>.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
    return text, f"ollama/{settings.ollama_model}"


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
