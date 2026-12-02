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

    @property
    def height_m(self) -> float:
        return self.base_y / self.px_per_m


def load_products() -> dict[str, Product]:
    spec = json.loads((config.CATALOG_DIR / "products.json").read_text())
    meta = json.loads((config.CATALOG_DIR / "cutouts" / "meta.json").read_text())
    out = {}
    for p in spec["products"]:
        m = meta[p["id"]]
        out[p["id"]] = Product(
            id=p["id"], name=p["name"], layout=p["layout"],
            rgba=cv2.imread(str(config.CATALOG_DIR / m["file"]), cv2.IMREAD_UNCHANGED),
            px_per_m=m["px_per_m"], base_y=m["base_y"], footprint_x=tuple(m["footprint_x"]),
            suits=p["suits_facade"], reference_path=str(config.CATALOG_DIR / p["source"]),
        )
    return out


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


def compose(scene: np.ndarray, door: tuple[int, int, int, int], sides: list[str], product: Product,
            fov_deg: float | None, ground_y: dict[str, int] | None = None) -> CompositeResult:
    """ground_y: optional {side: pixel row} where pavement meets the facade beside the
    door (from the vision model). Used instead of the door threshold when the door is
    raised on a step or recessed; must be within 15% of door height of the threshold."""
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
    gap = config.DOOR_GAP_M * ppm

    if product.layout == "group" and len(sides) > 1:
        # one group per frontage: the side with more room to the frame edge
        sides = ["left"] if x0 > W - x1 else ["right"]

    placements = []
    for side in sides:
        if side == "left":
            fr = cx + ((x0 - gap) - cx) * s          # footprint right edge
            px0 = int(round(fr - fx1))
        else:
            fl = cx + ((x1 + gap) - cx) * s          # footprint left edge
            px0 = int(round(fl - fx0))
        side_base = base_y
        g = (ground_y or {}).get(side)
        if g is not None and g > 0 and abs(g - y1) <= 0.15 * door_h:
            side_base = cy + (g - cy) * s if (fov_deg and g > cy) else g + (base_y - y1)
        py0 = int(round(side_base - pb))
        pl = Placement(side, px0, py0, pw, ph, int(side_base), px0 + fx0, px0 + fx1)
        inside = pl.foot_x0 >= 0 and pl.foot_x1 <= W and side_base <= H - 2
        checks.append({"check": f"{side} planter footprint inside frame", "pass": bool(inside)})
        if inside:
            placements.append(pl)
    if not placements:
        return CompositeResult(scene.copy(), np.zeros((H, W), np.float32), np.zeros((H, W), np.float32),
                               [], geometry, checks, ok=False)

    # match sharpness: Street View is soft, product photography is crisp
    door_gray = cv2.cvtColor(scene[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    target = _sharpness(door_gray)
    best, best_sigma = prod, 0.0
    best_err = abs(_sharpness(cv2.cvtColor(prod[..., :3], cv2.COLOR_BGR2GRAY)) - target)
    for sigma in (0.5, 0.8, 1.1, 1.5):
        cand = cv2.GaussianBlur(prod, (0, 0), sigma)
        err = abs(_sharpness(cv2.cvtColor(cand[..., :3], cv2.COLOR_BGR2GRAY)) - target)
        if err < best_err:
            best, best_err, best_sigma = cand, err, sigma
    prod = best
    geometry["product_blur_sigma"] = best_sigma

    ref = cv2.imread(product.reference_path)
    rgb = _match_colour(prod[..., :3], prod[..., 3] / 255.0, scene, ref)
    alpha_p = prod[..., 3].astype(np.float32) / 255.0

    out = scene.astype(np.float32)
    prod_alpha = np.zeros((H, W), np.float32)
    shadow = np.zeros((H, W), np.float32)
    for pl in placements:
        # contact shadow + soft ambient occlusion under the footprint
        fw = pl.foot_x1 - pl.foot_x0
        c = (int((pl.foot_x0 + pl.foot_x1) / 2), pl.base_y)
        sh = np.zeros((H, W), np.float32)
        cv2.ellipse(sh, c, (int(fw * 0.62), max(3, int(fw * 0.10))), 0, 0, 360, 1.0, -1)
        sh = cv2.GaussianBlur(sh, (0, 0), max(2.0, fw * 0.06))
        amb = np.zeros((H, W), np.float32)
        cv2.ellipse(amb, (c[0], c[1] - 2), (int(fw * 0.85), max(5, int(fw * 0.22))), 0, 0, 360, 1.0, -1)
        amb = cv2.GaussianBlur(amb, (0, 0), max(4.0, fw * 0.15))
        shadow = np.maximum(shadow, 0.55 * sh + 0.25 * amb)

        # paste with clipping
        sx0, sy0 = max(pl.x0, 0), max(pl.y0, 0)
        sx1, sy1 = min(pl.x0 + pl.w, W), min(pl.y0 + pl.h, H)
        if sx1 <= sx0 or sy1 <= sy0:
            continue
        a = alpha_p[sy0 - pl.y0:sy1 - pl.y0, sx0 - pl.x0:sx1 - pl.x0]
        prod_alpha[sy0:sy1, sx0:sx1] = np.maximum(prod_alpha[sy0:sy1, sx0:sx1], a)
    out *= (1 - np.clip(shadow, 0, 0.75))[..., None]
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
