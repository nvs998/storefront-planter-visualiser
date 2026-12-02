"""Street View framing: pick panoramas near a venue and aim the camera at it."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import httpx

from . import config, geo

META_URL = "https://maps.googleapis.com/maps/api/streetview/metadata"
IMG_URL = "https://maps.googleapis.com/maps/api/streetview"


@dataclass
class View:
    pano_id: str
    pano_lat: float
    pano_lng: float
    date: str
    distance_m: float
    heading: float
    fov: float
    pitch: float = 0.0  # level camera: keeps verticals vertical and the ground-plane maths simple

    def to_json(self) -> dict:
        return self.__dict__.copy()


def _meta(lat: float, lng: float, client: httpx.Client) -> dict | None:
    r = client.get(
        META_URL,
        params={"location": f"{lat},{lng}", "radius": 30, "source": "outdoor", "key": config.GOOGLE_MAPS_API_KEY},
    )
    r.raise_for_status()
    j = r.json()
    return j if j.get("status") == "OK" else None


def _age_years(d: str) -> float:
    try:
        y, m = (int(x) for x in d.split("-")[:2])
    except ValueError:
        return 0
    t = date.today()
    return (t.year - y) + (t.month - m) / 12


def candidate_views(lat: float, lng: float, client: httpx.Client) -> tuple[list[View], list[dict]]:
    """Probe the venue point and four points 15 m away; each probe snaps to the nearest
    panorama, so we get a handful of distinct camera positions along the street."""
    probes = [(lat, lng)] + [geo.offset(lat, lng, b, 15) for b in (0, 90, 180, 270)]
    seen: dict[str, View] = {}
    rejected = []
    for plat, plng in probes:
        m = _meta(plat, plng, client)
        if not m or m["pano_id"] in seen:
            continue
        p = m["location"]
        d = geo.haversine_m(p["lat"], p["lng"], lat, lng)
        v = View(
            pano_id=m["pano_id"], pano_lat=p["lat"], pano_lng=p["lng"], date=m.get("date", ""),
            distance_m=round(d, 1),
            heading=round(geo.bearing_deg(p["lat"], p["lng"], lat, lng), 1),
            fov=round(geo.fov_for(d, config.SV_TARGET_FACADE_WIDTH_M, config.SV_FOV_MIN, config.SV_FOV_MAX), 1),
        )
        seen[v.pano_id] = v
        if not (config.SV_MIN_PANO_DISTANCE_M <= d <= config.SV_MAX_PANO_DISTANCE_M):
            rejected.append({"pano_id": v.pano_id, "reason": f"pano {d:.0f} m from venue (outside {config.SV_MIN_PANO_DISTANCE_M}-{config.SV_MAX_PANO_DISTANCE_M} m)"})
        elif _age_years(v.date) > config.SV_MAX_AGE_YEARS:
            rejected.append({"pano_id": v.pano_id, "reason": f"imagery from {v.date}, older than {config.SV_MAX_AGE_YEARS} years"})
    ok = [v for v in seen.values() if v.pano_id not in {r["pano_id"] for r in rejected}]
    # ~10 m is the sweet spot: across a typical street, door large enough to measure.
    ok.sort(key=lambda v: abs(v.distance_m - 10))
    return ok[: config.SV_MAX_ATTEMPTS], rejected


def fetch(view: View, client: httpx.Client) -> bytes:
    r = client.get(
        IMG_URL,
        params={
            "size": f"{config.SV_SIZE}x{config.SV_SIZE}", "pano": view.pano_id, "heading": view.heading,
            "fov": view.fov, "pitch": view.pitch, "return_error_code": "true", "key": config.GOOGLE_MAPS_API_KEY,
        },
    )
    r.raise_for_status()
    return r.content
