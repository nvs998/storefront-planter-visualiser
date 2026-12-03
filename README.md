# Storefront planter visualiser

A prototype that finds independent London venues with bare frontages, captures each one's real entrance, and composites a client's **real** planters onto it at measured scale. It produces a "what it could look like" visual per venue.

- **Live demo:** _add Vercel URL after deploy_
- **Design note:** [design.md](design.md). Covers selection logic, framing, fallbacks, compositing, rejection criteria and imagery rights.

## How it works (one paragraph)

`python -m planters run` searches Google Places and drops chains, closed or off-type venues, and venues without a street address. For the rest it finds nearby Street View panoramas, aims the camera at the venue (heading from the pano's position, FOV from its distance), and asks a vision model for structured observations. Code then accepts or rejects each framing. If Street View fails it falls back to the venue's Google Business photos. The barest 3 frontages are rendered. The client's product cut-outs are placed using the door as a scale reference. An image model then adds shadows and relighting, but its output is masked so it can't alter the product or the building. A QA judge rejects anything not fit to send. Everything, including rejected attempts, is written to `web/public/data/`, and the static Next.js site displays it.

```
pipeline/
  planters/        Python pipeline (places, streetview, judge, composite, harmonise, pipeline)
  catalog/         client reference photos, cut-outs, products.json (dimensions = assumptions)
  tools/           prepare_catalog.py (one-off cut-outs), venues_md.py (updates design.md)
web/               Next.js static site (before/after slider, gates, rejections)
design.md
```

## Setup

### 1. API keys

| Variable | Where | Enable / notes |
|---|---|---|
| `GOOGLE_MAPS_API_KEY` | Google Cloud console → APIs & Services → Credentials | Enable **Places API (New)** and **Street View Static API**. Restrict the key to those two APIs and set a daily quota. Billing must be on. |
| `GEMINI_API_KEY` | Google AI Studio → Get API key | Used for the vision judge and the image-edit pass. |

```bash
cp .env.example .env   # then paste the two keys
```

Model ids are configurable (`GEMINI_VISION_MODEL`, `GEMINI_IMAGE_MODEL`) because Google renames them often. The defaults are in `pipeline/planters/config.py`.

### 2. Run the pipeline (Python 3.11+)

```bash
cd pipeline
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m planters run                 # ~3 venues, writes ../web/public/data/
python -m planters run --no-harmonise  # deterministic compositing only (no image model)
python -m planters run --areas "Peckham, London" "Brixton, London"   # new areas always re-query
python -m planters run --fresh         # re-query Places instead of reusing candidates.json
python -m planters run --only <place_id> ...       # re-run specific venues
python -m planters run --only <place_id> ... --render-only   # reuse saved capture.json/capture.png: render + QA only
python -m planters discover            # step 1 only: writes candidates.json + rejected.json, prints a table
python -m planters capture --limit 5   # step 1 (or reuse candidates.json) + frontage capture only -> captures.json
python tools/venues_md.py              # refresh the venue table in design.md
```

A run takes a few minutes, mostly vision and image-model latency. Thresholds are all in `pipeline/planters/config.py`.

### 3. Run the site

```bash
cd web
npm install
npm run dev        # http://localhost:3000
npm run build      # static export to web/out
```

### 4. Deploy (Vercel)

Import the repo in Vercel and set **Root Directory = `web`**. The framework is detected as Next.js and no environment variables are needed: the site only serves the files the pipeline committed to `web/public/data/`.

## Assumptions

- **Door = reference object:** a UK commercial door is ~2.05 m tall including the frame. Doors with fanlights (height/width ≥ 2.9) use a 0.85 m leaf width instead.
- **Product dimensions** are assumed (e.g. charcoal pot 0.65 m diameter) because the brief doesn't give them. Replace them in `catalog/products.json`.
- **Planters stand 0.35 m in front of the facade, 0.25 m clear of the door.** They may slide to 0.10 m (or flush with the frame edge) to avoid a neighbouring door or the frame edge.
- **Street View images are 640×640**, the API maximum. That is the main visual-quality ceiling (see design.md §5).
- **Catalogue cut-outs** were made once with `tools/prepare_catalog.py`, using an ISNet ONNX matting model and measured polygons. It isn't needed to run the pipeline.
- **This is an internal prototype.** Google's terms don't permit sending edited Street View imagery to owners. The production route is in design.md §4.
