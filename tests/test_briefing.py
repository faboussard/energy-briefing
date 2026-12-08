"""Prompt du point du jour et garde-fou de la relecture (sans modèle ni base)."""

import pytest

from energy_briefing import briefing

TEXT = (
    "## Repli\n- **Allemagne** : le prix moyenne (262,7 €/MWh) chute de 25,5 %, "
    "selon [L'EnerGeek](https://lenergeek.com/a)."
)


@pytest.fixture
def model(monkeypatch):
    def answer(text):
        monkeypatch.setattr(briefing.llm, "generate", lambda system, user: (text, "test"))

    return answer


def test_proofreading_fixes_grammar(model):
    model(TEXT.replace("prix moyenne", "prix moyen"))
    content, status = briefing.proofread(TEXT)
    assert status == "corrected" and "le prix moyen (" in content


@pytest.mark.parametrize(
    "bad",
    [
        TEXT.replace("262,7", "267,2"),  # chiffre modifié
        TEXT.replace("25,5 %, ", ""),  # chiffre supprimé
        TEXT.replace("https://lenergeek.com/a", "https://exemple.org"),  # lien modifié
        TEXT + " Hausse de 3 % attendue.",  # chiffre ajouté
        "",
    ],
)
def test_proofreading_that_changes_facts_is_rejected(model, bad):
    model(bad)
    assert briefing.proofread(TEXT) == (TEXT, "rejected")


def test_number_format_change_is_not_a_fact_change(model):
    model(TEXT.replace("262,7", "262.7"))  # même nombre, séparateur anglais
    assert briefing.proofread(TEXT)[1] == "corrected"


def test_prompt_does_not_mention_ttf_when_unpublished(monkeypatch):
    object.__setattr__(briefing.settings, "publish_ttf", False)
    prompt = briefing.system_prompt(gas_monthly=False)
    assert "TTF" not in prompt and "n'en parle pas" in prompt


def test_prompt_presents_insee_ttf_as_a_monthly_average():
    object.__setattr__(briefing.settings, "publish_ttf", False)
    prompt = briefing.system_prompt(gas_monthly=True)
    assert "moyenne mensuelle du TTF" in prompt and "jamais comme un prix du jour" in prompt
    assert "n'en parle pas du tout" not in prompt and "non officielle" not in prompt


def test_prompt_names_gas_storage_and_drops_empty_gas():
    snapshot = {
        "date": "2026-12-08",
        "power": [],
        "gas": {},
        "gas_monthly": {},
        "storage": [{"country": "FR"}],
    }
    prompt = briefing.build_prompt(snapshot)
    assert '"gas_storage"' in prompt and '"gas"' not in prompt and "gas_monthly" not in prompt
