import Compare from "./Compare";
import type { Assessment, Attempt, QA, Render, Selected } from "@/lib/types";

// A venue's journey through the pipeline as a numbered timeline. Everything comes from manifest.json
// (no re-run); step numbers are the same on every card.

const TYPE: Record<string, string> = {
  cafe: "Cafe", coffee_shop: "Coffee shop", restaurant: "Restaurant", hair_salon: "Hair salon",
  beauty_salon: "Beauty salon", barber_shop: "Barber", bakery: "Bakery",
};

// Discovery filters, in the order places.discover() applies them (thresholds from pipeline/planters/config.py).
// A selected venue passed all of them.
const FILTERS = (v: Selected["venue"]) => [
  `Business status ${v.business_status || "OPERATIONAL"} (not closed)`,
  "Not a known chain",
  "Name not found at several addresses (not a likely chain)",
  `Type ${v.primary_type} is street-facing hospitality/beauty`,
  `${v.rating_count} reviews: under 2,500, so not a destination/chain-scale venue`,
  "Address has a street number (not inside a market, station or mall)",
];

const DOOR_HEIGHT_M = 2.05; // config.DOOR_HEIGHT_M
const DOOR_WIDTH_M = 0.85; // config.SINGLE_DOOR_WIDTH_M (tall doors with a fanlight)

function fmt(v: unknown, d = 2) {
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(d);
  return v == null ? "n/a" : String(v);
}

// Same rule as the pipeline's capture(): among accepted framings, use the one with the fewest sides
// that have people/objects or a vehicle beside the door; on a tie the earlier framing is kept.
function occupied(a?: Assessment): string[] {
  const out: string[] = [];
  for (const side of ["left", "right"] as const) {
    const what = [a?.[`people_or_objects_${side}`] && "people/objects", a?.[`vehicle_in_front_${side}`] && "a vehicle"].filter(Boolean);
    if (what.length) out.push(`${what.join(" and ")} on the ${side}`);
  }
  return out;
}

const sideFree = (a: Assessment | undefined, side: "left" | "right") =>
  !!a?.[`space_${side}_of_door`] && !a?.[`people_or_objects_${side}`] && !a?.[`vehicle_in_front_${side}`];

function whyNotFree(a: Assessment | undefined, side: "left" | "right") {
  if (sideFree(a, side)) return "yes";
  const occ = occupied(a).find((o) => o.endsWith(side));
  return occ ? `no (${occ})` : "no (no clear pavement)";
}

function describe(t: Attempt, i: number) {
  const where = t.view ? `${t.view.heading}° heading, ${t.view.distance_m} m map distance` : "Business photo";
  return `attempt ${i + 1} (${t.source === "street_view" ? "Street View" : "Google Business photo"}, ${where})`;
}

// Why step 2 is not the version sent (or "" when it was sent).
function step2Problem(render: Render, sentStage: string): string {
  if (sentStage === "step2") return "";
  const h = render.harmonise;
  if (!h) return "Not run: AI pass disabled (--no-harmonise)";
  if (!h.accepted) {
    const diff = h.outside_mean_abs_diff !== undefined ? ` (diff ${h.outside_mean_abs_diff} / max ${h.threshold})` : "";
    return `Rejected: ${h.reason ?? "AI pass failed"}${diff}`;
  }
  const q = render.qa?.find((x) => x.stage === "step2");
  if (q?.error) return `Rejected: QA call failed (${q.error})`;
  if (q?.result) return `Rejected by QA: realism ${q.result.realism}/5${q.result.reason ? `, ${q.result.reason}` : ""}`;
  return "Rejected";
}

// QA judge fields and the value each must have for the image to be sent (pipeline.render()).
function qaChecks(q: QA): { label: string; ok: boolean; info?: boolean }[] {
  const r = q.result ?? {};
  return [
    { label: `Realism ${r.realism ?? "?"}/5 (needs ≥ 3)`, ok: (r.realism ?? 0) >= 3 },
    { label: `Verdict: ${r.verdict ?? "none"}`, ok: r.verdict === "send" },
    { label: "Planters grounded (contact shadow, not floating)", ok: !!r.planters_grounded },
    { label: "Scale plausible next to the door", ok: !!r.scale_plausible },
    { label: "Entrance not blocked", ok: !r.blocks_entrance },
    { label: "Product matches the reference photo", ok: r.product_matches_reference !== false },
    { label: "Building not altered", ok: !r.building_altered },
    { label: "Perspective plausible (reported, not a gate)", ok: !!r.perspective_plausible, info: true },
  ];
}

