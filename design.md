# Design note: storefront capture & planter visualisation

**Goal.** Starting from nothing but "London", find independent street-facing venues with bare entrances, get a usable photo of each one's real doorway, and place the client's real planters in it at the correct scale. The result should be good enough to show the owner. One command runs it all (`python -m planters run`). The only hand-made inputs are the product catalogue (once per SKU) and the thresholds in `pipeline/planters/config.py`. Every threshold in this note maps to one line there.

**Result of the submitted run (3 Dec 2026, 42 min):** 272 venues found → 190 passed filters → 25 tried for a photo (cost cap) → 12 usable frontages → **3 rendered and passed QA**. Every rejection along the way has a recorded reason, shown on the [live site](https://storefront-planter-visualiser.vercel.app/) and in `web/public/data/manifest.json`.

```
Google Places ─► cheap filters ─► capture: Street View ─► vision judge ─► rank by bareness
 (text search)   (status, chain,    heading + FOV from     (observations;     │
                  type, reviews,    pano geometry          code applies       ▼
                  street number)        │ all rejected      the bar)      choose product
                                        ▼                                      │
                              Google Business photos ─► vision judge           ▼
                                                                        Step 1: deterministic paste of the real product cut-out
                                                                        Step 2: AI shadows/relight, masked + alignment-checked
                                                                        QA judge ─► send step 2 / else step 1 / next product / reject venue
```

**Shape of the system.** A Python batch pipeline writes JSON and images. A static Next.js site displays them: before/after, every gate's result, and every rejected attempt. The pipeline never runs on page load. Image calls take 20-60s, the API keys must stay server-side, and at 5,000 venues a week this is a queued worker job anyway.

**Core design rule: models report observations, code makes decisions.** The vision model returns structured JSON (door box, signage, free space, greenery…). The accept/reject bars are plain `if` statements over that JSON (`judge.framing_verdict()`, the geometry gates, the QA send rule). That makes the bar explicit, testable and tunable without re-prompting, and stops a model from talking itself into a "yes".

---

## 1. Automated venue selection

### Data source and signals

**Google Places API (New), Text Search.** The query is `"{independent cafe | hair salon | neighbourhood restaurant} in {area}"` for Stoke Newington, Hackney and Islington (both lists are configurable), with 2 pages of 20 per query. I chose Places over OpenStreetMap because one call returns everything the filters need: `businessStatus`, `primaryType`, review count and structured address. It also returns the venue's Business photos, which are the brief's suggested fallback image source. One key covers discovery and fallback.

Signals used, in order of cost:
1. **Places fields (free, after the search):** operating status, type, review count, street number, name.
2. **Vision model on the actual frontage photo (one call per image):** is this the named business, door location, existing greenery, free pavement, outdoor seating, facade tone, image quality, and **bareness 0-10**, i.e. how much planters would visibly improve the entrance.

### Selection logic and accept/reject bar

**Cheap filters** (`places.discover()`, no AI, no image cost):

| Filter | Rule | Why |
|---|---|---|
| Open | `businessStatus == OPERATIONAL` | Don't pitch closed shops |
| Independent | Name not in a list of ~50 London chains, **and** the same normalised name doesn't appear at 2+ addresses in our own results | The list catches the obvious ones. The duplicate check catches chains the list misses. |
| Street-facing type | `primaryType` in an allow-list: cafe, coffee shop, bakery, deli, tea house, restaurant (+ brunch/breakfast/Italian/Mediterranean/French), bar, wine bar, hair/beauty/nail salon, barber | The client's market |
| Not a destination | ≤ 2,500 reviews | Very high counts are chains or tourist venues with their own designers |
| Has a street frontage | Address starts with a street number | Drops units inside markets, stations and malls, which have no frontage |

**Capture order.** Survivors are sorted by type priority, then by closeness to 250 reviews (established but small). The priority is salons and barbers → bakeries, delis, tea houses → restaurants → cafes. It comes from rejection rates observed in earlier runs: cafes mostly fail capture on outdoor seating, while salons usually have a bare door and clear pavement (`CAPTURE_TYPE_PRIORITY`).

**Rounds and cost cap.** Each round captures the number of venues still needed plus 3 spares, ranks them and renders them best-first. If renders fail and fewer than 3 venues have passed QA, another round captures more. The run stops at the target, when candidates run out, or after **25 candidates** (cost cap). A shortfall is logged with its reason. API errors that every later call would repeat (401/402/403: bad key, billing, API disabled) stop the run cleanly and keep everything decided so far.

**Ranking.** Accepted frontages are rendered in order of `bareness`, then image quality.

### Venues selected by the submitted run

| # | Venue | Address | Postcode | Type | Image source | Product | QA realism |
|---|---|---|---|---|---|---|---|
| 1 | Fantasy Hair Salon | 132 Stoke Newington Rd, London | N16 7XA | barber | Google Business photo (fallback) | White square pair | 3/5 |
| 2 | Wellness Beauty Clinic | 52 Stoke Newington High St, London | N16 7PB | beauty salon | Google Business photo (fallback) | White square pair | 3/5 |
| 3 | Liz Hair and Beauty Salon | 81 Amhurst Rd, London | E8 2AH | hair salon | Street View | White square pair | 3/5 |

All three passed with the AI-harmonised version (step 2). Bareness was 9, 8 and 8 out of 10, with no existing greenery.

### What was rejected, and why

| Stage | Rejected | Main reasons (counts from the manifest) |
|---|---|---|
| Filters | 82 of 272 | 39 type not in allow-list (24 of them restaurant sub-types, see Limitations), 35 no street number, 6 chain or likely chain, 1 over 2,500 reviews, 1 permanently closed |
| Capture | 13 of 25 tried | No frame passed the bar. Across their 110 rejected frames: 46 not an exterior view (mostly interior Business photos), 24 third-party panoramas, 13 wrong business in frame, 9 imagery over 6 years old, 4 seating on the pavement, 4 entrance not visible… |
| Render / QA | 8 | 2 failed the geometry gates on every product tried, 6 were rendered but every rendered version was rejected by the QA judge |
| Ranking | 1 | The Pond Hair London: captured fine, but 3 venues had already passed |

Worked examples (all visible on the site):
- **The Passion Hair:** the detected door implied an implausible size on every product, so scale couldn't be trusted ("door size plausible" failed). Rejected, not guessed.
- **The Chapel Hairdressers:** every placement, even the smallest product slid to a 0.10 m gap, would stand in front of a neighbouring door. Rejected.
- **Belli Fuori:** rendered, but QA said "placement partially blocks the entrance door". Rejected on a hard rule.
- **Rocket Barber Shop:** the white pair scored realism 3/5, but the judge's verdict was still "reject" ("lack natural contact shading… pasted onto the pavement"). Both the score *and* the verdict must pass, so it was rejected.

---

## 2. Frontage capture and framing

### Framing from location and panorama metadata (`streetview.py`, `geo.py`)

1. **Find camera positions.** The Street View *metadata* endpoint (free) snaps a lat/lng to the nearest outdoor panorama. I probe the venue's point plus four points 15 m north, east, south and west. That gives a few distinct camera positions along the street: often one across the road (frontal) and some along the pavement (oblique). Panos are de-duplicated by `pano_id`.
2. **Reject bad positions before paying for an image:**
   - **Distance** outside 4-35 m. Closer shows a slice of the door; further makes the door a few pixels tall.
   - **Imagery older than 6 years**, which may show a different business.
   - **User-contributed panoramas** (copyright isn't "© Google"). The endpoint returns them even with `source=outdoor`, and they're mostly interiors and virtual tours.

   The remaining panos are tried closest-to-10 m first (across-the-street sweet spot), up to 3.
3. **Heading.** This is the compass bearing *from the panorama's actual position to the venue*: `atan2(sin Δλ·cos φ₂, cos φ₁·sin φ₂ − sin φ₁·cos φ₂·cos Δλ)`. Using the pano's real location, not the probe point, is what puts the shop in the centre of the frame.
4. **Field of view.** I want ~9 m of frontage in frame, so `fov = 2·atan(4.5 m / distance)`, clamped to 25-90°. Far panoramas zoom in, so the door stays measurable.
5. **Pitch 0° (level camera).** This keeps verticals vertical, and puts the horizon exactly on the image's centre row, which the depth maths in relies on.
6. **Size 640×640**, the Static API's maximum. This is the main quality ceiling (see Limitations).

Example: Liz Hair and Beauty Salon. The pano is 19.3 m away, heading 155.6°, FOV 26.2°. An earlier pano at heading 213.4° was rejected because the signage read "YORI SUSHI-THAI-PAN ASIAN 79", the neighbour.

### Automated usability gate (`judge.py`)

Every image (Street View or fallback) goes to the vision model with `FRONTAGE_PROMPT`, which asks for observations only, as JSON. `framing_verdict()` then rejects the frame if any of these hold:

| Check | Bar | What it catches |
|---|---|---|
| Exterior view | `is_exterior_street_view` | Interiors, food close-ups, menus |
| Right business | `shows_target_business ≥ 0.6`, read from the signage | **Camera facing the wrong way** or at a neighbour |
| Door visible | Entrance box present | Door off-frame |
| Door measurable | Top and threshold both in frame | Can't compute scale |
| Not obstructed | No vehicle, person or scaffolding over > ⅓ of the door | Unusable view |
| Door big enough | Door ≥ 14% of image height | Too far away to place products accurately |
| Quality | `image_quality ≥ 3/5` | Blur, glare, exposure |
| Not already dressed | `existing_greenery != "lots"` | Not a prospect |
| Pavement not in use | No venue seating or furniture outside | Planters would clash with tables, and owner probably uses the space |
| Somewhere to put it | At least one side of the door has clear pavement with no person, object or parked vehicle | Nowhere to place a planter |

Among accepted frames, one with nobody and nothing either side of the door ends the search. Otherwise all candidates are tried and the frame with the fewest occupied sides wins.

This gate is the same for 3 venues or 5,000 a week: no step relies on a person looking. The vision model's judgement is auditable because every verdict, with its JSON, is saved and shown on the site.

### Fallback strategy

1. **Street View**, up to 3 panoramas.
2. **The venue's Google Business photos**, up to 4, through the **same** judge and bar. Most are interiors or food, and the judge filters those out (46 such rejections in this run). An accepted photo is cropped to a square around the door, so the rest of the pipeline sees one format. Its camera is unknown, so the depth correction in §3 uses a fixed 1.05 instead of geometry.
3. **Reject the venue** and move on to the next candidate. A venue with no good photo is not a prospect *for this channel*.

Example, Fantasy Hair Salon: pano 2 m away (rejected, too close) → third-party panorama (rejected) → two Street View frames whose signage read "Farleigh Road N16" and "SELINK TATTOO STUDIO" (wrong business, confidence 0.1 and 0) → Business photo of the interior (rejected) → **owner's Business photo of the shopfront (accepted)**. Two of the three selected venues came through this fallback.

The next fallback I'd add is the venue's own website (`og:image` or hero image) through the same judge. The `websiteUri` is already fetched.

### Imagery-rights position

The client wants to take a photo of someone's property, edit it, and send it to them commercially, at scale, without their involvement. There are two separate questions.

**Google's terms (the binding constraint).** The Maps Platform terms say the customer "will not create content based on Google Maps Content". The Street View policies prohibit storing or caching imagery; only `pano_id` may be kept. Places photos must be shown with their author attribution. A composited Street View frame emailed to an owner is a derivative work, stored and shown outside Google's surfaces. **That isn't compliant, and I wouldn't ship this to production with Google imagery as the source.** What's acceptable is what this repo is: an internal feasibility prototype, imagery attributed on screen, sent to nobody.

**UK law (the softer constraint).** Photographing a building from a public street is lawful, and CDPA s.62 permits photographs of buildings on public display. Owner and customer photos on Google Business are the photographer's copyright, licensed to Google, not to us. Street imagery contains passers-by and number plates, which are personal data under UK GDPR. That needs blurring and a documented legitimate-interest assessment.

**Production route, in order of preference:**
1. **Own capture.** The pipeline decides *which* venues are worth it, and a rep or contractor photographs the shortlist on an optimised walking route. We own the copyright, quality is far better than 640 px, and framing can follow a spec.
2. **Licensed street-level imagery** whose licence allows commercial derivatives (a commercial provider; Mapillary is CC BY-SA, so share-alike would apply to our composites).
3. **Consent-first.** Use Google data only to *select* venues, check that use with counsel, and send owners a text or generic visual. Produce the personalised mock-up once they reply, from a photo they send or permit.

In every case: blur faces and plates before storage, attribute the source, keep a takedown route, and never imply the venue endorses the product.

---

## 3. Planter compositing and quality control

### Product fidelity: the product never goes through a generative model

The brief's core risk is a model "reinterpreting" the product. So compositing is two steps, and **every product pixel in the output comes from the client's own photo**:

**Step 1, deterministic (`composite.py`).** The client's photos are cut out once per SKU, then scaled, colour-matched and pasted with OpenCV. This step alone is always a valid output.

**Step 2, AI harmonisation under constraints (`harmonise.py`).** An image-edit model gets the step-1 composite and the product reference photo, with instructions to add contact shadows and match lighting while changing nothing else. Then I **throw most of its output away**:
- **Alignment check first.** I compute the mean absolute difference between the model output and step 1 *outside* the planters and their surroundings. If it's above 14/255, the model has moved or repainted the scene, and its output is discarded. (In this run the accepted outputs were 2.9-3.2)
- **Shadows only from the edit zone.** Only pixels in a band of pavement around each base (1.5× the footprint wide, ±0.25× the planter height) are taken from the model, with product pixels excluded. Everything else is copied back from step 1, so **the building is unaltered by construction, not by trust**.
- **Light, not shape, on the product.** On the product I take only a heavily blurred luminance ratio, clamped to 0.75-1.25. The planter picks up the scene's light direction, but its shape, texture, colour and planting stay the client's pixels.

If the model errors or fails the alignment check, step 1 goes to QA instead.

**Catalogue preparation, once per SKU (`tools/prepare_catalog.py`).** The rigid container is a measured polygon, because matting models make flat uniform surfaces semi-transparent. A round pot's base is a downward elliptical arc, since a cylinder seen from slightly above has a curved bottom. The planting is cut out with an ISNet matting model inside a hand-drawn region, so the passer-by and background plants in the client's photos are excluded. This is hand-assisted on purpose: it happens once per product, not per venue. In production the client's studio cut-outs replace it.

**Product choice.** A contrast rule on the judge's `facade_tone`: dark facades get white or corten, light get charcoal or corten, warm brick gets charcoal or white. Products not yet used in the batch are preferred, so the demo shows the range. If the first choice fails, the smallest product (charcoal round) is tried, then the rest.

### Real-world scale from a reference object: the door

The door is the one object every frontage has, and its size is standardised. A UK commercial entrance door is ~2.0-2.1 m tall including the frame (I use **2.05 m**), and a single leaf is ~0.85 m wide.

1. **Pixels per metre at the facade** = `door_height_px / 2.05`. The door box comes from the vision judge.
2. **Tall narrow openings** (height/width ≥ 2.9) are doors with a fanlight, whose height isn't standard. For those I scale from the width (0.85 m) instead. Either way, the implied door must be 0.7-2.2 m wide and 1.8-3.4 m tall, or the box is treated as a misdetection and the venue fails "door size plausible" rather than being guessed.
3. **Depth correction.** Planters stand 0.35 m in front of the facade, i.e. closer to the camera, so they must be drawn slightly larger and lower. From the Street View FOV: focal length `f = (W/2)/tan(fov/2)`, camera distance `d = f·H_door/door_px`, planter scale `s = d/(d − 0.35)`. Because the camera is level, the horizon is the centre row, so the planter's base row is `cy + (y_threshold − cy)·s`. For Business photos (no camera data) `s` is fixed at 1.05.
4. **Steps and recesses.** If the judge reports a pavement line (`ground_y`) on that side within 15% of the door height of the threshold, the planter stands on it instead of on the threshold.
5. **Product size** comes from an anchor measured in the client's photo, e.g. the charcoal pot is 570 px wide and assumed   0.65 m in diameter. **These dimensions are assumptions** (the brief gives none) and live in `catalog/products.json`, ready for spec-sheet values.

**A built-in cross-check.** For Liz Hair and Beauty Salon, the camera distance computed from the door's size (20.5 m) agrees with the map distance from the panorama to the venue (19.3 m) to within 6%. That's two independent measurements telling the same story.

### Placement

- Planters go 0.25 m clear of the door frame, on a side the judge marked free. A single product is placed **once**, on the side with more room. Groups (the pairs) go on one side. Products are never mirrored, because the white planters carry a printed logo.
- **Placement search.** If the footprint falls outside the frame or in front of a neighbouring door, it slides toward the venue's door in 0.05 m steps, down to a 0.10 m gap. A footprint cut off by the frame edge may slide in just far enough to sit flush with it, as long as it doesn't overlap the entrance. A side with no valid position is dropped. A real installer would move the planter rather than give up on the venue, so the code does too.

### Making it believable

- **Contact shadow matched to the scene.** A pavement patch beside each base is sampled. Its contrast and brightness set the shadow's opacity (0.45 overcast → 0.80 sunny) and softness. A thin dark contact line at the base is always drawn, so the planter never floats.
- **Edges.** The container's matte is eroded 1 px, and the whole matte is blurred ~1 px, removing the source photo's fringe and the hard cut-out edge.
- **Sharpness.** Street View is soft and product photography is crisp. The product is blurred (sigma ≤ 0.8) to match the door region's Laplacian variance.
- **Colour.** White balance and exposure are shifted by the *difference* between the scene and the product's own reference photo (grey-world over each whole image), at 20% strength and clamped. Matching to the local background instead would turn a white planter grey on dark paving.

### Generation rejection criteria: what must never reach a venue owner

**Geometry gates (code, before any AI):**
- door size implausible: scale unknowable, so don't guess
- no side has a planter position inside the frame
- planters cover ≥ 10% of the door opening: we'd be blocking their entrance
- no position clear of neighbouring doors (other shops' and flats' doors from the judge's `other_doors`, extended down to the pavement)
- planter height / door height outside 0.25-1.4: scale is wrong
- step 2 moved the scene (alignment diff > 14)

**QA judge (`judge.py::QA_PROMPT`).** The model sees the original, the edit and the product reference, and returns observations plus a verdict. A version is sent only if **all** of these hold:
- verdict "send" **and** realism ≥ 3/5
- planters grounded (not floating or sinking)
- scale plausible next to door, people and windows
- doesn't block the entrance
- product matches the reference photo
- nothing else in the building altered

The judge's perspective opinion is recorded and shown, but isn't a gate: perspective comes from computed geometry (level camera, depth scale), not from a guess.

**Fallback order:** step 2 → step 1 → next product → reject the venue.

**What QA caught in this run:** 43 images judged, 3 sent. Of the 40 rejected, the judge said "not grounded" on 34, "perspective off" on 17, "blocks the entrance" on 10, "scale implausible" on 6, and "product doesn't match" on 3. No step-1 image passed QA in this run, and all 3 sends were step 2. That's evidence the constrained AI pass earns its place.

Before real outreach I'd add hard rejects for any face or number plate near the planters (blur or reject), and a perceptual-hash check so an owner never receives the same image twice.

---

## 4. Results, honestly

- **The bar held.** Nothing was hand-picked. 3 of 25 tried candidates (12%) produced a sendable image, and the 22 that didn't are on the site with their reasons.
- **All 3 approved renders use the white pair and passed at exactly the minimum realism (3/5).** The charcoal and corten planters failed QA everywhere, mainly on grounding. The white boxes have flat, straight bases that sit convincingly on paving. The round pot and the tall corten column show contact problems much more.
- **The QA realism score is noisy near the threshold.** In earlier runs, the same venue and product scored 3 on one run and 2 on the next with near-identical images. The fix is in §7.
- **Fewer approved renders came from Street View than from Business photos** (1 vs 2). At 640 px and ~20 m, Street View frontages are small and soft. Owner photos are larger, sharper and frontal.

## 5. Limitations

- **640×640 Street View.** This is the Static API ceiling, and it shows in the "after" image (Liz). Stitching higher-zoom tiles is possible, but the rights issue remains, which is why own capture is the real answer.
- **The facade is treated as one plane facing the camera.** Strongly oblique views get the right scale at the door but slightly wrong perspective further along. Homography from facade lines, or monocular depth for a ground plane, is the next step.
- **Door detection by a general vision model** is approximate: a few percent of box error becomes a few percent of scale error. A dedicated door detector or segmentation would tighten it.
- **The allow-list matches exact types.** It rejected 24 restaurant sub-types (`european_restaurant`, `pizza_restaurant`…) that are in scope. Matching `*_restaurant` is a one-line fix. It didn't affect this run's outcome (salons were captured first), but it narrows the pool.
- **The duplicate-name chain check only sees our own results.** It misses a chain with one branch in the searched areas, and would wrongly reject two unrelated venues with the same name. A brand-level check (website domain, or a London-wide name search) fixes both.
- **Places with no `primaryType`** pass the type filter. The vision judge still checks for a real frontage.
- **The same model family edits and judges.** A Gemini judge may share blind spots with a Gemini editor. A judge from a different provider, calibrated against human labels, would be more independent.
- **Product sizes are assumed** until the client supplies spec sheets. The white planter cut-out has a small flaw (a grey strip from a passer-by in the source photo). Studio cut-outs fix both.

## 6. Running it at 5,000+ venues a week

The prototype is already shaped for this: stages are independent, keyed by `place_id`, and every decision is data.

- **Queue, not a script.** Discovery pushes `place_id`s onto a queue. Stateless workers run capture, render and QA as separate stages, with retries and backoff for 429/500. Fatal errors (billing, auth) stop the queue, as they stop the run today.
- **Cost per approved venue.** This run made 106 vision calls, 23 image edits and 43 QA calls for 3 approved venues from 25 candidates. Most of the spend is capture vision calls on candidates that never qualify. So the levers are more cheap pre-filters before any image call, the capture-order prior (already in), and caching.
- **Cache per venue.** Keep `pano_id`, the judge's verdict and the chosen frame per `place_id`, so a re-run next month doesn't re-pay for venues already assessed. Re-assess only when the panorama date changes.
- **Monitor the funnel, not individual images.** Capture acceptance rate, QA pass rate and the mix of rejection reasons are tracked per batch, with alerts on drift. A sudden jump in "not the target business" usually means a model or API change, not a London change.
- **Calibrate the judge, don't eyeball the output.** A weekly random sample (say 50 sends and 50 rejects) is labelled by a person to measure the judge's precision. That tunes the thresholds. No individual venue waits for a human.

## 7. What I'd do next, in order

1. **An anchored QA rubric:** define each realism level by what a venue owner would notice (e.g. 2 = a flaw a non-expert spots in seconds, 3 = believable as a concept mock-up). Add temperature 0, and majority voting over 3 judge calls if scores still flip. This targets the noise in §4.
2. **Better grounding for round and tall products:** scene-direction cast shadows, not just contact shadows. "Not grounded" is 85% of QA rejections.
3. **Own capture or licensed imagery** (§2), which fixes both resolution and rights.
4. **The website fallback**, the `*_restaurant` allow-list fix, and a brand-level chain check.
5. **Studio cut-outs and spec-sheet dimensions** from the client.
