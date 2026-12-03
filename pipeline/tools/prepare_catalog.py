"""One-off catalogue preparation: turn the client's product photos into RGBA cut-outs.

This runs once per product (SKU), not once per venue, so it is allowed to use
hand-measured geometry. Production would replace it with studio cut-outs the
client already has for their website.

Alpha = union of
  * the rigid container body: a polygon measured on the source photo, alpha 1.
    Planters are simple geometric solids, so a polygon is exact and avoids the
    matting model's tendency to make flat, uniform surfaces semi-transparent.
  * the planting: a salient-object matting model (ISNet, ONNX), restricted to a
    hand-drawn region so passers-by / background planters are never included,
    with its soft alpha re-mapped so leaves are solid and only edges are soft.

Usage:
  python tools/prepare_catalog.py --model /path/to/isnet.onnx

Any ISNet-style ONNX matting model with a 1x3x1024x1024 input works. We used the
"medium" model shipped inside the @imgly/background-removal-node npm package.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1] / "catalog"


def run_matting(session, crop_bgr: np.ndarray) -> np.ndarray:
    rgb = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)
    t = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    t = ((t - 128.0) / 256.0).transpose(2, 0, 1)[None]
    out = session.run(None, {session.get_inputs()[0].name: t})[0][0, 0]
    out = cv2.resize(out, (crop_bgr.shape[1], crop_bgr.shape[0]), interpolation=cv2.INTER_LINEAR)
    return np.clip(out, 0, 1)


def poly_mask(shape, polys, offset) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    ox, oy = offset
    for p in polys:
        pts = np.array([[x - ox, y - oy] for x, y in p], np.int32)
        cv2.fillPoly(m, [pts], 255, lineType=cv2.LINE_AA)
    return m.astype(np.float32) / 255.0


def with_bottom_arc(poly: list[list[int]], sag: float, n: int = 48) -> list[list[float]]:
    """Replace a polygon's flat bottom edge (its two lowest, adjacent points) with a downward
    elliptical arc: the ends rise by `sag` px and the middle stays on the original bottom line.
    A round pot seen from slightly above has a curved base, not a straight one. Mask only:
    base_y / footprint in products.json are unchanged (the arc's lowest point is the old base)."""
    i, j = sorted(sorted(range(len(poly)), key=lambda k: poly[k][1])[-2:])
    if j - i != 1 and not (i == 0 and j == len(poly) - 1):
        raise ValueError("the two lowest points of the body polygon are not adjacent")
    a_idx, b_idx = (i, j) if j - i == 1 else (j, i)  # edge runs a -> b in polygon order
    (ax, ay), (bx, by) = poly[a_idx], poly[b_idx]
    y_base = max(ay, by)
    xc, half = (ax + bx) / 2, abs(bx - ax) / 2
    arc = []
    for t in np.linspace(0, 1, n):
        x = ax + (bx - ax) * t
        arc.append([x, y_base - sag + sag * np.sqrt(max(0.0, 1 - ((x - xc) / half) ** 2))])
    return poly[: a_idx] + arc + poly[b_idx + 1:] if b_idx > a_idx else arc + poly[b_idx + 1: a_idx]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="ISNet ONNX model path")
    args = ap.parse_args()

    import onnxruntime as ort

    session = ort.InferenceSession(args.model)
    spec = json.loads((ROOT / "products.json").read_text())
    out_dir = ROOT / "cutouts"
    out_dir.mkdir(exist_ok=True)
    meta = {}
    for p in spec["products"]:
        img = cv2.imread(str(ROOT / p["source"]))
        x0, y0, x1, y1 = p["crop"]
        crop = img[y0:y1, x0:x1]
        if "matte_crop" in p:  # run the matting model with more context, then cut to `crop`
            mx0, my0, mx1, my1 = p["matte_crop"]
            big = run_matting(session, img[my0:my1, mx0:mx1])
            matte = big[y0 - my0:y1 - my0, x0 - mx0:x1 - mx0]
        else:
            matte = run_matting(session, crop)
        lo, hi = p["foliage_alpha"]["low"], p["foliage_alpha"]["high"]
        foliage = np.clip((matte - lo) / (hi - lo), 0, 1)
        region = poly_mask(crop.shape[:2], p["foliage_regions"], (x0, y0))
        region = cv2.GaussianBlur(region, (0, 0), 3)
        foliage *= region
        gate = p.get("foliage_gate")
        if gate:  # plants are saturated; facades, poles and sky mostly are not
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV).astype(np.float32)
            sat = hsv[..., 1] / 255.0
            foliage *= np.clip((sat - gate["min_sat"]) / 0.08, 0, 1)
            h0, h1 = gate["exclude_hue"]
            foliage *= 1.0 - ((hsv[..., 0] >= h0) & (hsv[..., 0] <= h1)).astype(np.float32)
        if p.get("exclude_regions"):
            foliage *= 1.0 - poly_mask(crop.shape[:2], p["exclude_regions"], (x0, y0))
        body_polys = p["body_polygons"]
        if p.get("body_bottom_arc_px"):  # round pots: curved base instead of a flat one
            body_polys = [with_bottom_arc(poly, p["body_bottom_arc_px"]) for poly in body_polys]
        body = poly_mask(crop.shape[:2], body_polys, (x0, y0))
        alpha = np.maximum(foliage, body)
        # drop specks
        n, lab, st, _ = cv2.connectedComponentsWithStats((alpha > 0.5).astype(np.uint8))
        keep = np.zeros_like(alpha)
        for i in range(1, n):
            if st[i, cv2.CC_STAT_AREA] > 400:
                keep[lab == i] = 1
        keep = cv2.dilate(keep, np.ones((5, 5), np.uint8))
        alpha *= keep

        ys, xs = np.where(alpha > 0.02)
        bx0, by0, bx1, by1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        rgba = np.dstack([crop, (alpha * 255).astype(np.uint8)])[by0:by1, bx0:bx1]
        cv2.imwrite(str(out_dir / f"{p['id']}.png"), rgba)

        # geometry expressed in cut-out pixel coordinates
        cx0, cy0 = x0 + bx0, y0 + by0
        meta[p["id"]] = {
            "file": f"cutouts/{p['id']}.png",
            "size_px": [int(rgba.shape[1]), int(rgba.shape[0])],
            "px_per_m": p["anchor"]["px"] / p["anchor"]["m"],
            "base_y": int(p["base_y_px"] - cy0),
            "footprint_x": [int(p["footprint_px"][0] - cx0), int(p["footprint_px"][1] - cx0)],
        }
        h_m = rgba.shape[0] / meta[p["id"]]["px_per_m"]
        w_m = (p["footprint_px"][1] - p["footprint_px"][0]) / meta[p["id"]]["px_per_m"]
        print(f"{p['id']}: cut-out {rgba.shape[1]}x{rgba.shape[0]}px  ~{h_m:.2f} m tall, footprint {w_m:.2f} m wide")
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
