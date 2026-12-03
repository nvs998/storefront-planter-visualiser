"""CLI: python -m planters run [--limit 3] [--no-harmonise] [--fresh]
        python -m planters discover                     (step 1 only: Places search + filters, httpx only)
        python -m planters capture [--limit 5] [--fresh] (discovery or candidates.json, then capture only)"""
from __future__ import annotations

import argparse
import sys

from . import config


def discover() -> None:
    """Run only candidate discovery; write candidates.json / rejected.json and print a table."""
    import httpx

    from . import places

    with httpx.Client(timeout=60) as client:
        keep, rejected = places.discover(client)

    out = config.OUTPUT_DIR
    places.save_discovery(keep, rejected, out)

    rows = [(v.name, v.primary_type, v.rating_count, v.postcode, "kept") for v in keep]
    rows += [(r["name"], r["venue"]["primary_type"], r["venue"]["rating_count"], r["venue"]["postcode"], r["reason"])
             for r in rejected]
    head = ("name", "type", "reviews", "postcode", "kept/reason")
    w = [min(40, max(len(str(x[i])) for x in rows + [head])) for i in range(4)]
    line = lambda r: "  ".join(str(r[i])[: w[i]].ljust(w[i]) if i != 2 else str(r[i]).rjust(w[i]) for i in range(4)) + "  " + str(r[4])
    print(line(head))
    print("  ".join("-" * n for n in w) + "  " + "-" * 11)
    for r in rows:
        print(line(r))
    print(f"\n{len(keep) + len(rejected)} places, {len(keep)} kept, {len(rejected)} rejected -> {out / 'candidates.json'}, {out / 'rejected.json'}")


def main() -> None:
    ap = argparse.ArgumentParser(prog="planters")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="discover venues and render planter visuals")
    r.add_argument("--limit", type=int, default=config.SELECT_TOP_N)
    r.add_argument("--no-harmonise", action="store_true", help="skip the AI shadow/lighting pass")
    r.add_argument("--areas", nargs="*", help="override search areas, e.g. 'Peckham, London' (implies --fresh)")
    r.add_argument("--fresh", action="store_true", help="re-query Google Places instead of loading candidates.json")
    r.add_argument("--only", nargs="+", metavar="PLACE_ID", help="re-run only these venues (place ids from candidates.json)")
    r.add_argument("--render-only", action="store_true",
                   help="skip capture: reuse each venue's saved capture.json/capture.png and only render + QA")
    sub.add_parser("discover", help="step 1 only: search Places, filter, write candidates.json and rejected.json")
    c = sub.add_parser("capture", help="discovery (or candidates.json) then frontage capture only; writes captures.json")
    c.add_argument("--limit", type=int, default=5, help="number of candidates to capture")
    c.add_argument("--fresh", action="store_true", help="re-query Google Places instead of loading candidates.json")
    args = ap.parse_args()

    if args.cmd == "discover":
        if not config.GOOGLE_MAPS_API_KEY:
            sys.exit("Missing GOOGLE_MAPS_API_KEY. Copy .env.example to .env and fill it in.")
        discover()
        return

    missing = [k for k in ("GOOGLE_MAPS_API_KEY", "GEMINI_API_KEY") if not getattr(config, k)]
    if missing:
        sys.exit(f"Missing {', '.join(missing)}. Copy .env.example to .env and fill it in.")

    from .pipeline import FatalAPIError, capture_only, run

    try:
        if args.cmd == "capture":
            capture_only(limit=args.limit, fresh=args.fresh)
            return

        if args.no_harmonise:
            config.HARMONISE = False
        if args.areas:
            config.SEARCH_AREAS = args.areas

        # Saved candidates came from the default areas, so new areas always re-query.
        m = run(limit=args.limit, fresh=args.fresh or bool(args.areas), only=args.only, render_only=args.render_only)
        if len(m["selected"]) < min(args.limit, len(args.only or [None] * args.limit)):  # manifest is still written; non-zero exit flags the shortfall
            sys.exit(f"only {len(m['selected'])}/{args.limit} venues passed QA: raise MAX_CANDIDATES_TO_CAPTURE, "
                     f"add --areas, or use --fresh")
    except FatalAPIError as e:  # bad key / billing / API disabled: no point trying further venues
        sys.exit(str(e))


if __name__ == "__main__":
    main()
