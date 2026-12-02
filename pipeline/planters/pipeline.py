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
    return cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)


def _jpg(img: np.ndarray, q: int = 92) -> bytes:
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes()


def _box_px(box: list[int], W: int, H: int) -> tuple[int, int, int, int]:
    y0, x0, y1, x1 = box
    return int(x0 / 1000 * W), int(y0 / 1000 * H), int(x1 / 1000 * W), int(y1 / 1000 * H)


def _square_around(img: np.ndarray, door: tuple[int, int, int, int], max_side: int = 1024):
    """Crop owner/Business photos to a square centred on the door (same format as Street View)."""
    H, W = img.shape[:2]
    side = min(W, H)
    cx, cy = (door[0] + door[2]) / 2, (door[1] + door[3]) / 2
    x = int(np.clip(cx - side / 2, 0, W - side)); y = int(np.clip(cy - side / 2 + side * 0.1, 0, H - side))
    crop = img[y:y + side, x:x + side]
    k = min(1.0, max_side / side)
    crop = cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else crop
    d = tuple(int((v - o) * k) for v, o in zip(door, (x, y, x, y)))
    return crop, d, (y, k)


def capture(v: places.Venue, client: httpx.Client, out: Path) -> dict:
    """Try Street View panoramas, then Google Business photos. Every attempt is logged."""
    attempts: list[dict] = []
    views, sv_rejects = streetview.candidate_views(v.lat, v.lng, client)
    for r in sv_rejects:
        attempts.append({"source": "street_view", "pano_id": r["pano_id"], "accepted": False, "reason": r["reason"], "image": None})
    if not views:
        attempts.append({"source": "street_view", "accepted": False, "reason": "no outdoor Street View panorama within 30 m", "image": None})

    for i, view in enumerate(views):
        raw = streetview.fetch(view, client)
        a = judge.assess_frontage(raw, "image/jpeg", v.name, v.primary_type, v.address)
        ok, reason = judge.framing_verdict(a, config.SV_SIZE)
        name = f"attempt_sv{i}.jpg"
        (out / name).write_bytes(raw)
        attempts.append({"source": "street_view", "view": view.to_json(), "accepted": ok, "reason": reason,
                         "assessment": a, "image": name})
        log(f"    street view {i}: d={view.distance_m}m heading={view.heading} fov={view.fov} -> {reason}")
        if ok:
            img = _decode(raw)
            return {"ok": True, "source": "street_view", "image": img, "assessment": a, "fov": view.fov,
                    "door": _box_px(a["entrance_box"], img.shape[1], img.shape[0]), "view": view.to_json(),
                    "attribution": "Street View imagery © Google", "attempts": attempts}

    for i, photo in enumerate(v.photos[: config.PLACES_PHOTO_MAX_ATTEMPTS]):
        raw = places.photo_bytes(photo["name"], client)
        a = judge.assess_frontage(raw, "image/jpeg", v.name, v.primary_type, v.address)
        img = _decode(raw)
        ok, reason = judge.framing_verdict(a, img.shape[0])
        name = f"attempt_photo{i}.jpg"
        cv2.imwrite(str(out / name), cv2.resize(img, None, fx=min(1, 640 / max(img.shape[:2])), fy=min(1, 640 / max(img.shape[:2]))))
        authors = [x.get("displayName", "") for x in photo.get("authorAttributions", [])]
        attempts.append({"source": "google_business_photo", "accepted": ok, "reason": reason, "assessment": a,
                         "image": name, "authors": authors})
        log(f"    business photo {i}: {reason}")
        if ok:
            door = _box_px(a["entrance_box"], img.shape[1], img.shape[0])
            sq, door, crop_map = _square_around(img, door)
            return {"ok": True, "source": "google_business_photo", "image": sq, "assessment": a, "fov": None,
                    "crop_map": crop_map, "orig_h": img.shape[0],
                    "door": door, "attribution": "Photo: " + ", ".join(authors) + " via Google", "attempts": attempts}
    return {"ok": False, "attempts": attempts}


