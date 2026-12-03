"""All tunable numbers live here so every threshold in design.md maps to one line of code."""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:  # dotenv is optional
    pass

GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Models are configurable because Google renames them often.
GEMINI_VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-3.8-flash")
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-2.1")

ROOT = Path(__file__).resolve().parents[2]
CATALOG_DIR = ROOT / "pipeline" / "catalog"
OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", ROOT / "web" / "public" / "data"))

# ---- candidate discovery -------------------------------------------------
SEARCH_AREAS = [
    "Stoke Newington, London",
    "Hackney, London",
    "Islington, London",
]
SEARCH_QUERIES = ["independent cafe", "hair salon", "neighbourhood restaurant"]
PLACES_PAGE_SIZE = 20          # Text Search maximum per page
PLACES_MAX_PAGES = 2           # pages fetched per query via nextPageToken
ALLOWED_PRIMARY_TYPES = {
    "cafe", "coffee_shop", "restaurant", "bakery", "hair_salon", "beauty_salon",
    "barber_shop", "bar", "wine_bar", "brunch_restaurant", "breakfast_restaurant",
    "italian_restaurant", "mediterranean_restaurant", "french_restaurant", "nail_salon",
    "deli", "tea_house",
}
# Very high review counts are a weak signal of a chain / destination venue.
MAX_REVIEW_COUNT = 2500
# The same normalised name at this many addresses in our own results => likely a chain.
CHAIN_MIN_ADDRESSES = 2
# Candidates are tried closest-first to this review count (established but small).
TARGET_REVIEW_COUNT = 250

# ---- capture ---------------------------------------------------------------
# API errors that mean every later call will fail too (bad key, billing, API disabled):
# these stop the run. Anything else (429/5xx, bad JSON, corrupt image) only fails that attempt.
FATAL_HTTP_STATUSES = {401, 402, 403}
SV_SIZE = 640                  # Street View Static API hard maximum
SV_MAX_PANO_DISTANCE_M = 35    # further than this and the shop is a few pixels wide
SV_MIN_PANO_DISTANCE_M = 4     # closer than this and we only see a slice of the door
SV_TARGET_FACADE_WIDTH_M = 9   # how much frontage we want in frame
SV_FOV_MIN, SV_FOV_MAX = 45, 90
SV_MAX_ATTEMPTS = 3            # panoramas tried before falling back to Places photos
SV_MAX_AGE_YEARS = 6           # older imagery may show a different business
SV_GOOGLE_ONLY = True          # skip user-contributed panos (copyright not "© Google"): mostly interiors
PLACES_PHOTO_MAX_ATTEMPTS = 4

# ---- framing accept bar (applied to the vision model's JSON) -----------------
MIN_DOOR_HEIGHT_FRAC = 0.14    # door must be >= 14% of image height to measure scale
MIN_IMAGE_QUALITY = 3          # 1..5
MIN_TARGET_CONFIDENCE = 0.6    # "this is the named business" confidence
MAX_EXISTING_GREENERY = "some"  # "lots" => venue is already dressed, reject

# ---- geometry ----------------------------------------------------------------
DOOR_HEIGHT_M = 2.05           # UK commercial entrance door leaf incl. frame, typical
SINGLE_DOOR_WIDTH_M = 0.85     # used instead of height when the door is unusually tall
TALL_DOOR_ASPECT = 2.9         # height/width above this => fanlight/transom door, scale from width
DOOR_WIDTH_RANGE_M = (0.7, 2.2)  # single to double door; outside this the box is suspect
PLANTER_SETBACK_M = 0.35       # planters stand this far in front of the facade line
DOOR_GAP_M = 0.25              # clearance between door frame and planter
SELECT_TOP_N = 3               # target: venues that must pass render + QA
CAPTURE_SPARES = 3             # extra venues captured per round, so ranking has a choice and failures have backups
MAX_CANDIDATES_TO_CAPTURE = 30  # cost cap: candidates tried across all rounds (each costs up to 7 vision calls)

# ---- harmonisation / QA -------------------------------------------------------
HARMONISE = os.getenv("HARMONISE", "1") == "1"
ALIGN_MAX_MEAN_DIFF = 14.0     # mean abs diff (0-255) outside the edit zone; above = model moved the scene
GAIN_CLAMP = (0.75, 1.25)      # how far the AI relight may brighten/darken product pixels
MIN_REALISM_SCORE = 3          # 1..5 from the QA judge
