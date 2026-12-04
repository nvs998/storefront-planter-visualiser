# Storefront planter visualiser

A prototype that automatically finds independent London venues with bare entrances, captures a photo of each one's real doorway, and places a client's **real** planters in it at measured scale. The output is a "what your entrance could look like" visual for each venue.

- **Live demo:** https://storefront-planter-visualiser.vercel.app/
- **Design note:** [design.md](design.md). Covers selection logic, framing, fallback, scale, product fidelity, rejection criteria and imagery rights.

**Submitted run (3 Dec 2026):** 272 venues found → 190 passed filters → 25 tried for a photo → 12 usable frontages → **3 visuals passed QA**: Fantasy Hair Salon (N16 7XA), Wellness Beauty Clinic (N16 7PB) and Liz Hair and Beauty Salon (E8 2AH). Every rejected venue and photo is on the live site with its reason.

## How it works

```
Google Places search → filters (open, independent, street-facing, right type)
  → capture the entrance: Street View aimed by heading/FOV, else the venue's Google Business photos
      (a vision model reports what it sees; code accepts or rejects each frame)
  → place the client's product cut-out, scaled from the door (2.05 m reference)
  → AI pass adds shadows/lighting, masked so it can't change the product or the building
  → QA judge decides: send, fall back, or reject
```

It's a Python batch pipeline (`pipeline/`). It writes JSON and images to `web/public/data/`, and a static Next.js site (`web/`) displays them.

```
pipeline/
  planters/      places.py (discovery) · streetview.py (framing) · judge.py (vision prompts + accept bars)
                 composite.py (scale, placement, step 1) · harmonise.py (masked AI pass, step 2)
                 pipeline.py (run loop, manifest) · config.py (every threshold)
  catalog/       client reference photos, cut-outs, products.json (dimensions are assumptions)
  tools/         prepare_catalog.py (one-off cut-outs), venues_md.py
web/             Next.js static site: per-venue walkthrough, before/after, rejections
design.md
```

## Setup

### 1. API keys

| Variable | Where to get it | Notes |
|---|---|---|
| `GOOGLE_MAPS_API_KEY` | Google Cloud console → APIs & Services → Credentials | Enable **Places API (New)** and **Street View Static API**. Billing must be on. Restrict the key to those two APIs and set a daily quota. |
| `GEMINI_API_KEY` | Google AI Studio → Get API key | Used for the vision judge, the image-edit pass and QA. Needs paid credits. |

```bash
cp .env.example .env   # then paste both keys
```

The model IDs can be overridden in `.env` (`GEMINI_VISION_MODEL`, `GEMINI_IMAGE_MODEL`), because Google renames them often. The defaults are in `pipeline/planters/config.py`.

### 2. Run the pipeline (Python 3.11+)

```bash
cd pipeline
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python -m planters run                    # full run: reuses candidates.json if present, stops at 3 approved venues
python -m planters run --fresh            # re-query Google Places first
python -m planters run --areas "Peckham, London" "Brixton, London"   # other areas (implies --fresh)
python -m planters run --no-harmonise     # skip the AI shadow pass (step 1 only)
python -m planters run --render-only      # reuse saved captures: render + QA only, no Street View/Places calls
python -m planters discover               # step 1 only: Places search + filters, prints a table
python -m planters capture --limit 5      # discovery + frontage capture only
```

A full run took **~42 minutes** for 25 candidates, mostly vision and image-model latency. Thresholds are all in `pipeline/planters/config.py`, and design.md refers to them by name.

**Cheapest way to try it.** The 12 accepted captures from the submitted run are committed, so `--render-only` exercises the scale, compositing and QA steps using only Gemini calls. It makes no Google Maps calls, though `GOOGLE_MAPS_API_KEY` must still be set to some value.

**Keep the submitted results.** A run overwrites `web/public/data/`. To experiment without touching it, point the pipeline elsewhere:

```bash
cp -r ../web/public/data /tmp/planters-data
OUTPUT_DIR=/tmp/planters-data python -m planters run --render-only
```

**Expect different results.** Places data, Street View coverage and model outputs change between runs, so your venues (and which ones pass QA) may differ from the deployed ones.

### 3. Run the site

```bash
cd web
npm install
npm run dev        # http://localhost:3000
npm run build      # static export to web/out
```

The site reads `web/public/data/manifest.json` at build time. After a pipeline run, rebuild (and redeploy) to see it.

### 4. Deploy

The live site is on Vercel, imported from this repo with **Root Directory = `web`**. Next.js is detected automatically, no environment variables are needed, and every push to `main` redeploys. The site only serves files already in `web/public/data/`, so it holds no API keys.

## Why the demo is a recorded run, not a live button

The live site shows the output of a real automated run. It doesn't start new runs, on purpose:
- a live run needs API keys on a public server, so anyone could spend the budget;
- each venue takes 1-3 minutes of vision and image-model calls, longer than a normal web request;

In production I'd add a "submit a venue" form that queues a job and shows a status page with the result. design.md §6 covers running it at scale.

## Assumptions

- **The door is the scale reference.** A UK commercial door is ~2.05 m tall including the frame. Doors with fanlights (height/width ≥ 2.9) use a 0.85 m leaf width instead.
- **Product dimensions are assumed** (e.g. charcoal pot 0.65 m in diameter, white boxes 0.45 m wide), because the brief gives none. Replace them in `pipeline/catalog/products.json` with spec-sheet values.
- **Planters stand 0.35 m in front of the facade, 0.25 m clear of the door.** They may slide to 0.10 m to avoid a neighbour's door.
- **Street View images are 640×640**, the API maximum. That's the main visual-quality ceiling (design.md §5).
- **Catalogue cut-outs** were made once with `tools/prepare_catalog.py` (ISNet ONNX matting model plus measured polygons). This isn't needed to run the pipeline; the cut-outs are committed.

## Imagery notice

This is an internal prototype. Street View and Google Business photos in `web/public/data/` are included **only so this assessment can be reviewed**. They remain the property of Google and the photographers, are attributed on the site, and must not be used for outreach. Google's terms don't permit sending edited Street View imagery to venue owners.
