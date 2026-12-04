// Shape of public/data/manifest.json written by the Python pipeline.

export type Assessment = {
  shows_target_business?: number;
  signage_text?: string;
  is_exterior_street_view?: boolean;
  entrance_visible?: boolean;
  entrance_box?: number[];
  existing_greenery?: string;
  space_left_of_door?: boolean;
  space_right_of_door?: boolean;
  people_or_objects_left?: boolean;
  people_or_objects_right?: boolean;
  vehicle_in_front_left?: boolean;
  vehicle_in_front_right?: boolean;
  ground_y_left?: number; // 0-1000 row where the pavement meets the facade
  ground_y_right?: number;
  other_doors?: number[][]; // [ymin, xmin, ymax, xmax], 0-1000
  facade_tone?: string;
  image_quality?: number;
  bareness?: number;
  reason?: string;
};

export type Attempt = {
  source: "street_view" | "google_business_photo";
  accepted: boolean;
  reason: string;
  image: string | null;
  pano_id?: string;
  view?: { distance_m: number; heading: number; fov: number; date: string; pano_id: string };
  assessment?: Assessment;
  authors?: string[];
  chosen?: boolean; // the accepted framing the pipeline used (set when several were accepted)
};

export type DoorHit = { side: string; door_box: number[]; footprint_strip: number[] };
export type Check = {
  check: string;
  pass: boolean;
  value?: number | DoorHit[]; // a list of overlapping door boxes for "planters clear of neighbouring doors"
  value_m?: number;
  skipped?: boolean; // informational: e.g. a side that does not fit in frame and was dropped
  reason?: string; // why a skipped side was dropped
  gap_m?: number; // placement search: final planter-to-door gap
  slide_m?: number; // placement search: how far it slid toward the door from DOOR_GAP_M
  slid_for?: string[];
};

export type QA = {
  stage: "step1" | "step2";
  image: string;
  send: boolean;
  error?: string; // set instead of `result` when the QA call itself failed
  result?: {
    realism?: number;
    planters_grounded?: boolean;
    scale_plausible?: boolean;
    perspective_plausible?: boolean;
    blocks_entrance?: boolean;
    product_matches_reference?: boolean;
    building_altered?: boolean;
    artifacts?: string;
    verdict?: string;
    reason?: string;
  };
};

export type Render = {
  product: string;
  geometry: Record<string, unknown>;
  checks: Check[];
  step1_image?: string;
  harmonise?: { accepted: boolean; reason?: string; outside_mean_abs_diff?: number; threshold?: number };
  qa?: QA[];
  outcome?: string;
  failed_checks?: string[];
};

export type Venue = {
  place_id: string;
  name: string;
  address: string;
  postcode: string;
  primary_type: string;
  rating_count: number;
  website: string | null;
  maps_uri: string | null;
  business_status?: string;
  types?: string[];
  query?: string;
};

export type Selected = {
  venue: Venue;
  dir: string;
  status: string;
  capture: {
    source: string;
    attribution: string;
    attempts: Attempt[];
    assessment: Assessment;
    fov: number | null;
    view?: Attempt["view"];
    door_px?: number[];
  };
  renders: Render[];
  product: string;
  product_name: string;
  final_image: string;
  final_stage: "step1" | "step2";
};

export type Rejected = {
  stage: string;
  name: string;
  address: string;
  reason: string;
  dir?: string;
  attempts?: Attempt[];
  renders?: Render[]; // render-stage rejections: every product tried, with its checks and QA
};

export type Manifest = {
  generated_at: string;
  runtime_s: number;
  models: { vision: string; image: string | null };
  search: { areas: string[]; queries: string[] };
  funnel: Record<string, number>;
  selected: Selected[];
  rejected: Rejected[];
};

// Client catalogue, copied from pipeline/catalog into public/catalog (Vercel builds web/ only).
export type CatalogProduct = {
  id: string;
  name: string;
  layout: string;
  source: string; // "source/ref_*.png" in pipeline/catalog; served as catalog/ref_*.png
  anchor: { px: number; m: number; what: string };
};
export type CutoutMeta = { px_per_m: number; base_y: number; footprint_x: [number, number] };
