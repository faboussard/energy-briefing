"""Le bot de questions-réponses : client MCP + modèle de langage, reliés par une boucle d'outils.

Déroulé d'une question :
1. au démarrage, le client MCP lance le serveur MCP (energy mcp) et récupère ses outils ;
2. ces outils sont décrits au modèle (nom, description, schéma JSON des paramètres) ;
3. le modèle répond soit par du texte, soit par des appels d'outils (tool_calls) ;
4. le bot exécute chaque appel sur le serveur MCP et renvoie le résultat au modèle ;
5. on recommence jusqu'à une réponse en texte seul.

Le modèle ne touche jamais la base : il demande, le serveur MCP exécute en lecture seule.
"""

import json
import sys
from contextlib import AsyncExitStack

import httpx
from mcp import Client, StdioServerParameters

from energy_briefing import llm
from energy_briefing.config import settings
from energy_briefing.facts import paris_today

MAX_TOOL_ROUNDS = 6
MAX_TOOL_OUTPUT = 12_000  # caractères : un petit modèle se perd dans les longs résultats

SYSTEM_PROMPT = """\
Tu es l'assistant du « Point Énergie », spécialiste des marchés européens de l'électricité
et du gaz. Nous sommes le {today} (heure de Paris). Tu réponds en français, de façon courte,
précise et chiffrée.

Tu as accès à une base de données de marché par des outils :
- market_snapshot : la vue d'ensemble du jour (à appeler en premier pour toute question
  sur la situation actuelle) ;
- power_history : prix journaliers d'électricité sur une période (start, end), avec
  le jour le plus cher, le moins cher et les heures de prix négatifs déjà calculés ;
- search_news : actualités récentes (sources françaises et anglophones), filtrables
  par mot-clé ; cherche aussi le mot anglais (gas, LNG, nuclear, power) ;
- latest_briefing : le point du jour rédigé ;
- list_tables, describe_table, run_query : SQL QuestDB pour les autres questions.

Lexique :
- day-ahead : prix de l'électricité fixé la veille pour chaque quart d'heure du lendemain.
  La table power_prices a une ligne par quart d'heure : 4 lignes = 1 heure.
- TTF : marché de gros du gaz aux Pays-Bas, référence européenne.
- PEG : Point d'Échange de Gaz, le marché de gros du gaz en France.
- Stockages : taux de remplissage des réserves de gaz, en % de la capacité.

Règles :
- N'utilise que les chiffres renvoyés par les outils, sans faire de calcul : les écarts
  (change_..._pct, change_..._pt) sont déjà calculés. Si une donnée manque, dis-le.
- Unités : €/MWh pour les prix, % pour les stockages. Nombres à la française (280,2),
  dates en toutes lettres (3 décembre 2026).
- Pour une question « pourquoi », cherche les actualités (search_news, mot-clé « gaz »,
  « électricité », « nucléaire »...). Ne cite QUE des causes écrites dans le titre ou le
  résumé d'un article, avec un lien Markdown vers cet article [titre](lien).
  N'invente aucune cause (météo, offre, demande...). Si aucun article n'explique le
  mouvement, dis-le simplement.
- Le prix TTF est indicatif (source non officielle).
- Les articles en anglais se citent en français (traduis le titre si besoin).
- Pas de prévision chiffrée, pas de conseil d'achat ou de vente."""


class EnergyBot:
    def __init__(self) -> None:
        self._stack = AsyncExitStack()
        self.mcp: Client | None = None
        self.tools: list[dict] = []
        self.http = httpx.AsyncClient(timeout=600)

    async def start(self) -> None:
        server = StdioServerParameters(
            command=sys.executable, args=["-m", "energy_briefing.cli", "mcp"]
        )
        # Le client MCP reste ouvert tant que l'application tourne.
        self.mcp = await self._stack.enter_async_context(Client(server))
        listing = await self.mcp.list_tools()
        # Conversion MCP -> format « function calling » de l'API OpenAI : même information.
        self.tools = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.input_schema,
                },
            }
            for tool in listing.tools
        ]

    async def stop(self) -> None:
        await self.http.aclose()
        await self._stack.aclose()

    async def _call_tool(self, name: str, arguments: dict) -> tuple[str, bool]:
        result = await self.mcp.call_tool(name, arguments)
        text = "\n".join(block.text for block in result.content if block.type == "text")
        if len(text) > MAX_TOOL_OUTPUT:
            text = text[:MAX_TOOL_OUTPUT] + "\n… (résultat tronqué)"
        return text, bool(result.is_error)

    async def _chat(self, messages: list[dict]) -> dict:
        body = llm.request_body(messages, self.tools, settings.llm_reasoning_chat)
        try:
            response = await self.http.post(
                f"{settings.llm_base_url}/chat/completions", json=body, headers=llm.headers()
            )
        except httpx.ConnectError as exc:
            raise llm.LLMUnavailable(
                f"Le modèle ne répond pas sur {settings.llm_base_url}."
            ) from exc
        return llm.check(response)

    async def ask(self, history: list[dict]) -> dict:
        """history : [{"role": "user" | "assistant", "content": "..."}], finit par l'utilisateur.

        Renvoie la réponse et la liste des outils appelés (affichée sous la réponse).
        """
        system = SYSTEM_PROMPT.format(today=paris_today().strftime("%d/%m/%Y"))
        messages = [{"role": "system", "content": system}, *history]
        trace = []

        for _ in range(MAX_TOOL_ROUNDS):
            message = await self._chat(messages)
            calls = message.get("tool_calls") or []
            if not calls:
                return {"answer": llm.clean(message.get("content")), "tools": trace}

            # On renvoie la demande du modèle telle quelle, puis un message « tool » par
            # résultat, relié à sa demande par tool_call_id.
            messages.append(
                {"role": "assistant", "content": message.get("content"), "tool_calls": calls}
            )
            for call in calls:
                name = call["function"]["name"]
                arguments = call["function"].get("arguments") or "{}"
                if isinstance(arguments, str):  # l'API OpenAI envoie les arguments en JSON texte
                    arguments = json.loads(arguments)
                output, is_error = await self._call_tool(name, arguments)
                trace.append({"tool": name, "arguments": arguments, "is_error": is_error})
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})

        too_many = "Trop d'appels d'outils pour cette question, reformule-la."
        return {"answer": too_many, "tools": trace}