def render(entry: dict, cap: dict, products: dict, used: list[str], out: Path) -> bool:
    """Composite one venue. Tries each suitable product until one passes all gates."""
    a = cap["assessment"]
    sides = [s for s, k in (("left", "space_left_of_door"), ("right", "space_right_of_door")) if a.get(k)]
    order = [composite.choose_product(products, a.get("facade_tone", "mid"), used)]
    order += [p for p in products.values() if p.id != order[0].id]
    frontage = cap["image"]
    cv2.imwrite(str(out / "frontage.jpg"), frontage, [cv2.IMWRITE_JPEG_QUALITY, 95])
    entry["renders"] = []
    for prod in order:
        H = frontage.shape[0]
        ground = {side: int(a[f"ground_y_{side}"] / 1000 * H) for side in ("left", "right")
                  if isinstance(a.get(f"ground_y_{side}"), (int, float)) and a[f"ground_y_{side}"] > 0}
        if cap.get("crop_map"):  # business photo was cropped to a square: map rows
            oy, k = cap["crop_map"]
            ground = {s_: int((a[f"ground_y_{s_}"] / 1000 * cap["orig_h"] - oy) * k) for s_ in ground}
        comp = composite.compose(frontage, cap["door"], sides, prod, cap["fov"], ground)
        r = {"product": prod.id, "geometry": comp.geometry, "checks": comp.checks}
        entry["renders"].append(r)
        if not comp.ok:
            r["outcome"] = "failed geometry checks"
            log(f"    {prod.id}: geometry checks failed")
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
                h_img, rep = None, {"accepted": False, "reason": f"image model error: {e}"[:300]}
            r["harmonise"] = rep
            log(f"    harmonise: {rep.get('reason', 'accepted')}")
            if h_img is not None:
                p = out / f"step2_{prod.id}.jpg"
                cv2.imwrite(str(p), h_img, [cv2.IMWRITE_JPEG_QUALITY, 95])
                candidates.append(("step2", h_img, p.name))
        candidates.append(("step1", comp.image, step1.name))

        for stage, img, fname in candidates:
            q = judge.qa(_jpg(frontage), _jpg(img), ref_png)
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


def run(limit: int = config.SELECT_TOP_N) -> dict:
    t0 = time.time()
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    products = composite.load_products()
    client = httpx.Client(timeout=60)
    log("discovering candidates")
    candidates, rejected = places.discover(client)
    funnel = {"found": len(candidates) + len(rejected), "after_filters": len(candidates)}
    log(f"  {funnel['found']} found, {len(candidates)} pass filters")

    captured = []
    for v in candidates[: config.MAX_CANDIDATES_TO_CAPTURE]:
        log(f"capturing {v.name} ({v.address})")
        out = config.OUTPUT_DIR / "venues" / v.place_id
        out.mkdir(parents=True, exist_ok=True)
        cap = capture(v, client, out)
        entry = {"venue": v.to_json(), "capture": {k: cap.get(k) for k in ("source", "view", "attribution", "attempts", "assessment", "fov")},
                 "dir": f"venues/{v.place_id}"}
        if cap["ok"]:
            entry["capture"]["door_px"] = list(cap["door"])
            captured.append((entry, cap))
        else:
            rejected.append({"stage": "capture", "name": v.name, "address": v.address,
                             "reason": "no usable frontage image after Street View and Business-photo fallback",
                             "attempts": entry["capture"]["attempts"], "dir": entry["dir"]})
        if len(captured) >= limit + 3:
            break
    funnel["captured"] = len(captured)

    # rank by how much planters would improve the frontage, then image quality
    captured.sort(key=lambda ec: (ec[1]["assessment"].get("bareness", 0), ec[1]["assessment"].get("image_quality", 0)), reverse=True)
    selected, used = [], []
    for entry, cap in captured:
        if len(selected) >= limit:
            entry["status"] = "not needed (lower bareness score)"
            rejected.append({"stage": "ranking", "name": entry["venue"]["name"], "address": entry["venue"]["address"],
                             "reason": f"captured fine but ranked lower (bareness {cap['assessment'].get('bareness')}/10)",
                             "dir": entry["dir"]})
            continue
        log(f"rendering {entry['venue']['name']}")
        out = config.OUTPUT_DIR / entry["dir"]
        if render(entry, cap, products, used, out):
            entry["status"] = "selected"
            selected.append(entry)
        else:
            rejected.append({"stage": "render", "name": entry["venue"]["name"], "address": entry["venue"]["address"],
                             "reason": "no render passed geometry checks and QA", "renders": entry.get("renders"), "dir": entry["dir"]})
    funnel["rendered"] = len(selected)

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "runtime_s": round(time.time() - t0),
        "models": {"vision": config.GEMINI_VISION_MODEL, "image": config.GEMINI_IMAGE_MODEL if config.HARMONISE else None},
        "search": {"areas": config.SEARCH_AREAS, "queries": config.SEARCH_QUERIES},
        "funnel": funnel,
        "selected": selected,
        "rejected": rejected,
    }
    (config.OUTPUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str))
    log(f"done: {len(selected)} venues rendered in {manifest['runtime_s']}s -> {config.OUTPUT_DIR / 'manifest.json'}")
    return manifest
