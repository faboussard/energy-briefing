"""Ligne de commande : uv run energy <commande>.

ingest   charge les données de marché et les actualités dans QuestDB
brief    rédige le point du jour avec le modèle de langage
daily    ingest puis brief (la tâche planifiée chaque matin)
mcp      lance le serveur MCP (stdio, ou HTTP avec --http pour un client distant)
web      lance la page web
"""

import argparse
from datetime import date


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="energy", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="charger les données dans QuestDB")
    p.add_argument("--days", type=int, default=10, help="historique à (re)charger, en jours")

    p = sub.add_parser("backfill", help="charger l'historique long")
    p.add_argument("--since", type=date.fromisoformat, default=date(2015, 1, 1))

    p = sub.add_parser("brief", help="rédiger le point du jour")
    p.add_argument("--day", type=date.fromisoformat, help="AAAA-MM-JJ (défaut : aujourd'hui)")
    p.add_argument(
        "--dry-run", action="store_true", help="afficher le prompt, sans appel au modèle"
    )

    p = sub.add_parser("daily", help="ingest + brief")
    p.add_argument("--days", type=int, default=10)

    p = sub.add_parser("mcp", help="serveur MCP")
    p.add_argument("--http", action="store_true", help="transport HTTP (client MCP distant)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8001)

    p = sub.add_parser("web", help="page web")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
    # Code de sortie 1 si une étape d'ingestion échoue : la tâche planifiée peut alerter.
    failed = False

    if args.command in ("ingest", "daily"):
        from energy_briefing import ingest

        failed = ingest.run(days=args.days, log=print).failed
    if args.command == "backfill":
        from energy_briefing import ingest

        failed = ingest.backfill(args.since).failed
    if args.command in ("brief", "daily"):
        from energy_briefing import briefing
        from energy_briefing.llm import LLMUnavailable

        try:
            result = briefing.generate(getattr(args, "day", None), getattr(args, "dry_run", False))
        except LLMUnavailable as exc:
            # Les données restent chargées : seul le texte du jour manque.
            raise SystemExit(f"Point du jour non rédigé : {exc}") from exc
        print(result["content"])
        if result["model"]:
            print(f"\n— enregistré dans QuestDB ({result['model']})")
    elif args.command == "mcp":
        from energy_briefing import mcp_server

        mcp_server.run(http=args.http, host=args.host, port=args.port)
    elif args.command == "web":
        import uvicorn

        uvicorn.run("energy_briefing.web.app:app", host=args.host, port=args.port)

    if failed:
        raise SystemExit("Au moins une étape d'ingestion a échoué (détail dans ingest_runs).")


if __name__ == "__main__":
    main()
