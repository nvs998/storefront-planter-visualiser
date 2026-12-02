"""Write the 'Venues selected by the last run' section of design.md from manifest.json."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
m = json.loads((ROOT / "web/public/data/manifest.json").read_text())

lines = [f"Run at {m['generated_at']} over {', '.join(m['search']['areas'])}. "
         f"Funnel: {m['funnel'].get('found')} found → {m['funnel'].get('after_filters')} passed filters → "
         f"{m['funnel'].get('captured')} usable frontages → {m['funnel'].get('rendered')} rendered.", "",
         "| # | Venue | Address | Postcode | Type | Bareness | Image source | Product | Why |",
         "|---|---|---|---|---|---|---|---|---|"]
for i, s in enumerate(m["selected"], 1):
    v, a = s["venue"], s["capture"]["assessment"]
    src = "Street View" if s["capture"]["source"] == "street_view" else "Business photo (fallback)"
    lines.append(f"| {i} | {v['name']} | {v['address']} | {v['postcode']} | {v['primary_type']} | {a.get('bareness')}/10 | "
                 f"{src} | {s['product']} | {a.get('reason', '').replace('|', '/')} |")
lines += ["", "**Rejected:**", "", "| Stage | Venue | Reason |", "|---|---|---|"]
for r in m["rejected"]:
    lines.append(f"| {r['stage']} | {r['name']} | {r['reason'].replace('|', '/')} |")

d = ROOT / "design.md"
text = d.read_text()
text = re.sub(r"(<!-- VENUES:START.*?-->\n).*?(<!-- VENUES:END -->)", lambda mm: mm.group(1) + "\n".join(lines) + "\n" + mm.group(2),
              text, flags=re.S)
d.write_text(text)
print("design.md updated")
