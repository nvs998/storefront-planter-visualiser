"""End-to-end run: discover -> capture -> rank -> composite -> harmonise -> QA -> manifest."""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2
import httpx
import numpy as np

from . import composite, config, harmonise, judge, places, streetview


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def _decode(b: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
    if img is None:  # imdecode returns None instead of raising on corrupt or non-image bytes
        raise ValueError(f"could not decode image ({len(b)} bytes, starts {b[:16]!r})")
    return img


def _jpg(img: np.ndarray, q: int = 92) -> bytes:
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


class FatalAPIError(RuntimeError):
    """An API error no retry or next venue can fix (config.FATAL_HTTP_STATUSES): stops the run."""


def _status_of(e: Exception) -> int | None:
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code
    return getattr(e, "status_code", None)  # gemini.GeminiError


def _raise_if_fatal(e: Exception) -> None:
    if _status_of(e) in config.FATAL_HTTP_STATUSES:
        raise FatalAPIError(f"stopping the run: {' '.join(str(e).split())[:600]}") from e


def _error_reason(e: Exception) -> str:
    """Short, single-line reason for an attempt that failed with an exception."""
    return f"error: {type(e).__name__}: {' '.join(str(e).split())}"[:300]


def _box_px(box: list[int], W: int, H: int) -> tuple[int, int, int, int]:
    y0, x0, y1, x1 = box
    return int(x0 / 1000 * W), int(y0 / 1000 * H), int(x1 / 1000 * W), int(y1 / 1000 * H)


def _square_around(img: np.ndarray, door: tuple[int, int, int, int], max_side: int = 1024,
                   others: list[tuple[int, int, int, int]] = ()):
    """Crop owner/Business photos to a square centred on the door (same format as Street View).
    `others` (other door boxes, px) are moved into the crop's coordinates the same way."""
    H, W = img.shape[:2]
    side = min(W, H)
    cx, cy = (door[0] + door[2]) / 2, (door[1] + door[3]) / 2
    x = int(np.clip(cx - side / 2, 0, W - side)); y = int(np.clip(cy - side / 2 + side * 0.1, 0, H - side))
    crop = img[y:y + side, x:x + side]
    k = min(1.0, max_side / side)
    crop = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else crop
    move = lambda box: tuple(int((v - o) * k) for v, o in zip(box, (x, y, x, y)))
    return crop, move(door), (y, k), [move(b) for b in others]


def capture(v: places.Venue, client: httpx.Client, out: Path) -> dict:
    """Try Street View panoramas, then Google Business photos. Every attempt is logged.

    Among accepted frames, one with no people/objects either side of the door wins: the first
    such frame stops the search. If every accepted frame has someone/something beside the door,
    the remaining frames of that source are still tried and the least occupied one is used.
    Business photos are only tried when no Street View frame was accepted."""
    attempts: list[dict] = []
    best: tuple[int, dict, dict] | None = None  # (occupied sides, capture result, attempt record)

    def consider(rec: dict, result: dict) -> bool:
        """Remember an accepted frame; True means it is clean and we can stop looking."""
        nonlocal best
        occ = judge.occupied_sides(rec["assessment"])
        if best is None or occ < best[0]:
            best = (occ, result, rec)
        if occ:
            log(f"      people/objects beside the door ({occ} side(s)): looking for a cleaner frame")
        return occ == 0

    try:
        views, sv_rejects = streetview.candidate_views(v.lat, v.lng, client)
    except Exception as e:  # metadata API down / quota: skip Street View, still try Business photos
        _raise_if_fatal(e)
        views, sv_rejects = [], []
        attempts.append({"source": "street_view", "accepted": False, "reason": _error_reason(e), "image": None})
        log(f"    street view lookup failed: {_error_reason(e)}")
    for r in sv_rejects:
        attempts.append({"source": "street_view", "pano_id": r["pano_id"], "accepted": False, "reason": r["reason"], "image": None})
    if not views:
        attempts.append({"source": "street_view", "accepted": False, "reason": "no outdoor Street View panorama within 30 m", "image": None})

    for i, view in enumerate(views):
        name, saved = f"attempt_sv{i}.jpg", False
        # One failing frame (download, Gemini error, unparseable answer, corrupt image) is recorded
        # as a failed attempt and the next frame is tried; it no longer stops the batch.
        try:
            # Same order for both sources: download -> decode -> save -> judge. Decoding first means
            # corrupt bytes fail here, before a Gemini call is spent on them.
            raw = streetview.fetch(view, client)
            img = _decode(raw)
            (out / name).write_bytes(raw)  # saved before judging, so the image survives a judge failure
            saved = True
            a = judge.assess_frontage(raw, "image/jpeg", v.name, v.primary_type, v.address)
            ok, reason = judge.framing_verdict(a, img.shape[0])
        except Exception as e:
            _raise_if_fatal(e)
            reason = _error_reason(e)
            attempts.append({"source": "street_view", "view": view.to_json(), "accepted": False, "reason": reason,
                             "image": name if saved else None})
            log(f"    street view {i}: {reason}")
            continue
        rec = {"source": "street_view", "view": view.to_json(), "accepted": ok, "reason": reason,
               "assessment": a, "image": name}
        attempts.append(rec)
        log(f"    street view {i}: d={view.distance_m}m heading={view.heading} fov={view.fov} -> {reason}")
        if ok:
            result = {"ok": True, "source": "street_view", "image": img, "assessment": a, "fov": view.fov,
                      "door": _box_px(a["entrance_box"], img.shape[1], img.shape[0]), "view": view.to_json(),
                      "other_doors": [_box_px(b, img.shape[1], img.shape[0]) for b in judge.other_door_boxes(a)],
                      "attribution": "Street View imagery © Google"}
            if consider(rec, result):
                break

    if best is None:
        for i, photo in enumerate(v.photos[: config.PLACES_PHOTO_MAX_ATTEMPTS]):
            name, saved = f"attempt_photo{i}.jpg", False
            authors = [x.get("displayName", "") for x in photo.get("authorAttributions", [])]
            try:
                raw = places.photo_bytes(photo["name"], client)
                img = _decode(raw)
                k = min(1, 640 / max(img.shape[:2]))
                cv2.imwrite(str(out / name), cv2.resize(img, None, fx=k, fy=k))  # saved before judging
                saved = True
                a = judge.assess_frontage(raw, "image/jpeg", v.name, v.primary_type, v.address)
                ok, reason = judge.framing_verdict(a, img.shape[0])
            except Exception as e:
                _raise_if_fatal(e)
                reason = _error_reason(e)
                attempts.append({"source": "google_business_photo", "accepted": False, "reason": reason,
                                 "image": name if saved else None, "authors": authors})
                log(f"    business photo {i}: {reason}")
                continue
            rec = {"source": "google_business_photo", "accepted": ok, "reason": reason, "assessment": a,
                   "image": name, "authors": authors}
            attempts.append(rec)
            log(f"    business photo {i}: {reason}")
            if ok:
                door = _box_px(a["entrance_box"], img.shape[1], img.shape[0])
                others = [_box_px(b, img.shape[1], img.shape[0]) for b in judge.other_door_boxes(a)]
                sq, door, crop_map, others = _square_around(img, door, others=others)
                result = {"ok": True, "source": "google_business_photo", "image": sq, "assessment": a, "fov": None,
                          "crop_map": crop_map, "orig_h": img.shape[0],
                          "door": door, "other_doors": others,
                          "attribution": "Photo: " + ", ".join(authors) + " via Google"}
                if consider(rec, result):
                    break

    if best is None:
        cap = {"ok": False, "attempts": attempts}
    else:
        _, result, rec = best
        rec["chosen"] = True
        cap = {**result, "attempts": attempts}
    save_capture(out, cap)
    return cap


CAPTURE_JSON, CAPTURE_IMG = "capture.json", "capture.png"


def save_capture(out: Path, cap: dict) -> None:
    """Persist a capture result in the venue folder so `run --render-only` can reuse it without
    paying for Street View / Places / vision calls again. The chosen frame is saved losslessly."""
    data = {k: v for k, v in cap.items() if k != "image"}
    data["saved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if cap.get("ok"):
        cv2.imwrite(str(out / CAPTURE_IMG), cap["image"])
    _write_json_atomic(out / CAPTURE_JSON, data)


def load_capture(out: Path) -> dict | None:
    """Inverse of save_capture: the same dict capture() returned, or None if nothing was saved."""
    p = out / CAPTURE_JSON
    if not p.exists():
        return None
    cap = json.loads(p.read_text())
    if cap.get("ok"):
        img = cv2.imread(str(out / CAPTURE_IMG))
        if img is None:
            return None
        cap["image"] = img
        cap["door"] = tuple(cap["door"])
        cap["other_doors"] = [tuple(b) for b in cap.get("other_doors", [])]
        if cap.get("crop_map"):
            cap["crop_map"] = tuple(cap["crop_map"])
    return cap


def load_or_discover(client: httpx.Client, fresh: bool = False) -> tuple[list[places.Venue], list[dict]]:
    """Reuse candidates.json / rejected.json from an earlier discovery unless fresh=True."""
    if not fresh:
        loaded = places.load_discovery(config.OUTPUT_DIR)
        if loaded:
            log(f"loaded {len(loaded[0])} candidates from {config.OUTPUT_DIR / 'candidates.json'} (--fresh to re-query)")
            return loaded
    log("discovering candidates")
    keep, rejected = places.discover(client)
    places.save_discovery(keep, rejected, config.OUTPUT_DIR)
    return keep, rejected


def capture_only(limit: int, fresh: bool = False) -> list[dict]:
    """Discovery (or reload) then capture only, for the first `limit` candidates. Writes captures.json."""
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    client = httpx.Client(timeout=60)
    candidates, _ = load_or_discover(client, fresh)
    results = []
    for v in candidates[:limit]:
        log(f"capturing {v.name} ({v.address})")
        out = config.OUTPUT_DIR / "venues" / v.place_id
        out.mkdir(parents=True, exist_ok=True)
        cap = capture(v, client, out)
        results.append({"venue": v.to_json(), "dir": f"venues/{v.place_id}", "accepted": cap["ok"],
                        "source": cap.get("source"), "attempts": cap["attempts"]})
    (config.OUTPUT_DIR / "captures.json").write_text(json.dumps(results, indent=2, default=str))
    log(f"done: {sum(r['accepted'] for r in results)}/{len(results)} venues have a usable frontage "
        f"-> {config.OUTPUT_DIR / 'captures.json'}")
    return results


def render(entry: dict, cap: dict, products: dict, used: list[str], out: Path) -> bool:
    """Composite one venue. Tries each suitable product until one passes all gates."""
    a = cap["assessment"]
    # Same rule as framing_verdict: a side needs space AND no people/objects standing in it.
    sides = [s for s in ("left", "right") if judge.side_free(a, s)]
    order = [composite.choose_product(products, a.get("facade_tone", "mid"), used)]
    # If the chosen product fits no side, the smallest one (FALLBACK_PRODUCT) is tried next;
    # if even that has no placement, larger products will not fit either, so stop there.
    fallback = products.get(config.FALLBACK_PRODUCT)
    if fallback and fallback.id != order[0].id:
        order.append(fallback)
    order += [p for p in products.values() if p.id not in {o.id for o in order}]
    frontage = cap["image"]
    cv2.imwrite(str(out / "frontage.jpg"), frontage, [cv2.IMWRITE_JPEG_QUALITY, 95])
    entry["renders"] = []
    H = frontage.shape[0]
    ground = {side: int(a[f"ground_y_{side}"] / 1000 * H) for side in ("left", "right")
                if isinstance(a.get(f"ground_y_{side}"), (int, float)) and a[f"ground_y_{side}"] > 0}
    if cap.get("crop_map"):  # business photo was cropped to a square: map rows
        oy, k = cap["crop_map"]
        ground = {s_: int((a[f"ground_y_{s_}"] / 1000 * cap["orig_h"] - oy) * k) for s_ in ground}
    for prod in order:
        comp = composite.compose(frontage, cap["door"], sides, prod, cap["fov"], ground,
                                 other_doors=cap.get("other_doors", []))
        r = {"product": prod.id, "geometry": comp.geometry, "checks": comp.checks,
             "failed_checks": [c["check"] for c in comp.checks if not c["pass"]]}
        entry["renders"].append(r)
        if not comp.ok:
            r["outcome"] = "failed geometry checks"
            log(f"    {prod.id}: geometry checks failed: {', '.join(r['failed_checks'])}")
            if not comp.placements and prod.id == config.FALLBACK_PRODUCT:
                r["outcome"] = "failed geometry checks (no placement even for the smallest product)"
                break
            continue
        step1 = out / f"step1_{prod.id}.jpg"
        cv2.imwrite(str(step1), comp.image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        r["step1_image"] = step1.name
        ref_png = cv2.imencode(".png", cv2.resize(cv2.imread(prod.reference_path), None, fx=0.5, fy=0.5))[1].tobytes()

        candidates = []
        if config.HARMONISE:
            try:
                h_img, rep = harmonise.harmonise(comp, ref_png)
            except Exception as e:  # model unavailable / quota: step 1 is still a valid output
                _raise_if_fatal(e)
                h_img, rep = None, {"accepted": False, "reason": f"image model error: {e}"[:300]}
            r["harmonise"] = rep
            log(f"    harmonise: {rep.get('reason', 'accepted')}")
            if h_img is not None:
                p = out / f"step2_{prod.id}.jpg"
                cv2.imwrite(str(p), h_img, [cv2.IMWRITE_JPEG_QUALITY, 95])
                candidates.append(("step2", h_img, p.name))
        candidates.append(("step1", comp.image, step1.name))

        for stage, img, fname in candidates:
            try:
                q = judge.qa(_jpg(frontage), _jpg(img), ref_png)
            except Exception as e:  # QA error / unparseable answer: this version is not sendable, try the next
                _raise_if_fatal(e)
                reason = _error_reason(e)
                r.setdefault("qa", []).append({"stage": stage, "image": fname, "error": reason, "send": False})
                log(f"    QA {stage}: {reason} -> reject")
                continue
            send = (q.get("verdict") == "send" and q.get("realism", 0) >= config.MIN_REALISM_SCORE
                    and q.get("planters_grounded") and q.get("scale_plausible") and not q.get("blocks_entrance")
                    and q.get("product_matches_reference", True) and not q.get("building_altered"))
            r.setdefault("qa", []).append({"stage": stage, "image": fname, "result": q, "send": bool(send)})
            log(f"    QA {stage}: realism={q.get('realism')} verdict={q.get('verdict')} -> {'SEND' if send else 'reject'}")
            if send:
                shutil.copy(out / fname, out / "final.jpg")
                r["outcome"] = f"accepted ({stage})"
                entry.update(product=prod.id, product_name=prod.name, final_image="final.jpg", final_stage=stage)
                used.append(prod.id)
                return True
        r["outcome"] = "rejected by QA"
    return False


def _write_json_atomic(path: Path, data: dict) -> None:
    """Write to a temp file, then rename: a reader (the site) never sees a half-written file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    tmp.replace(path)


def run(limit: int = config.SELECT_TOP_N, fresh: bool = False, only: list[str] | None = None,
        render_only: bool = False) -> dict:
    t0 = time.time()
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    products = composite.load_products()
    client = httpx.Client(timeout=60)
    candidates, rejected = load_or_discover(client, fresh)
    if only:  # re-run specific venues (place ids), in the order given
        by_id = {v.place_id: v for v in candidates}
        missing = [pid for pid in only if pid not in by_id]
        if missing:
            raise SystemExit(f"--only: not in candidates.json: {', '.join(missing)}")
        candidates = [by_id[pid] for pid in only]
        rejected = []  # discovery rejections are not part of a targeted re-run
        log(f"--only: restricted to {len(candidates)} venue(s)")
    funnel = {"found": len(candidates) + len(rejected), "after_filters": len(candidates)}
    log(f"  {funnel['found']} found, {len(candidates)} pass filters")

    if render_only:  # reuse saved captures: only venues that have one, no capture cost cap
        has = lambda v: (config.OUTPUT_DIR / "venues" / v.place_id / CAPTURE_JSON).exists()
        pool = [v for v in candidates if has(v)]
        for v in candidates:
            if only and not has(v):
                rejected.append({"stage": "capture", "name": v.name, "address": v.address,
                                 "reason": "no saved capture: run once without --render-only", "dir": f"venues/{v.place_id}"})
        log(f"--render-only: {len(pool)} venue(s) with a saved capture")
    else:
        pool = candidates[: config.MAX_CANDIDATES_TO_CAPTURE]
    pos, n_captured, rounds = 0, 0, 0
    selected, used = [], []

    def save(status: str) -> dict:
        """Rewrite manifest.json with everything decided so far. Called after every venue
        finishes (selected or rejected at any stage), so progress survives a crash and the
        site can be refreshed mid-run. status: running | complete | stopped: <reason>."""
        funnel.update(captured=n_captured, rendered=len(selected), target=limit,
                      candidates_tried=pos, rounds=rounds)
        manifest = {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": status,
            "runtime_s": round(time.time() - t0),
            "models": {"vision": config.GEMINI_VISION_MODEL, "image": config.GEMINI_IMAGE_MODEL if config.HARMONISE else None},
            "search": {"areas": config.SEARCH_AREAS, "queries": config.SEARCH_QUERIES},
            "funnel": funnel,
            "selected": selected,
            "rejected": rejected,
        }
        _write_json_atomic(config.OUTPUT_DIR / "manifest.json", manifest)
        return manifest

    save("running")  # discovery results are on disk before any paid capture/render call

    # Rounds: capture (still needed + CAPTURE_SPARES) venues, rank them, render best-first until
    # `limit` have passed QA. If renders fail and we are short, capture more and go again, until
    # the target is met, candidates run out, or MAX_CANDIDATES_TO_CAPTURE (cost cap) is reached.
    try:
        while len(selected) < limit and pos < len(pool):
            rounds += 1
            want = limit - len(selected) + config.CAPTURE_SPARES
            log(f"round {rounds}: need {limit - len(selected)} more, capturing up to {want} venues")
            batch = []
            while len(batch) < want and pos < len(pool):
                v = pool[pos]
                pos += 1
                out = config.OUTPUT_DIR / "venues" / v.place_id
                out.mkdir(parents=True, exist_ok=True)
                if render_only:
                    log(f"loading saved capture for {v.name}")
                    cap = load_capture(out) or {"ok": False, "attempts": []}
                else:
                    log(f"capturing {v.name} ({v.address})")
                    cap = capture(v, client, out)
                entry = {"venue": v.to_json(), "capture": {k: cap.get(k) for k in ("source", "view", "attribution", "attempts", "assessment", "fov")},
                         "dir": f"venues/{v.place_id}"}
                if cap["ok"]:
                    entry["capture"]["door_px"] = list(cap["door"])
                    entry["capture"]["other_doors_px"] = [list(b) for b in cap.get("other_doors", [])]
                    batch.append((entry, cap))
                    n_captured += 1
                else:
                    rejected.append({"stage": "capture", "name": v.name, "address": v.address,
                                     "reason": "no usable frontage image after Street View and Business-photo fallback",
                                     "attempts": entry["capture"]["attempts"], "dir": entry["dir"]})
                    save("running")  # venue finished: rejected at capture

            # rank by how much planters would improve the frontage, then image quality
            batch.sort(key=lambda ec: (ec[1]["assessment"].get("bareness", 0), ec[1]["assessment"].get("image_quality", 0)), reverse=True)
            for entry, cap in batch:
                if len(selected) >= limit:
                    entry["status"] = "not needed (lower bareness score)"
                    rejected.append({"stage": "ranking", "name": entry["venue"]["name"], "address": entry["venue"]["address"],
                                     "reason": f"captured fine but ranked lower (bareness {cap['assessment'].get('bareness')}/10)",
                                     "capture": entry["capture"], "dir": entry["dir"]})
                    save("running")  # venue finished: ranked lower
                    continue
                log(f"rendering {entry['venue']['name']}")
                out = config.OUTPUT_DIR / entry["dir"]
                if render(entry, cap, products, used, out):
                    entry["status"] = "selected"
                    selected.append(entry)
                else:
                    rejected.append({"stage": "render", "name": entry["venue"]["name"], "address": entry["venue"]["address"],
                                     "reason": "no render passed geometry checks and QA", "capture": entry["capture"],
                                     "renders": entry.get("renders"), "dir": entry["dir"]})
                save("running")  # venue finished: selected or rejected at render
    except FatalAPIError as e:
        save(f"stopped: {e}")  # keep everything decided before the fatal error
        raise

    if len(selected) < limit:
        if render_only:  # the pool is the saved captures, not the cost-capped candidate list
            why = f"saved captures exhausted ({n_captured} usable)"
        else:
            why = ("cost cap MAX_CANDIDATES_TO_CAPTURE reached" if pos >= config.MAX_CANDIDATES_TO_CAPTURE
                   else "no candidates left")
        log(f"WARNING: only {len(selected)}/{limit} venues passed QA after trying {pos} candidates ({why})")
        funnel["stopped_short"] = why
    manifest = save("complete")
    log(f"done: {len(selected)} venues rendered in {manifest['runtime_s']}s -> {config.OUTPUT_DIR / 'manifest.json'}")
    return manifest
