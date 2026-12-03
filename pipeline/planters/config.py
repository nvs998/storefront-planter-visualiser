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

# Capture order by venue type. From capture rejection rates observed in our runs:
# cafes/coffee shops mostly fail on outdoor seating; salons and barbers usually
# have a bare door and clear pavement.
CAPTURE_TYPE_PRIORITY = [
    ["hair_salon", "barber_shop", "beauty_salon", "nail_salon"],
    ["bakery", "deli", "tea_house"],
    ["*_restaurant", "restaurant"],
    ["cafe", "coffee_shop"],
]

# ---- capture ---------------------------------------------------------------
# API errors that mean every later call will fail too (bad key, billing, API disabled):
# these stop the run. Anything else (429/5xx, bad JSON, corrupt image) only fails that attempt.
FATAL_HTTP_STATUSES = {401, 402, 403}
SV_SIZE = 640                  # Street View Static API hard maximum
SV_MAX_PANO_DISTANCE_M = 35    # further than this and the shop is a few pixels wide
SV_MIN_PANO_DISTANCE_M = 4     # closer than this and we only see a slice of the door
SV_TARGET_FACADE_WIDTH_M = 9   # how much frontage we want in frame
SV_FOV_MIN, SV_FOV_MAX = 25, 90  # lower min: distant panoramas zoom in to keep ~9 m of frontage in frame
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
DOOR_GAP_M = 0.25              # clearance between door frame and planter (preferred position)
MIN_DOOR_GAP_M = 0.10          # placement search may slide a planter toward the door down to this gap
PLACEMENT_STEP_M = 0.05        # slide step for the placement search
FALLBACK_PRODUCT = "charcoal_round"  # smallest footprint: tried next when the chosen product fits no side

# ---- scene-matched contact shadow ----------------------------------------------
# A pavement patch below/beside each footprint is sampled (product pixels excluded). Its luminance std
# (local contrast) and mean set t in 0..1: 0 = flat overcast pavement, 1 = sunny, hard-shadowed pavement.
SHADOW_STD_RANGE = (12.0, 40.0)     # L* std (0-255 scale) mapped to 0..1; saved captures span ~12-42
                                    # (std also rises with clutter: tiles, gratings, people, not only sun)
SHADOW_LUM_RANGE = (70.0, 170.0)    # L* mean mapped to 0..1 (very dark pavement hides shadows anyway)
SHADOW_CONTRAST_WEIGHT = 0.7        # t = w * contrast + (1 - w) * brightness
SHADOW_OPACITY_MIN, SHADOW_OPACITY_MAX = 0.45, 0.80   # contact-shadow opacity at t=0 / t=1
SHADOW_BLUR_MIN, SHADOW_BLUR_MAX = 0.03, 0.08         # contact-shadow blur sigma x footprint width, at t=1 / t=0
CONTACT_LINE_OPACITY = 0.9          # thin dark line at the base, always (never floating)
SHARPNESS_MAX_SIGMA = 0.8           # cap on the blur used to match product sharpness to the scene

# ---- step 2 edit zone ------------------------------------------------------------
EDIT_ZONE_WIDTH_X_FOOTPRINT = 1.5   # edit zone width around each base, x footprint width
EDIT_ZONE_BAND_X_HEIGHT = 0.25      # edit zone half-height around the base, x planter height
SELECT_TOP_N = 3               # target: venues that must pass render + QA
CAPTURE_SPARES = 3             # extra venues captured per round, so ranking has a choice and failures have backups
MAX_CANDIDATES_TO_CAPTURE = 25  # hard cap: candidates captured (attempted) across all rounds; each costs up to 7 vision calls

# ---- harmonisation / QA -------------------------------------------------------
HARMONISE = os.getenv("HARMONISE", "1") == "1"
ALIGN_MAX_MEAN_DIFF = 14.0     # mean abs diff (0-255) outside the edit zone; above = model moved the scene
GAIN_CLAMP = (0.75, 1.25)      # how far the AI relight may brighten/darken product pixels
MIN_REALISM_SCORE = 3          # 1..5 from the QA judge
