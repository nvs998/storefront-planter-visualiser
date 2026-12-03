"""Step 2 of compositing: an image model improves shadows and lighting, under constraints.

The model sees the whole composite, but we only keep two things from its output:
  1. pixels inside the edit zone (the pavement around each planter base: about 1.5x the
     footprint width and +-0.25x the planter height around the base row, product pixels
     excluded), so it can repaint believable shadows/grounding;
  2. a heavily blurred luminance ratio over the product, so the planter picks up the
     scene's light direction without any of its shape, texture or colour changing.
Everything else is copied back from the deterministic composite, so the building is
unaltered by construction. If the model moved or reframed the scene, we discard it.
"""
from __future__ import annotations

import cv2
import numpy as np

from . import config, gemini
from .composite import CompositeResult

PROMPT = """Image 1 is a real street photo of a shopfront with outdoor planters digitally added beside the entrance.
Image 2 is the client's real product photo for reference.
Make the added planters look physically present: add soft, realistic contact shadows and shading on the pavement
around their bases that match the direction and softness of the light in the scene, and match the planters'
lighting to the scene.
Strict rules: keep the exact same framing, size and camera; do not move, resize, restyle or redraw the planters
or plants; do not add any other objects; do not change the building, signage, windows, people, vehicles or pavement
anywhere else. Output the full edited photo."""


def _to_size(img: np.ndarray, W: int, H: int) -> np.ndarray:
    h, w = img.shape[:2]
    target = W / H
    if abs(w / h - target) > 0.01:  # centre-crop to the composite's aspect, then resize
        if w / h > target:
            nw = int(h * target); x = (w - nw) // 2; img = img[:, x:x + nw]
        else:
            nh = int(w / target); y = (h - nh) // 2; img = img[y:y + nh]
    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def edit_zone(comp: CompositeResult) -> np.ndarray:
    """Widen step 1's shadow ring into a pavement band around each base, so the model can repaint
    the whole shadow area: EDIT_ZONE_WIDTH_X_FOOTPRINT x footprint width wide, +-EDIT_ZONE_BAND_X_HEIGHT
    x planter height around the base row. Product pixels are excluded outright (alpha > 0.02), so
    none of the product's own pixels can come from the model."""
    H, W = comp.image.shape[:2]
    band = np.zeros((H, W), np.float32)
    for pl in comp.placements:
        fw, ph = pl.foot_x1 - pl.foot_x0, pl.base_y - pl.y0
        cxp, half_w = (pl.foot_x0 + pl.foot_x1) / 2, config.EDIT_ZONE_WIDTH_X_FOOTPRINT * fw / 2
        half_h = config.EDIT_ZONE_BAND_X_HEIGHT * ph
        cv2.rectangle(band, (int(cxp - half_w), int(pl.base_y - half_h)), (int(cxp + half_w), int(pl.base_y + half_h)), 1.0, -1)
    band = cv2.GaussianBlur(band, (0, 0), 3)
    z = np.maximum(comp.edit_zone, band)
    z[comp.product_alpha > 0.02] = 0
    return z


def harmonise(comp: CompositeResult, reference_png: bytes) -> tuple[np.ndarray | None, dict]:
    H, W = comp.image.shape[:2]
    zone = edit_zone(comp)
    ok, enc = cv2.imencode(".png", comp.image)
    raw = gemini.edit_image(PROMPT, [(enc.tobytes(), "image/png"), (reference_png, "image/png")])
    gen = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if gen is None:
        return None, {"accepted": False, "reason": "model output not decodable"}
    gen = _to_size(gen, W, H)

    # 1. did the model keep the scene where it was?
    protect = cv2.dilate(((comp.product_alpha > 0.05) | (zone > 0.05)).astype(np.uint8),
                         np.ones((15, 15), np.uint8)) == 0
    diff = np.abs(cv2.GaussianBlur(gen, (0, 0), 1.5).astype(np.float32) -
                  cv2.GaussianBlur(comp.image, (0, 0), 1.5).astype(np.float32)).mean(axis=2)
    mean_diff = float(diff[protect].mean())
    report = {"outside_mean_abs_diff": round(mean_diff, 2), "threshold": config.ALIGN_MAX_MEAN_DIFF}
    if mean_diff > config.ALIGN_MAX_MEAN_DIFF:
        report.update(accepted=False, reason="model reframed or repainted the scene")
        return None, report

    out = comp.image.astype(np.float32)
    # 2. shadows: take the model's pixels inside the edit zone only
    z = zone[..., None]
    out = gen.astype(np.float32) * z + out * (1 - z)

    # 3. relight: low-frequency luminance gain on the product only
    Lc = cv2.cvtColor(comp.image, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32) + 1
    Lg = cv2.cvtColor(gen, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32) + 1
    sigma = max(W, H) / 40
    a = comp.product_alpha
    num = cv2.GaussianBlur(Lg * a, (0, 0), sigma); den = cv2.GaussianBlur(Lc * a, (0, 0), sigma)
    gain = np.clip(num / np.maximum(den, 1e-3), *config.GAIN_CLAMP)
    gain = 1 + (gain - 1) * a
    out *= gain[..., None]
    report.update(accepted=True, gain_range=[round(float(gain[a > 0.5].min()), 2), round(float(gain[a > 0.5].max()), 2)]
                  if (a > 0.5).any() else None)
    return np.clip(out, 0, 255).astype(np.uint8), report
