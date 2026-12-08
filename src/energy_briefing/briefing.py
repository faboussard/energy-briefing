"""Le point du jour : chiffres calculés (facts.py) + actualités -> texte rédigé par le modèle."""

import json
from datetime import UTC, date, datetime

from energy_briefing import db, facts, llm

SYSTEM_PROMPT = """\
Tu es analyste des marchés de l'énergie (électricité et gaz) pour un public de professionnels
français. Tu rédiges le point quotidien en français, en Markdown, en 250 à 400 mots.

Structure imposée :
## <un titre informatif d'une ligne>
**L'essentiel** : trois puces courtes.
### Électricité
### Gaz (les stockages de gaz, et le prix TTF seulement s'il est fourni)
### À surveiller

Règles :
- Utilise UNIQUEMENT les chiffres fournis dans les données, sans en calculer de nouveaux :
  les écarts (change_..._pct en %, change_..._pt en points) sont déjà calculés.
  Unité : €/MWh. Écris les nombres à la française (280,2 €/MWh ; -11,7 %).
  Un prix s'écrit sans signe (280,2 €/MWh) ; seules les variations ont un signe (-11,7 %).
- Les prix d'électricité sont les prix day-ahead (fixés la veille pour le lendemain).
  Si les prix de demain sont fournis, commente-les : c'est l'information la plus fraîche.
- Tu ne relies une actualité à un mouvement de prix QUE si l'article parle du même produit
  (électricité ou gaz) et du même sens (hausse ou baisse). Présente-le comme une explication
  possible (« ce repli peut refléter… ») avec un lien Markdown [titre](lien) vers l'article.
- N'invente aucune cause (demande, météo, nucléaire, éolien, géopolitique…) absente des
  actualités. Sans article qui explique un mouvement, décris le mouvement sans l'expliquer.
- Si une donnée manque (stockages, prix de demain), ne la mentionne pas.
- Si un prix TTF est fourni, il est indicatif (source non officielle) : précise-le une fois.
- Aucune prévision chiffrée, aucun conseil d'achat ou de vente."""


def build_prompt(snapshot: dict) -> str:
    data = json.dumps(snapshot, ensure_ascii=False, indent=1, default=str)
    return f"Date du point : {snapshot['date']}.\n\nDonnées du jour (JSON) :\n{data}"


def generate(day: date | None = None, dry_run: bool = False) -> dict:
    snapshot = facts.snapshot(day)
    prompt = build_prompt(snapshot)
    if dry_run:
        return {"date": snapshot["date"], "model": None, "content": prompt}

    content, model = llm.generate(SYSTEM_PROMPT, prompt)
    d = date.fromisoformat(snapshot["date"])
    db.write_rows(
        "briefings",
        [
            {
                "ts": datetime(d.year, d.month, d.day, tzinfo=UTC),
                "model": model,
                "created_at": datetime.now(UTC),
                "content": content,
                "facts": json.dumps(snapshot, ensure_ascii=False, default=str),
            }
        ],
        symbols=("model",),
    )
    return {"date": snapshot["date"], "model": model, "content": content}


def latest(day: date | None = None) -> dict | None:
    """Le point du jour demandé, ou le plus récent."""
    if day:
        rows = db.query(
            "SELECT ts, model, created_at, content FROM briefings WHERE ts = %s",
            (datetime(day.year, day.month, day.day),),
        )
    else:
        rows = db.query(
            "SELECT ts, model, created_at, content FROM briefings ORDER BY ts DESC LIMIT 1"
        )
    if not rows:
        return None
    r = rows[0]
    return {
        "date": r["ts"].date().isoformat(),
        "model": r["model"],
        "created_at": r["created_at"].replace(tzinfo=UTC).isoformat(),
        "content": r["content"],
    }
