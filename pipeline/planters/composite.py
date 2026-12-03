"""Step 1 of compositing: deterministic placement of the real product cut-outs.

Geometry (pinhole camera, level pitch):
  * focal length in pixels  f = (W/2) / tan(fov/2)
  * the door is the reference object: its real height H_door is known (config.DOOR_HEIGHT_M),
    so camera-to-facade distance  d = f * H_door / door_px
  * planters stand PLANTER_SETBACK_M in front of the facade, at depth Z = d - setback,
    so they are scaled by d/Z relative to the facade and their base moves away from the
    horizon (image centre row for a level camera) by the same factor.
Nothing here is learned, so the product pixels are exactly the client's photo, resized.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import config


@dataclass
class Product:
    id: str
    name: str
    layout: str
    rgba: np.ndarray
    px_per_m: float
    base_y: int
    footprint_x: tuple[int, int]
    suits: list[str]
    reference_path: str
    body_mask: np.ndarray | None = None  # uint8 0/1 at cut-out resolution: container body (not foliage)

    @property
    def height_m(self) -> float:
        return self.base_y / self.px_per_m


def load_products() -> dict[str, Product]:
    spec = json.loads((config.CATALOG_DIR / "products.json").read_text())
    meta = json.loads((config.CATALOG_DIR / "cutouts" / "meta.json").read_text())
    out = {}
    for p in spec["products"]:
        m = meta[p["id"]]
        rgba = cv2.imread(str(config.CATALOG_DIR / m["file"]), cv2.IMREAD_UNCHANGED)
        out[p["id"]] = Product(
            id=p["id"], name=p["name"], layout=p["layout"], rgba=rgba,
            px_per_m=m["px_per_m"], base_y=m["base_y"], footprint_x=tuple(m["footprint_x"]),
            suits=p["suits_facade"], reference_path=str(config.CATALOG_DIR / p["source"]),
            body_mask=_body_mask(p, m, rgba.shape[:2]),
        )
    return out


def _body_mask(p: dict, m: dict, shape: tuple[int, int]) -> np.ndarray | None:
    """Rasterise the container-body polygons (source-photo px) into cut-out px. The cut-out is the
    source photo cropped at 1:1 scale; the crop offset follows from footprint/base in both frames."""
    if not p.get("body_polygons"):
        return None
    ox = p["footprint_px"][0] - m["footprint_x"][0]
    oy = p["base_y_px"] - m["base_y"]
    mask = np.zeros(shape, np.uint8)
    for poly in p["body_polygons"]:
        cv2.fillPoly(mask, [np.array([[x - ox, y - oy] for x, y in poly], np.int32)], 1)
    return mask


def choose_product(products: dict[str, Product], facade_tone: str, used: list[str]) -> Product:
    """Contrast rule: pick a planter that stands out against the facade, preferring
    products not yet used in this batch so the demo shows the range."""
    fits = [p for p in products.values() if facade_tone in p.suits] or list(products.values())
    fits.sort(key=lambda p: used.count(p.id))
    return fits[0]


@dataclass
class Placement:
    side: str
    x0: int
    y0: int
    w: int
    h: int
    base_y: int
    foot_x0: int
    foot_x1: int


@dataclass
class CompositeResult:
    image: np.ndarray                 # BGR uint8
    product_alpha: np.ndarray         # float32 0..1, where product pixels are
    edit_zone: np.ndarray             # float32 0..1, ring around the bases the AI pass may touch
    placements: list[Placement] = field(default_factory=list)
    geometry: dict = field(default_factory=dict)
    checks: list[dict] = field(default_factory=list)
    ok: bool = True


def _sharpness(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


def _match_colour(rgb_prod: np.ndarray, alpha: np.ndarray, scene: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """Give the product the scene's white balance and overall exposure, partially.
    Both are measured relative to the product's own reference photo (grey-world on
    each whole image), so a corten planter stays orange and a white one stays white:
    we only transfer the *difference* in lighting between the two photos."""
    lab_s = cv2.cvtColor(scene, cv2.COLOR_BGR2LAB).astype(np.float32)
    lab_r = cv2.cvtColor(ref, cv2.COLOR_BGR2LAB).astype(np.float32)
    lab_p = cv2.cvtColor(rgb_prod, cv2.COLOR_BGR2LAB).astype(np.float32)
    for c in (1, 2):
        shift = 0.2 * (lab_s[..., c].mean() - lab_r[..., c].mean())
        lab_p[..., c] += float(np.clip(shift, -3, 3))
    exposure = float(np.clip((lab_s[..., 0].mean() / max(lab_r[..., 0].mean(), 1)) ** 0.5, 0.8, 1.1))
    lab_p[..., 0] *= exposure
    return cv2.cvtColor(np.clip(lab_p, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)


def _iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - ix
    return ix / union if union > 0 else 0.0


def _neighbouring_doors(other_doors, entrance) -> tuple[list[tuple[int, int, int, int]], int]:
    """Drop boxes that are really the target entrance again (the model sometimes repeats it):
    IoU with the entrance > 0.3, or centre inside the entrance box. Returns (kept, n_dropped)."""
    ex0, ey0, ex1, ey1 = entrance
    kept = []
    for b in other_doors:
        bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if _iou(tuple(b), tuple(entrance)) > 0.3 or (ex0 <= bcx <= ex1 and ey0 <= bcy <= ey1):
            continue
        kept.append(tuple(b))
    return kept, len(other_doors) - len(kept)


def _footprint_strip(pl: "Placement", height_px: int) -> tuple[int, int, int, int]:
    """Where the planter meets the ground: footprint x-range, from base_y minus 15% of the
    planter's height down to base_y. (Not the cut-out's bounding box: foliage can lean over
    a neighbouring doorway without blocking it.)"""
    return pl.foot_x0, int(round(pl.base_y - 0.15 * height_px)), pl.foot_x1, pl.base_y


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def _shadow_params(L: np.ndarray, prod_alpha: np.ndarray, pl: "Placement", fw: int, height_px: int) -> dict:
    """Read the pavement next to the base: a patch 0.5 footprint-widths either side of the footprint,
    from the base row down to 15% of the planter height below it, product pixels excluded. (Starting
    above the base would take in the wall/threshold edge, which then dominates the std.)
    Its luminance std (local contrast: hard sun shadows, texture in sharp light) and mean set t in 0..1,
    which sets the contact shadow's opacity (higher in sun) and blur (larger when overcast)."""
    H, W = L.shape
    xa, xb = max(0, pl.foot_x0 - fw // 2), min(W, pl.foot_x1 + fw // 2)
    ya, yb = max(0, pl.base_y), min(H, int(pl.base_y + 0.15 * height_px) + 1)
    patch = L[ya:yb, xa:xb]
    keep = prod_alpha[ya:yb, xa:xb] < 0.05
    if keep.sum() < 50:  # no pavement visible (base at the frame bottom): middle values
        mean, std, t = None, None, 0.5
    else:
        v = patch[keep]
        mean, std = float(v.mean()), float(v.std())
        lo, hi = config.SHADOW_STD_RANGE
        tc = float(np.clip((std - lo) / (hi - lo), 0, 1))
        lo, hi = config.SHADOW_LUM_RANGE
        tb = float(np.clip((mean - lo) / (hi - lo), 0, 1))
        w = config.SHADOW_CONTRAST_WEIGHT
        t = w * tc + (1 - w) * tb
    return {"pavement_mean_L": mean, "pavement_std_L": std, "t": t, "n_px": int(keep.sum()),
            "opacity": config.SHADOW_OPACITY_MIN + t * (config.SHADOW_OPACITY_MAX - config.SHADOW_OPACITY_MIN),
            "blur": config.SHADOW_BLUR_MAX - t * (config.SHADOW_BLUR_MAX - config.SHADOW_BLUR_MIN)}


def compose(scene: np.ndarray, door: tuple[int, int, int, int], sides: list[str], product: Product,
            fov_deg: float | None, ground_y: dict[str, int] | None = None,
            other_doors: list[tuple[int, int, int, int]] = ()) -> CompositeResult:
    """ground_y: optional {side: pixel row} where pavement meets the facade beside the
    door (from the vision model). Used instead of the door threshold when the door is
    raised on a step or recessed; must be within 15% of door height of the threshold.
    other_doors: other doors in frame (px); a placement in front of one fails its check."""
    H, W = scene.shape[:2]
    x0, y0, x1, y1 = door
    door_h = y1 - y0
    checks = []
    aspect = door_h / max(x1 - x0, 1)
    if aspect >= config.TALL_DOOR_ASPECT:
        # very tall, narrow opening = door with fanlight/transom: height is not standard,
        # but a single leaf's width is, so measure from width instead
        ppm_facade = (x1 - x0) / config.SINGLE_DOOR_WIDTH_M
        scale_from = "door width (tall door with fanlight)"
    else:
        ppm_facade = door_h / config.DOOR_HEIGHT_M
        scale_from = "door height"
    door_w_m = (x1 - x0) / ppm_facade
    door_h_m = door_h / ppm_facade
    checks.append({"check": "door size plausible", "value_m": round(door_w_m, 2),
                   "pass": config.DOOR_WIDTH_RANGE_M[0] <= door_w_m <= config.DOOR_WIDTH_RANGE_M[1] and 1.8 <= door_h_m <= 3.4})

    cx, cy = W / 2, H / 2
    if fov_deg:  # Street View: we know the camera, so use real projective maths
        f = (W / 2) / math.tan(math.radians(fov_deg) / 2)
        d = f * door_h_m / door_h
        Z = max(d - config.PLANTER_SETBACK_M, 0.5)
        s = d / Z
        base_y = cy + (y1 - cy) * s if y1 > cy else y1 + 0.02 * door_h
    else:  # owner/Google Business photo: unknown camera, use a conservative constant
        f = d = Z = None
        s = 1.05
        base_y = y1 + 0.03 * door_h
    ppm = ppm_facade * s
    geometry = {"door_px": [x0, y0, x1, y1], "scale_from": scale_from, "door_m": [round(door_w_m, 2), round(door_h_m, 2)],
                "px_per_m_facade": round(ppm_facade, 1),
                "camera_distance_m": round(d, 2) if d else None, "focal_px": round(f, 1) if f else None,
                "depth_scale": round(s, 3), "px_per_m_planter": round(ppm, 1), "product": product.id,
                "product_height_m": round(product.height_m, 2)}

    k = ppm / product.px_per_m
    prod = cv2.resize(product.rgba, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    ph, pw = prod.shape[:2]
    pb = int(round(product.base_y * k))
    fx0, fx1 = int(product.footprint_x[0] * k), int(product.footprint_x[1] * k)
    gap_unit = ppm  # px per metre of door gap (gap at the facade, then projected by s like before)

    if product.layout == "group" and len(sides) > 1:
        # one group per frontage: the side with more room to the frame edge
        sides = ["left"] if x0 > W - x1 else ["right"]

    neighbours, n_dropped = _neighbouring_doors(other_doors, door)

    def ground_line_of(side: str) -> int:
        # A door box ends at its own threshold/step, but the planter stands on the pavement in front
        # of the facade, lower in the image. Extend door boxes down to this side's ground line
        # (ground_y if the judge gave a plausible one, else the entrance threshold row) so the
        # pavement in front of a door counts as part of it.
        g = (ground_y or {}).get(side)
        return int(g if (g is not None and g > 0 and abs(g - y1) <= 0.15 * door_h) else y1)

    def side_base_of(side: str) -> float:
        g = (ground_y or {}).get(side)
        if g is not None and g > 0 and abs(g - y1) <= 0.15 * door_h:
            return cy + (g - cy) * s if (fov_deg and g > cy) else g + (base_y - y1)
        return base_y

    def place(side: str, gap_px: float) -> Placement:
        """Planter on `side` with its footprint gap_px from the door frame (measured at the facade)."""
        if side == "left":
            fr = cx + ((x0 - gap_px) - cx) * s          # footprint right edge
            px0 = int(round(fr - fx1))
        else:
            fl = cx + ((x1 + gap_px) - cx) * s          # footprint left edge
            px0 = int(round(fl - fx0))
        sb = side_base_of(side)
        return Placement(side, px0, int(round(sb - pb)), pw, ph, int(sb), px0 + fx0, px0 + fx1)

    def edge_gap_px(side: str) -> float:
        """The gap at which the footprint sits flush against the frame edge on this side
        (inverse of place()): sliding inward from the edge by exactly as much as needed."""
        if side == "left":
            fr = fx1 - fx0                               # footprint right edge when foot_x0 == 0
            return x0 - (cx + (fr - cx) / s)
        fl = W - fx1 + fx0                               # footprint left edge when foot_x1 == W
        return (cx + (fl - cx) / s) - x1

    def door_hits(pl: Placement) -> list[dict]:
        strip, gl = _footprint_strip(pl, pb), ground_line_of(pl.side)
        return [{"side": pl.side, "door_box": list(b), "extended_to_y": gl, "footprint_strip": list(strip)}
                for b in neighbours if _overlaps(strip, (b[0], b[1], b[2], max(b[3], gl)))]

    def in_frame(pl: Placement) -> bool:
        return pl.foot_x0 >= 0 and pl.foot_x1 <= W and pl.base_y <= H - 2

    # Placement search, per side: start at DOOR_GAP_M; if the footprint is outside the frame or in front
    # of a neighbouring door, slide toward the target door in PLACEMENT_STEP_M steps down to MIN_DOOR_GAP_M.
    # A footprint cut off by the frame edge may also slide in just far enough to sit flush with the edge,
    # below MIN_DOOR_GAP_M if needed, as long as it does not overlap the target entrance box.
    steps = []
    g_m = config.DOOR_GAP_M
    while g_m >= config.MIN_DOOR_GAP_M - 1e-9:
        steps.append(round(g_m, 3))
        g_m -= config.PLACEMENT_STEP_M
    one_only = product.layout == "single" and len(sides) > 1
    if one_only:
        # No identical twins: a single product is placed ONCE, on the side with more clear room
        # (door edge to the nearest neighbouring door or frame edge); the other side is the fallback.
        def room(side: str) -> float:
            if side == "left":
                return x0 - max([b[2] for b in neighbours if b[2] <= x0] + [0])
            return min([b[0] for b in neighbours if b[0] >= x1] + [W]) - x1
        sides = sorted(sides, key=room, reverse=True)
        geometry["side_room_px"] = {sd: int(room(sd)) for sd in sides}
    placements, start_hits, side_fail = [], [], {}
    for side in sides:
        if one_only and placements:
            checks.append({"check": f"{side} planter footprint inside frame", "pass": True, "skipped": True,
                           "reason": "single product: one planter only (no identical twin)"})
            continue
        start = place(side, config.DOOR_GAP_M * gap_unit)
        start_hits += door_hits(start)
        cands = [(gm, gm * gap_unit, "step") for gm in steps]
        if not (start.foot_x0 >= 0 and start.foot_x1 <= W):   # cut off at the side edge
            eg = edge_gap_px(side)
            if 0 <= eg < config.DOOR_GAP_M * gap_unit:
                cands.append((eg / gap_unit, eg, "frame edge"))
        cands.sort(key=lambda c: -c[1])                    # largest gap (least slide) first
        reasons, chosen = [], None
        for gm, gpx, kind in cands:
            pl = place(side, gpx)
            if not in_frame(pl):
                reasons.append("outside frame")
                continue
            if kind == "frame edge":
                entrance = (x0, y0, x1, max(y1, ground_line_of(side)))
                if _overlaps(_footprint_strip(pl, pb), entrance):
                    reasons.append("would overlap the entrance")
                    continue
            if door_hits(pl):
                reasons.append("neighbouring door")
                continue
            chosen = (pl, gm, kind)
            break
        if chosen:
            pl, gm, kind = chosen
            slide_m = round(config.DOOR_GAP_M - gm, 3)
            check = {"check": f"{side} planter footprint inside frame", "pass": True,
                     "gap_m": round(gm, 3), "slide_m": slide_m}
            if slide_m > 0:
                check["slid_for"] = sorted(set(reasons))          # what blocked the positions skipped over
                check["slide_px"] = abs((pl.foot_x0 + pl.foot_x1) - (start.foot_x0 + start.foot_x1)) // 2
                if kind == "frame edge":
                    check["flush_with_frame_edge"] = True
            checks.append(check)
            placements.append(pl)
        else:  # informational: this side is dropped, the other side may still fit
            side_fail[side] = sorted(set(reasons))
            checks.append({"check": f"{side} planter footprint inside frame", "pass": True, "skipped": True,
                           "reason": "no position found: " + ", ".join(side_fail[side])})

    # Door check: hits are only those of the final placements (none, by construction); when every side
    # was dropped and doors blocked at least one, report the starting-position hits so the reason is visible.
    door_blocked = any("neighbouring door" in r for r in side_fail.values())
    door_check = {"check": "planters clear of neighbouring doors",
                  "pass": bool(placements) or not door_blocked,
                  "value": [] if placements else start_hits}
    if n_dropped:
        door_check["ignored_boxes"] = n_dropped  # boxes that were the target entrance again
    checks.append(door_check)
    if not placements:
        if not door_blocked:
            checks.append({"check": "no side fits in frame", "pass": False})
        return CompositeResult(scene.copy(), np.zeros((H, W), np.float32), np.zeros((H, W), np.float32),
                               [], geometry, checks, ok=False)

    # match sharpness: Street View is soft, product photography is crisp
    door_gray = cv2.cvtColor(scene[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    target = _sharpness(door_gray)
    best, best_sigma = prod, 0.0
    best_err = abs(_sharpness(cv2.cvtColor(prod[..., :3], cv2.COLOR_BGR2GRAY)) - target)
    for sigma in [sg for sg in (0.5, 0.8, 1.1, 1.5) if sg <= config.SHARPNESS_MAX_SIGMA]:
        cand = cv2.GaussianBlur(prod, (0, 0), sigma)
        err = abs(_sharpness(cv2.cvtColor(cand[..., :3], cv2.COLOR_BGR2GRAY)) - target)
        if err < best_err:
            best, best_err, best_sigma = cand, err, sigma
    prod = best
    geometry["product_blur_sigma"] = best_sigma

    ref = cv2.imread(product.reference_path)
    rgb = _match_colour(prod[..., :3], prod[..., 3] / 255.0, scene, ref)
    # Pull the matte in by 1px on the container body only (removes the bright fringe of the product
    # photo's background on its hard edges); foliage keeps its full matte, since eroding thin leaves
    # and stems is what produced halos and see-through foliage. Then soften every edge by ~1px.
    a8 = prod[..., 3]
    if product.body_mask is not None:
        body = cv2.resize(product.body_mask, (a8.shape[1], a8.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
        a8 = np.where(body, cv2.erode(a8, np.ones((3, 3), np.uint8)), a8)
    alpha_p = cv2.GaussianBlur(a8.astype(np.float32) / 255.0, (0, 0), 1.0)

    out = scene.astype(np.float32)
    prod_alpha = np.zeros((H, W), np.float32)
    for pl in placements:  # where the product will be (needed to keep it out of the pavement sample)
        sx0, sy0 = max(pl.x0, 0), max(pl.y0, 0)
        sx1, sy1 = min(pl.x0 + pl.w, W), min(pl.y0 + pl.h, H)
        if sx1 <= sx0 or sy1 <= sy0:
            continue
        a = alpha_p[sy0 - pl.y0:sy1 - pl.y0, sx0 - pl.x0:sx1 - pl.x0]
        prod_alpha[sy0:sy1, sx0:sx1] = np.maximum(prod_alpha[sy0:sy1, sx0:sx1], a)

    L = cv2.cvtColor(scene, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
    shadow = np.zeros((H, W), np.float32)
    geometry["shadows"] = []
    for pl in placements:
        fw = pl.foot_x1 - pl.foot_x0
        c = (int((pl.foot_x0 + pl.foot_x1) / 2), pl.base_y)
        sp = _shadow_params(L, prod_alpha, pl, fw, pb)
        geometry["shadows"].append({"side": pl.side, **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in sp.items()}})
        # contact shadow: opacity and softness from the pavement (faint and diffuse when overcast,
        # dark and tight in sun); a softer shadow also spreads a little wider/deeper
        sh = np.zeros((H, W), np.float32)
        spread = 1 + (1 - sp["t"]) * 0.5
        cv2.ellipse(sh, c, (int(fw * 0.54 * (1 + (spread - 1) * 0.3)), max(2, int(fw * 0.06 * spread))), 0, 0, 360, 1.0, -1)
        sh = cv2.GaussianBlur(sh, (0, 0), max(1.5, fw * sp["blur"]))
        # thin dark contact line exactly where the base meets the pavement: always, so it never floats
        line = np.zeros((H, W), np.float32)
        cv2.ellipse(line, c, (int(fw * 0.50), max(1, int(fw * 0.015))), 0, 0, 360, 1.0, -1)
        line = cv2.GaussianBlur(line, (0, 0), 0.8)
        amb = np.zeros((H, W), np.float32)
        cv2.ellipse(amb, (c[0], c[1] - 2), (int(fw * 0.85), max(5, int(fw * 0.22))), 0, 0, 360, 1.0, -1)
        amb = cv2.GaussianBlur(amb, (0, 0), max(4.0, fw * 0.15))
        shadow = np.maximum(shadow, np.maximum(sp["opacity"] * sh + 0.25 * amb, config.CONTACT_LINE_OPACITY * line))
    out *= (1 - np.clip(shadow, 0, 0.9))[..., None]  # cap raised from 0.75 so the 0.8 contact / 0.9 line can show
    for pl in placements:
        sx0, sy0 = max(pl.x0, 0), max(pl.y0, 0)
        sx1, sy1 = min(pl.x0 + pl.w, W), min(pl.y0 + pl.h, H)
        a = alpha_p[sy0 - pl.y0:sy1 - pl.y0, sx0 - pl.x0:sx1 - pl.x0][..., None]
        p = rgb[sy0 - pl.y0:sy1 - pl.y0, sx0 - pl.x0:sx1 - pl.x0].astype(np.float32)
        out[sy0:sy1, sx0:sx1] = p * a + out[sy0:sy1, sx0:sx1] * (1 - a)

    # deterministic sanity checks
    door_area = max((x1 - x0) * (y1 - y0), 1)
    overlap = float((prod_alpha[y0:y1, x0:x1] > 0.5).sum()) / door_area
    checks.append({"check": "planters cover < 10% of the door opening", "value": round(overlap, 3), "pass": overlap < 0.10})
    ratio = (product.height_m * ppm) / door_h
    checks.append({"check": "planter/door height ratio 0.25-1.4", "value": round(ratio, 2), "pass": 0.25 <= ratio <= 1.4})

    edit_zone = cv2.dilate((shadow > 0.03).astype(np.uint8), np.ones((9, 9), np.uint8)).astype(np.float32)
    edit_zone = np.clip(edit_zone - (prod_alpha > 0.5), 0, 1)
    edit_zone = cv2.GaussianBlur(edit_zone, (0, 0), 3)

    return CompositeResult(
        image=np.clip(out, 0, 255).astype(np.uint8), product_alpha=prod_alpha, edit_zone=edit_zone,
        placements=placements, geometry=geometry, checks=checks, ok=all(c["pass"] for c in checks),
    )
