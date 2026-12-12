"""Command line: what could be closed, and why."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__, advisor, evidence


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="retire", description="Które usługi można zamknąć")
    parser.add_argument("--version", action="version", version="retire " + __version__)
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="strona decyzyjna (tabela z podglądami)")
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    listing = sub.add_parser("list", help="kandydaci do zamknięcia")
    listing.add_argument("--json", action="store_true")
    listing.add_argument("--no-llm", action="store_true", help="tylko reguły, bez oqllm")
    listing.add_argument("--limit", type=int, default=25)

    explain = sub.add_parser("explain", help="pełne dowody dla jednego portu")
    explain.add_argument("port", type=int)
    explain.add_argument("--no-llm", action="store_true")

    args = parser.parse_args(argv)
    if args.command in (None, "serve"):
        from .server import serve as serve_server

        serve_server(getattr(args, "host", None), getattr(args, "port", None))
        return 0

    snapshot = evidence.snapshot()
    if not snapshot.get("ok"):
        print(snapshot.get("error"), file=sys.stderr)
        return 2
    advice = advisor.advise(snapshot["rows"], use_llm=not args.no_llm)

    if args.command == "list":
        if args.json:
            _print(advice)
            return 0
        llm = advice["llm"]
        print("retire %d · watch %d · keep %d · oqllm: %s" % (
            advice["counts"]["retire"], advice["counts"]["watch"], advice["counts"]["keep"],
            llm["model"] if llm.get("ok") else "nieużyty (%s)" % (llm.get("error") or "-")))
        print("%-6s %-7s %-4s %-34s %s" % ("PORT", "WERDYKT", "PKT", "USŁUGA", "POWÓD"))
        for row in advice["candidates"][: args.limit]:
            print("%-6s %-7s %-4s %-34s %s" % (row["port"], row["verdict"], row["score"],
                                                str(row["name"])[:34], (row["reasons"] or [""])[0]))
        return 0

    row = next((item for item in advice["all"] if item["port"] == args.port), None)
    if row is None:
        print("nie znam portu %s" % args.port, file=sys.stderr)
        return 1
    _print(row)
    return 0
