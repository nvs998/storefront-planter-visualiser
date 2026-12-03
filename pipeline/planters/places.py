"""Candidate discovery with the Google Places API (New)."""
from __future__ import annotations

import re
import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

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
    business_status: str = ""
    photos: list[dict] = field(default_factory=list)
    query: str = ""

    def to_json(self) -> dict:
        d = self.__dict__.copy()
        d["photos"] = len(self.photos)
        return d

    def to_record(self) -> dict:
        """Full record, photo references included, so candidates.json can be reloaded."""
        return asdict(self)

    @classmethod
    def from_record(cls, d: dict) -> "Venue":
        return cls(**{f.name: d[f.name] for f in fields(cls) if f.name in d})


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


def check_response(r: httpx.Response, label: str = "Places API") -> None:
    """Like raise_for_status, but keeps Google's error body (it names the real cause).
    The URL's query string is dropped so a key passed as ?key= never reaches logs."""
    if r.is_error:
        raise httpx.HTTPStatusError(
            f"{label} {r.status_code} for {r.request.url.copy_with(query=None)}: {r.text[:1000]}",
            request=r.request, response=r,
        )


def search(query: str, client: httpx.Client) -> list[Venue]:
    places: list[dict] = []
    body = {"textQuery": query, "pageSize": config.PLACES_PAGE_SIZE, "regionCode": "GB"}
    for _ in range(config.PLACES_MAX_PAGES):
        r = client.post(
            SEARCH_URL,
            headers={"X-Goog-Api-Key": config.GOOGLE_MAPS_API_KEY, "X-Goog-FieldMask": FIELDS + ",nextPageToken"},
            json=body,
        )
        check_response(r)
        j = r.json()
        places += j.get("places", [])
        token = j.get("nextPageToken")
        if not token:
            break
        body = {**body, "pageToken": token}  # other parameters must stay identical
    out = []
    for p in places:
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
                business_status=p.get("businessStatus", ""),
                photos=p.get("photos", []),
                query=query,
            )
        )
    return out


def _type_rank(primary_type: str) -> float:
    """Index of the first CAPTURE_TYPE_PRIORITY group matching the type ("*_restaurant" matches any
    type ending in _restaurant). Unmatched types rank just before the last group (cafes)."""
    t = primary_type or ""
    for i, group in enumerate(config.CAPTURE_TYPE_PRIORITY):
        for pat in group:
            if t == pat or (pat.startswith("*") and t.endswith(pat[1:])):
                return i
    return len(config.CAPTURE_TYPE_PRIORITY) - 1.5


def discover(client: httpx.Client) -> tuple[list[Venue], list[dict]]:
    """Return (candidates that pass the cheap filters, rejections with reasons)."""
    seen: dict[str, Venue] = {}
    for area in config.SEARCH_AREAS:
        for q in config.SEARCH_QUERIES:
            for v in search(f"{q} in {area}", client):
                seen.setdefault(v.place_id, v)
    venues = list(seen.values())

    # A name that appears at several different addresses in our own results is a chain.
    name_counts: dict[str, int] = {}
    for v in venues:
        name_counts[_norm(v.name)] = name_counts.get(_norm(v.name), 0) + 1

    keep, rejected = [], []
    for v in venues:
        reason = None
        if not v.business_status:
            reason = "status unknown"
        elif v.business_status != "OPERATIONAL":
            reason = f"business status {v.business_status}"
        elif _norm(v.name) in CHAINS or any(_norm(v.name).startswith(c + " ") for c in CHAINS):
            reason = "known chain"
        elif name_counts[_norm(v.name)] >= config.CHAIN_MIN_ADDRESSES:
            reason = "same name at several addresses (likely chain)"
        elif v.primary_type and v.primary_type not in config.ALLOWED_PRIMARY_TYPES:
            reason = f"type '{v.primary_type}' not street-facing hospitality/beauty"
        elif v.rating_count > config.MAX_REVIEW_COUNT:
            reason = f"{v.rating_count} reviews: destination/chain-scale venue"
        elif not re.match(r"^\d", v.address.strip()):
            reason = "no street number (likely inside a market, station or mall)"
        if reason:
            rejected.append({"stage": "discovery", "name": v.name, "address": v.address, "reason": reason,
                             "venue": v.to_json()})
        else:
            keep.append(v)
    # Prior: mid-sized review counts first (established but not a destination).
    keep.sort(key=lambda v: (_type_rank(v.primary_type), abs(v.rating_count - config.TARGET_REVIEW_COUNT)))
    return keep, rejected


def save_discovery(keep: list[Venue], rejected: list[dict], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.json").write_text(json.dumps([v.to_record() for v in keep], indent=2))
    (out / "rejected.json").write_text(json.dumps(rejected, indent=2))


def load_discovery(out: Path) -> tuple[list[Venue], list[dict]] | None:
    """Reload a previous discovery, or None if there is none usable (then the caller re-queries).
    Files from before photo references were saved hold a photo count instead and are treated as stale."""
    p = out / "candidates.json"
    if not p.exists():
        return None
    recs = json.loads(p.read_text())
    if any(not isinstance(r.get("photos"), list) for r in recs):
        return None
    r = out / "rejected.json"
    return [Venue.from_record(x) for x in recs], (json.loads(r.read_text()) if r.exists() else [])


def photo_bytes(photo_name: str, client: httpx.Client, max_px: int = 1600) -> bytes:
    r = client.get(
        f"https://places.googleapis.com/v1/{photo_name}/media",
        params={"maxWidthPx": max_px, "maxHeightPx": max_px, "key": config.GOOGLE_MAPS_API_KEY},
        follow_redirects=True,
    )
    check_response(r)
    return r.content
