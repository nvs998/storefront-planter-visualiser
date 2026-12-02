"""CLI: python -m planters run [--limit 3] [--no-harmonise]"""
from __future__ import annotations

import argparse
import sys

from . import config


def main() -> None:
    ap = argparse.ArgumentParser(prog="planters")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="discover venues and render planter visuals")
    r.add_argument("--limit", type=int, default=config.SELECT_TOP_N)
    r.add_argument("--no-harmonise", action="store_true", help="skip the AI shadow/lighting pass")
    r.add_argument("--areas", nargs="*", help="override search areas, e.g. 'Peckham, London'")
    args = ap.parse_args()

    missing = [k for k in ("GOOGLE_MAPS_API_KEY", "GEMINI_API_KEY") if not getattr(config, k)]
    if missing:
        sys.exit(f"Missing {', '.join(missing)}. Copy .env.example to .env and fill it in.")
    if args.no_harmonise:
        config.HARMONISE = False
    if args.areas:
        config.SEARCH_AREAS = args.areas

    from .pipeline import run

    run(limit=args.limit)


if __name__ == "__main__":
    main()
