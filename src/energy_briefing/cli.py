"""Ligne de commande : uv run energy <commande>.

ingest   charge les données de marché et les actualités dans QuestDB
brief    rédige le point du jour avec le modèle de langage
daily    ingest puis brief (la tâche planifiée chaque matin)
backup   sauvegarde les données non rechargeables (points du jour, actualités, journal)
restore  les recharge depuis une sauvegarde
mcp      lance le serveur MCP (stdio, ou HTTP avec --http pour un client distant)
stream   flux temps réel du bitcoin (WebSocket des plateformes -> QuestDB), en continu
web      lance la page web
"""

import argparse
from datetime import date
from pathlib import Path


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
    p.add_argument(
        "--if-missing",
        action="store_true",
        help="ne rien faire si le point du jour existe déjà (relance horaire si le PC dormait)",
    )

    p = sub.add_parser("backup", help="sauvegarder points du jour, actualités et journal")
    p.add_argument("--dir", type=Path, default=Path("backups"))
    p.add_argument("--keep", type=int, default=14, help="nombre de sauvegardes gardées")

    p = sub.add_parser("restore", help="restaurer une sauvegarde (après energy backfill)")
    p.add_argument("source", type=Path, help="dossier de la sauvegarde, ex. backups/2026-12-08")

    p = sub.add_parser("daily", help="ingest + brief")
    p.add_argument("--days", type=int, default=10)

    p = sub.add_parser("mcp", help="serveur MCP")
    p.add_argument("--http", action="store_true", help="transport HTTP (client MCP distant)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8001)

    sub.add_parser("stream", help="flux temps réel du bitcoin vers QuestDB (service permanent)")

    p = sub.add_parser("web", help="page web")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument(
        "--behind-proxy",
        action="store_true",
        help="lire l'adresse du visiteur dans X-Forwarded-For (derrière Caddy uniquement)",
    )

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
        from energy_briefing.facts import paris_today
        from energy_briefing.llm import LLMUnavailable

        day = getattr(args, "day", None) or paris_today()
        if getattr(args, "if_missing", False) and briefing.latest(day):
            print(f"Point du jour du {day} déjà rédigé.")
            return
        try:
            result = briefing.generate(getattr(args, "day", None), getattr(args, "dry_run", False))
        except LLMUnavailable as exc:
            # Les données restent chargées : seul le texte du jour manque.
            raise SystemExit(f"Point du jour non rédigé : {exc}") from exc
        print(result["content"])
        if result["model"]:
            print(f"\n— enregistré dans QuestDB ({result['model']})")
    elif args.command == "backup":
        from energy_briefing import backup

        print(f"Sauvegarde : {backup.export(args.dir, keep=args.keep)}")
    elif args.command == "restore":
        from energy_briefing import backup

        backup.restore(args.source)
    elif args.command == "mcp":
        from energy_briefing import mcp_server

        mcp_server.run(http=args.http, host=args.host, port=args.port)
    elif args.command == "stream":
        import asyncio

        from energy_briefing import stream

        asyncio.run(stream.run(log=lambda m: print(m, flush=True)))
    elif args.command == "web":
        import uvicorn

        # Derrière Caddy : le site n'est joignable que par Caddy (réseau Docker interne), on peut
        # donc faire confiance à son en-tête X-Forwarded-For pour connaître l'adresse du visiteur.
        proxy = {"proxy_headers": True, "forwarded_allow_ips": "*"} if args.behind_proxy else {}
        uvicorn.run("energy_briefing.web.app:app", host=args.host, port=args.port, **proxy)

    if failed:
        raise SystemExit("Au moins une étape d'ingestion a échoué (détail dans ingest_runs).")


if __name__ == "__main__":
    main()