// Short product names for sentences ("white planters chosen for contrast").
const SHORT: Record<string, string> = {
  charcoal_round: "charcoal planter", corten_pair: "corten planters", white_pair: "white planters",
};

// collapsed: the step body sits in a closed <details>, its title as the summary
function Step({ n, title, collapsed, children }: { n: number; title: string; collapsed?: boolean; children: React.ReactNode }) {
  return (
    <li className="step">
      <span className="step-n">{n}</span>
      <div className="step-body">
        {collapsed ? (
          <details className="step-details">
            <summary><h3>{title}</h3></summary>
            {children}
          </details>
        ) : (
          <>
            <h3>{title}</h3>
            {children}
          </>
        )}
      </div>
    </li>
  );
}

export default function VenueCard({ s, index, total, thumb, frontageSize }: {
  s: Selected; index: number; total: number; thumb?: string; frontageSize?: { w: number; h: number };
}) {
  const v = s.venue;
  const base = `data/${s.dir}/`;
  const render = s.renders.find((r) => r.outcome?.startsWith("accepted")) ?? s.renders[s.renders.length - 1];
  const others = s.renders.filter((r) => r !== render);
  const a = s.capture.assessment;
  const g = render.geometry as Record<string, number | string | number[] | null>;
  const attempts = s.capture.attempts;
  const accepted = attempts.map((t, i) => ({ t, i })).filter(({ t }) => t.accepted);
  const used = accepted.find(({ t }) => t.chosen) ?? accepted[accepted.length - 1];
  const usedA = used?.t.assessment ?? a;

  // step 3 overlay: 0-1000 coordinates on the captured image, boxes as [ymin, xmin, ymax, xmax]
  const eb = usedA?.entrance_box ?? [];
  const [ey0, ex0, ey1, ex1] = eb.length === 4 ? eb : [0, 0, 0, 0];
  const dw = ex1 - ex0;
  const gl = usedA?.ground_y_left || ey1;
  const gr = usedA?.ground_y_right || ey1;
  const otherDoors = usedA?.other_doors ?? [];

  // step 4 overlay: frontage pixels
  const [dx0, dy0, dx1, dy1] = (g.door_px as number[]) ?? s.capture.door_px ?? [0, 0, 0, 0];
  const fromWidth = String(g.scale_from ?? "").startsWith("door width");
  const ppmPlanter = Number(g.px_per_m_planter);
  const planterPx = Number(g.product_height_m) * ppmPlanter;
  const side = render.checks.find((c) => c.check.endsWith("footprint inside frame") && !c.skipped)?.check.split(" ")[0] ?? "left";
  const W = frontageSize?.w ?? 640, H = frontageSize?.h ?? 640;
  const fs = Math.round(W / 30); // label size in image px
  const barX = side === "left" ? Math.max(dx0 - 0.08 * W, 0.05 * W) : Math.min(dx1 + 0.08 * W, 0.95 * W);

  const step2Image =
    render.qa?.find((q) => q.stage === "step2")?.image ?? (render.harmonise?.accepted ? `step2_${render.product}.jpg` : undefined);
  const problem2 = step2Problem(render, s.final_stage);
  const h = render.harmonise;
  const sentQA = render.qa?.find((q) => q.send)?.result;
  const productShort = SHORT[s.product] ?? s.product_name;
  const freeSides = (["left", "right"] as const).filter((sd) => sideFree(usedA, sd));

  // one line: why this venue was picked and what got sent
  const why =
    `Bare frontage (bareness ${a.bareness}/10, ${a.existing_greenery === "none" ? "no greenery" : `${a.existing_greenery} greenery`}), ` +
    `clear pavement ${freeSides.length === 2 ? "on both sides" : freeSides.length ? `on the ${freeSides[0]}` : "beside the door"} of the door; ` +
    `${a.facade_tone} facade, so ${productShort} for contrast; ` +
    `${s.final_stage === "step2" ? "the AI-shadowed version" : "the cut-out version"} passed QA` +
    `${sentQA?.realism !== undefined ? ` at realism ${sentQA.realism}/5` : ""}.`;

  return (
    <article className="card" id={v.place_id}>
      <header className="card-head">
        <div>
          <p className="venue-n">Venue {index + 1} of {total}</p>
          <h2>{v.name}</h2>
          <p className="muted">{TYPE[v.primary_type] ?? v.primary_type.replace(/_/g, " ")} · {v.address}</p>
        </div>
      </header>

      <Compare before={base + "frontage.jpg"} after={base + s.final_image} alt={v.name} />
      <p className="caption">Drag to compare: the building is unchanged, only the planters are added. {s.capture.attribution}.</p>
      <p className="why-line"><strong>Why this venue:</strong> {why}</p>

      <h3 className="pipeline-head">How the pipeline got here</h3>
      <ol className="timeline">
        <Step n={1} title="Found on Google Places" collapsed>
          <dl>
            <dt>Places type</dt>
            <dd>
              {v.primary_type}
              {v.types && v.types.length > 1 && (
                <span className="muted"> (also {v.types.filter((t) => t !== v.primary_type).slice(0, 3).join(", ")})</span>
              )}
            </dd>
            <dt>Reviews</dt><dd>{v.rating_count}</dd>
            {v.query && (<><dt>Search query</dt><dd>&ldquo;{v.query}&rdquo;</dd></>)}
          </dl>
          <p className="sub">Filters passed</p>
          <ul className="checks compact">
            {FILTERS(v).map((f) => <li key={f} className="pass">✓ {f}</li>)}
          </ul>
        </Step>

        <Step n={2} title={`Capture attempts (${attempts.length})`}>
          {attempts.some((t) => !t.image) && (
            <div className="chips">
              {attempts.map((t, i) =>
                t.image ? null : (
                  <span key={i} className="chip">
                    <strong className={t.accepted ? "ok-text" : "bad-text"}>{t.accepted ? "Accepted" : "Rejected"}</strong>
                    {" "}· {t.source === "street_view" ? "Street View" : "Business photo"}, no image fetched: {t.reason}
                  </span>
                ),
              )}
            </div>
          )}
          <div className="attempt-grid">
            {attempts.map((t, i) =>
              !t.image ? null : (
                <figure key={i} className={t.accepted ? "ok" : "no"}>
                  <img src={base + t.image} alt={`attempt ${i + 1}`} loading="lazy" />
                  <figcaption>
                    <strong className={t.accepted ? "ok-text" : "bad-text"}>
                      {t.accepted ? (used?.i === i ? "Accepted · used" : "Accepted") : "Rejected"}
                    </strong>{" "}
                    · {t.source === "street_view" ? "Street View" : "Business photo"}
                    {t.view ? ` · ${t.view.heading}° / ${t.view.distance_m} m map distance` : ""}
                    {!t.accepted && <span className="bad-text block">{t.reason}</span>}
                  </figcaption>
                </figure>
              ),
            )}
          </div>
          {accepted.length > 1 && used && (
            <p className="note">
              Used {describe(used.t, used.i)}, one of {accepted.length} accepted:{" "}
              {occupied(used.t.assessment).length === 0 ? "nothing stands beside the door on either side" : "fewest occupied sides"}
              {accepted
                .filter(({ i }) => i !== used.i)
                .map(({ t, i }) => {
                  const occ = occupied(t.assessment);
                  return `; ${describe(t, i)} not used${occ.length ? ` (${occ.join(", ")} of the door)` : " (an equally clean framing came first)"}`;
                })
                .join("")}
              .
            </p>
          )}
        </Step>

        <Step n={3} title="Vision check">
          <div className="split">
            <figure className="overlay">
              <div className="ov-wrap">
                {used?.t.image && <img src={base + used.t.image} alt="accepted frame with the vision model's observations drawn on it" />}
                <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden>
                  {(["left", "right"] as const).map((sd) => {
                    const free = sideFree(usedA, sd);
                    const y = sd === "left" ? gl : gr;
                    const x0 = sd === "left" ? Math.max(0, ex0 - 1.3 * dw) : ex1;
                    const x1 = sd === "left" ? ex0 : Math.min(1000, ex1 + 1.3 * dw);
                    const top = y - 0.45 * (ey1 - ey0);
                    return (
                      <g key={sd}>
                        <rect x={x0} y={top} width={x1 - x0} height={y - top} className={free ? "ov-free" : "ov-busy"} />
                        <line x1={sd === "left" ? 0 : ex1} x2={sd === "left" ? ex0 : 1000} y1={y} y2={y} className="ov-ground" />
                      </g>
                    );
                  })}
                  {otherDoors.map((b, i) => (
                    <rect key={i} x={b[1]} y={b[0]} width={b[3] - b[1]} height={b[2] - b[0]} className="ov-other" />
                  ))}
                  <rect x={ex0} y={ey0} width={dw} height={ey1 - ey0} className="ov-door" />
                </svg>
              </div>
              <figcaption className="legend">
                <span><i className="k-door" /> detected entrance</span>
                <span><i className="k-ground" /> ground line</span>
                <span><i className="k-free" /> free space</span>
                <span><i className="k-busy" /> not free</span>
                {otherDoors.length > 0 && <span><i className="k-other" /> other doors</span>}
              </figcaption>
            </figure>
            <dl>
              <dt>Free left</dt><dd>{whyNotFree(usedA, "left")}</dd>
              <dt>Free right</dt><dd>{whyNotFree(usedA, "right")}</dd>
              <dt>Bareness</dt><dd>{a.bareness}/10</dd>
              <dt>Existing greenery</dt><dd>{a.existing_greenery}</dd>
              <dt>Facade tone</dt><dd>{a.facade_tone} → {productShort} chosen for contrast</dd>
              <dt>Product chosen</dt>
              <dd className="product">
                {thumb && <img src={thumb} alt="" className="product-thumb" />}
                {s.product_name}
              </dd>
              <dt>Signage read</dt><dd>{a.signage_text || "none"}</dd>
              {s.capture.view && (<><dt>Map distance</dt><dd>{s.capture.view.distance_m} m (panorama to the venue&apos;s map pin)</dd></>)}
              <dt>Model said</dt><dd>{a.reason}</dd>
            </dl>
          </div>
        </Step>

        <Step n={4} title="Scale" collapsed>
          <div className="split">
            <figure className="overlay">
              <div className="ov-wrap">
                <img src={base + "frontage.jpg"} alt="frontage with the scale reference drawn on it" />
                <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" aria-hidden>
                  <rect x={dx0} y={dy0} width={dx1 - dx0} height={dy1 - dy0} className="ov-door" />
                  {fromWidth ? (
                    <g className="ov-dim">
                      <line x1={dx0} x2={dx1} y1={dy1 + fs * 0.6} y2={dy1 + fs * 0.6} />
                      <text x={(dx0 + dx1) / 2} y={dy1 + fs * 1.9} textAnchor="middle" fontSize={fs}>
                        {DOOR_WIDTH_M} m ref = {dx1 - dx0} px
                      </text>
                    </g>
                  ) : (
                    <g className="ov-dim">
                      <line x1={(dx0 + dx1) / 2} x2={(dx0 + dx1) / 2} y1={dy0} y2={dy1} />
                      <text x={(dx0 + dx1) / 2} y={dy0 - fs * 0.5} textAnchor="middle" fontSize={fs}>
                        {DOOR_HEIGHT_M} m ref = {dy1 - dy0} px
                      </text>
                    </g>
                  )}
                  <g className="ov-planter">
                    <line x1={barX} x2={barX} y1={dy1 - planterPx} y2={dy1} />
                    <line x1={barX - fs / 2} x2={barX + fs / 2} y1={dy1 - planterPx} y2={dy1 - planterPx} />
                    <line x1={barX - fs / 2} x2={barX + fs / 2} y1={dy1} y2={dy1} />
                    <text x={side === "left" ? barX + fs / 2 : barX - fs / 2} y={dy1 - planterPx - fs * 0.5}
                      textAnchor={side === "left" ? "end" : "start"} fontSize={fs}>
                      planter {Math.round(planterPx)} px
                    </text>
                  </g>
                </svg>
              </div>
            </figure>
            <dl>
              <dt>Reference</dt>
              <dd>{fromWidth ? `door width = ${DOOR_WIDTH_M} m (tall door with a fanlight)` : `door height = ${DOOR_HEIGHT_M} m (UK commercial door)`}</dd>
              <dt>Door</dt><dd>{dx1 - dx0} × {dy1 - dy0} px → {(g.door_m as number[])?.join(" × ")} m</dd>
              <dt>Facade scale</dt><dd>{fmt(g.px_per_m_facade, 1)} px/m</dd>
              <dt>Estimated from door size</dt>
              <dd>{g.camera_distance_m ? `${fmt(g.camera_distance_m)} m camera distance` : "unknown (owner photo: no camera data)"}</dd>
              <dt>Planter scale</dt><dd>{fmt(ppmPlanter, 1)} px/m (×{fmt(g.depth_scale, 3)}: it stands 0.35 m in front of the facade)</dd>
              <dt>Planter height</dt><dd>{fmt(g.product_height_m)} m × {fmt(ppmPlanter, 1)} px/m = {Math.round(planterPx)} px</dd>
            </dl>
          </div>
        </Step>

        <Step n={5} title="Composite">
          <div className="pair">
            {[
              { key: "step1", label: "Step 1: cut-out only (deterministic)", file: render.step1_image, sent: s.final_stage === "step1", problem: "" },
              { key: "step2", label: "Step 2: + AI shadows (masked)", file: step2Image, sent: s.final_stage === "step2", problem: problem2 },
            ].map((t) => (
              <figure key={t.key} className={t.sent ? "stage sent" : "stage"}>
                <div className="frame">
                  {t.file ? <img src={base + t.file} alt={t.label} loading="lazy" /> : <div className="noimg">no image</div>}
                  {t.sent && <span className="sent-badge">Sent</span>}
                </div>
                <figcaption>
                  {t.label}
                  {t.problem && <span className="stage-problem">{t.problem}</span>}
                </figcaption>
              </figure>
            ))}
          </div>
          {h && h.outside_mean_abs_diff !== undefined && (
            <div className="meter">
              <span>
                Alignment diff outside the edit zone: <strong>{h.outside_mean_abs_diff}</strong> / limit {h.threshold}{" "}
                <span className="muted">(mean abs. pixel difference, 0-255; above the limit = the AI moved the scene)</span>
              </span>
              <span className="bar">
                <i style={{ width: `${Math.min(100, (h.outside_mean_abs_diff / (h.threshold ?? 14)) * 100)}%` }} className={h.accepted ? "" : "over"} />
              </span>
            </div>
          )}
          <p className="sub">Geometry gates (code)</p>
          <ul className="checks compact">
            {render.checks.map((c) => (
              <li key={c.check} className={c.skipped ? "" : c.pass ? "pass" : "fail"}>
                {c.skipped ? "–" : c.pass ? "✓" : "✗"} {c.check}
                {c.skipped
                  ? ` (skipped${c.reason ? `: ${c.reason}` : ""})`
                  : c.gap_m !== undefined
                    ? ` (gap ${c.gap_m} m${c.slide_m ? `, slid ${c.slide_m} m` : ""})`
                    : typeof c.value === "number" ? ` (${c.value})` : c.value_m !== undefined ? ` (${c.value_m} m)` : ""}
              </li>
            ))}
          </ul>
          {others.length > 0 && (
            <p className="note">
              Products tried before this one:{" "}
              {others
                .map((r) => {
                  if (r.failed_checks?.length) return `${r.product} (failed ${r.failed_checks.join(", ")})`;
                  const q = r.qa?.[0]?.result;
                  return `${r.product} (${q ? `QA realism ${q.realism}/5, ${q.verdict}` : r.outcome ?? "not sent"})`;
                })
                .join("; ")}
              .
            </p>
          )}
        </Step>

        <Step n={6} title="QA judge">
          <div className="qa-list">
            {(render.qa ?? []).map((q) => (
              <div key={q.stage} className={q.send ? "qa sent" : "qa"}>
                <div className="qa-head">
                  <strong>{q.stage === "step2" ? "Step 2 (AI shadows)" : "Step 1 (cut-out)"}</strong>
                  {q.send && <span className="sent-badge inline">Sent</span>}
                </div>
                {q.result ? (
                  <>
                    <ul className="checks compact">
                      {qaChecks(q).map((c) => (
                        <li key={c.label} className={c.info ? "info" : c.ok ? "pass" : "fail"}>{c.ok ? "✓" : "✗"} {c.label}</li>
                      ))}
                    </ul>
                    {q.result.reason && <p className="judge">&ldquo;{q.result.reason}&rdquo;</p>}
                    {q.result.artifacts && <p className="muted small">Artifacts noted: {q.result.artifacts}</p>}
                  </>
                ) : (
                  <p className="bad-text">QA call failed: {q.error ?? "unknown error"}</p>
                )}
              </div>
            ))}
          </div>
        </Step>
      </ol>
    </article>
  );
}
