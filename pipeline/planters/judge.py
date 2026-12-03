"""Vision-model judgements. Prompts are kept here verbatim so design.md can quote them."""
from __future__ import annotations

from . import config, gemini

FRONTAGE_PROMPT = """You are screening street photos for an outdoor-planter company.
Target business: "{name}", a {kind} at {address}.

Look at the photo and answer ONLY with JSON matching this schema:
{{
  "shows_target_business": number,        // 0..1 confidence this photo shows the frontage of the target business (signage, shopfront). 0 if signage names a different business.
  "signage_text": string,                // readable signage text, "" if none
  "is_exterior_street_view": boolean,     // outside, looking at the shopfront from the street/pavement (false for interiors, food close-ups, menus, people)
  "entrance_visible": boolean,           // the target's customer entrance door is in frame
  "entrance_box": [ymin, xmin, ymax, xmax], // door opening incl. frame, normalised 0-1000; [] if not visible
  "entrance_fully_in_frame": boolean,     // top AND bottom (threshold at pavement) of the door are both visible
  "entrance_obstructed": boolean,         // a vehicle, bus stop, scaffolding or person hides more than a third of the door
  "existing_greenery": "none" | "some" | "lots", // planters, trees in pots, hanging baskets, flower boxes at THIS frontage
  "space_left_of_door": boolean,          // clear pavement directly left of the door wide enough for a ~0.6 m planter (no bins, bikes, A-boards, steps, tables)
  "space_right_of_door": boolean,
  "people_or_objects_left": boolean,      // a person (standing, sitting, passing), bike, bin, A-board, table or other object is where a planter would stand just left of the door
  "people_or_objects_right": boolean,     // same, just right of the door
  "vehicle_in_front_left": boolean,       // a parked or stopped car, van, bus or bike at the kerb directly in front of the spot left of the door (hides it or blocks the pavement)
  "vehicle_in_front_right": boolean,      // same, right of the door
  "outdoor_seating_or_furniture": boolean, // tables, chairs, benches, parasols or display stands belonging to THIS venue set out on the pavement in front of it
  "other_doors": [[ymin, xmin, ymax, xmax]], // every OTHER door in frame (neighbours' shops, flat entrances, fire exits, side doors), normalised 0-1000; [] if none
  "ground_y_left": integer,               // 0-1000: image row where the pavement meets the building just left of the door (-1 if not visible)
  "ground_y_right": integer,              // same, just right of the door. Differs from the door threshold if there is a step or recess.
  "facade_tone": "dark" | "light" | "warm" | "mid", // dominant colour of the shopfront around the door: dark (black/navy/dark green), light (white/cream/pastel), warm (brick, timber, terracotta), mid (grey, other)
  "image_quality": integer,               // 1..5: sharpness, exposure, no heavy blur/glare
  "bareness": integer,                    // 0..10: how much the entrance would visibly benefit from planters (10 = bare, plain, unadorned)
  "reason": string                        // one sentence
}}"""

QA_PROMPT = """You are the last quality gate before a sales visual is emailed to a venue owner.
Image 1 is the original photo of their shopfront. Image 2 is our edited version with planters added.
Image 3 shows the real product we sell. Judge image 2 harshly; a bad image costs us the client.

Answer ONLY with JSON:
{
  "realism": integer,                 // 1..5, 5 = indistinguishable from a real photo
  "planters_grounded": boolean,       // sit on the pavement with contact shadow; not floating or sinking
  "scale_plausible": boolean,         // size is believable next to the door, people and windows
  "perspective_plausible": boolean,   // not tilted, mirrored, or viewed from a different angle than the street
  "blocks_entrance": boolean,         // planters cover the door opening or block the way in
  "product_matches_reference": boolean, // planter shape, material and colour match image 3
  "building_altered": boolean,        // anything other than the planters/shadows changed vs image 1
  "artifacts": string,                // visible halos, cut-out edges, duplicated objects; "" if none
  "verdict": "send" | "reject",
  "reason": string
}"""

KIND = {
    "cafe": "cafe", "coffee_shop": "coffee shop", "restaurant": "restaurant", "hair_salon": "hair salon",
    "beauty_salon": "beauty salon", "barber_shop": "barber", "bakery": "bakery",
}


def assess_frontage(img: bytes, mime: str, name: str, primary_type: str, address: str) -> dict:
    prompt = FRONTAGE_PROMPT.format(name=name, kind=KIND.get(primary_type, primary_type.replace("_", " ") or "business"), address=address)
    return gemini.judge(prompt, [(img, mime)])


def framing_verdict(a: dict, img_h: int) -> tuple[bool, str]:
    """Our accept bar, applied in code (the model only reports observations)."""
    if not a.get("is_exterior_street_view"):
        return False, "not an exterior view of a shopfront"
    if a.get("shows_target_business", 0) < config.MIN_TARGET_CONFIDENCE:
        return False, f"probably not the target business (confidence {a.get('shows_target_business')}, signage '{a.get('signage_text', '')}')"
    if not a.get("entrance_visible") or len(a.get("entrance_box") or []) != 4:
        return False, "entrance not visible (camera likely facing the wrong way or door off-frame)"
    if not a.get("entrance_fully_in_frame"):
        return False, "door top or threshold cut off: cannot measure scale"
    if a.get("entrance_obstructed"):
        return False, "entrance obstructed (vehicle / person / scaffolding)"
    y0, _, y1, _ = a["entrance_box"]
    if (y1 - y0) / 1000 < config.MIN_DOOR_HEIGHT_FRAC:
        return False, f"door only {(y1 - y0) / 10:.0f}% of image height: too far away to place products accurately"
    if a.get("image_quality", 0) < config.MIN_IMAGE_QUALITY:
        return False, f"image quality {a.get('image_quality')}/5"
    if a.get("existing_greenery") == "lots":
        return False, "frontage already dressed with greenery: not a prospect"
    if a.get("outdoor_seating_or_furniture"):
        return False, "pavement already in use (seating/furniture)"
    if not (a.get("space_left_of_door") or a.get("space_right_of_door")):
        return False, "no clear pavement beside the door for a planter"
    if not (side_free(a, "left") or side_free(a, "right")):
        return False, "pavement beside the door occupied by people, objects or vehicles"
    return True, "accepted"


def side_free(a: dict, side: str) -> bool:
    """A side is usable only if there is space AND nobody/nothing is standing in it AND no
    vehicle is parked in front of it."""
    return (bool(a.get(f"space_{side}_of_door")) and not a.get(f"people_or_objects_{side}")
            and not a.get(f"vehicle_in_front_{side}"))


def occupied_sides(a: dict) -> int:
    """0 = no people/objects/vehicles either side of the door (preferred frame), up to 2."""
    return sum(bool(a.get(f"people_or_objects_{s}") or a.get(f"vehicle_in_front_{s}")) for s in ("left", "right"))


def other_door_boxes(a: dict) -> list[list[int]]:
    """The model's other_doors, keeping only well-formed [ymin, xmin, ymax, xmax] boxes."""
    out = []
    for b in a.get("other_doors") or []:
        if isinstance(b, (list, tuple)) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b) \
                and b[2] > b[0] and b[3] > b[1]:
            out.append([int(v) for v in b])
    return out


def qa(original: bytes, edited: bytes, reference: bytes) -> dict:
    return gemini.judge(QA_PROMPT, [(original, "image/jpeg"), (edited, "image/jpeg"), (reference, "image/png")])
