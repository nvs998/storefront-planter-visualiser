"""Candidate discovery with the Google Places API (New)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx

from . import config

SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
FIELDS = ",".join(
    "places." + f
    for f in [
        "id", "displayName", "formattedAddress", "addressComponents", "location", "primaryType",
        "types", "businessStatus", "userRatingCount", "photos", "websiteUri", "googleMapsUri",
    ]
)

# Known multi-site operators in London. Not exhaustive: the duplicate-name check
# below catches chains this list misses.
CHAINS = {
    "starbucks", "costa", "costa coffee", "pret", "pret a manger", "caffe nero", "caffè nero", "nero",
    "gail's", "gails", "gail's bakery", "leon", "itsu", "wasabi", "eat", "paul", "greggs", "joe & the juice",
    "blank street", "black sheep coffee", "grind", "department of coffee and social affairs", "watch house",
    "le pain quotidien", "nando's", "wagamama", "pizza express", "franco manca", "honest burgers", "dishoom",
    "five guys", "byron", "zizzi", "ask italian", "bill's", "côte", "cote", "wildwood", "pho", "yo! sushi",
    "toni & guy", "toni&guy", "rush hair", "headmasters", "supercuts", "regis", "saks", "taylor taylor",
    "blue tit", "electric hair", "duck & waffle", "patty & bun", "flat iron", "boston tea party",
}


@dataclass
class Venue:
    place_id: str
    name: str
    address: str
    postcode: str
    lat: float
    lng: float
    primary_type: str
    types: list[str]
    rating_count: int
    website: str | None
    maps_uri: str | None
    photos: list[dict] = field(default_factory=list)
    query: str = ""

    def to_json(self) -> dict:
        d = self.__dict__.copy()
        d["photos"] = len(self.photos)
        return d


def _norm(name: str) -> str:
    name = name.lower().replace("’", "'")
    name = re.sub(r"\s*[-|–(].*$", "", name)  # "Costa Coffee - Upper St" -> "costa coffee"
    return name.strip()


def _postcode(components: list[dict], address: str) -> str:
    for c in components or []:
        if "postal_code" in c.get("types", []):
            return c.get("longText", "")
    m = re.search(r"[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}", address)
    return m.group(0) if m else ""


def search(query: str, client: httpx.Client) -> list[Venue]:
    r = client.post(
        SEARCH_URL,
        headers={"X-Goog-Api-Key": config.GOOGLE_MAPS_API_KEY, "X-Goog-FieldMask": FIELDS},
        json={"textQuery": query, "pageSize": config.MAX_RESULTS_PER_QUERY, "regionCode": "GB"},
    )
    r.raise_for_status()
    out = []
    for p in r.json().get("places", []):
        out.append(
            Venue(
                place_id=p["id"],
                name=p.get("displayName", {}).get("text", ""),
                address=p.get("formattedAddress", ""),
                postcode=_postcode(p.get("addressComponents", []), p.get("formattedAddress", "")),
                lat=p["location"]["latitude"],
                lng=p["location"]["longitude"],
                primary_type=p.get("primaryType", ""),
                types=p.get("types", []),
                rating_count=p.get("userRatingCount", 0),
                website=p.get("websiteUri"),
                maps_uri=p.get("googleMapsUri"),
                photos=p.get("photos", []),
                query=query,
            )
        )
        out[-1]._status = p.get("businessStatus", "")  # type: ignore[attr-defined]
    return out


def discover(client: httpx.Client) -> tuple[list[Venue], list[dict]]:
    """Return (candidates that pass the cheap filters, rejections with reasons)."""
    seen: dict[str, Venue] = {}
    for area in config.SEARCH_AREAS:
        for q in config.SEARCH_QUERIES:
            for v in search(f"{q} in {area}", client):
                seen.setdefault(v.place_id, v)
    venues = list(seen.values())

    # A name that appears at 2+ different addresses in our own results is a chain.
    name_counts: dict[str, int] = {}
    for v in venues:
        name_counts[_norm(v.name)] = name_counts.get(_norm(v.name), 0) + 1

    keep, rejected = [], []
    for v in venues:
        reason = None
        if getattr(v, "_status", "OPERATIONAL") != "OPERATIONAL":
            reason = f"business status {v._status}"  # type: ignore[attr-defined]
        elif _norm(v.name) in CHAINS or any(_norm(v.name).startswith(c + " ") for c in CHAINS):
            reason = "known chain"
        elif name_counts[_norm(v.name)] > 1:
            reason = "same name at several addresses (likely chain)"
        elif v.primary_type and v.primary_type not in config.ALLOWED_PRIMARY_TYPES:
            reason = f"type '{v.primary_type}' not street-facing hospitality/beauty"
        elif v.rating_count > config.MAX_REVIEW_COUNT:
            reason = f"{v.rating_count} reviews: destination/chain-scale venue"
        elif not re.match(r"^\d", v.address.strip()):
            reason = "no street number (likely inside a market, station or mall)"
        if reason:
            rejected.append({"stage": "discovery", "name": v.name, "address": v.address, "reason": reason})
        else:
            keep.append(v)
    # Prior: mid-sized review counts first (established but not a destination).
    keep.sort(key=lambda v: abs(v.rating_count - 250))
    return keep, rejected


def photo_bytes(photo_name: str, client: httpx.Client, max_px: int = 1600) -> bytes:
    r = client.get(
        f"https://places.googleapis.com/v1/{photo_name}/media",
        params={"maxWidthPx": max_px, "maxHeightPx": max_px, "key": config.GOOGLE_MAPS_API_KEY},
        follow_redirects=True,
    )
    r.raise_for_status()
    return r.content
