import fs from "node:fs";
import path from "node:path";
import type { Attempt, Manifest, QA, Rejected, Render } from "@/lib/types";

// "Why some venues didn't make it": rejections grouped by pipeline stage, reasons normalised into
// categories with counts. Built from manifest.json only (no pipeline re-run).

type Rule = [RegExp, string];

// Discovery filter reasons (pipeline/planters/places.py discover()).
const FILTER_RULES: Rule[] = [
  [/^status unknown/i, "Business status unknown"],
  [/^business status/i, "Not operating (closed)"],
  [/known chain|same name at several addresses/i, "Chain or likely chain"],
  [/not street-facing hospitality\/beauty/i, "Wrong business type"],
  [/reviews: destination/i, "Too many reviews (destination/chain-scale)"],
  [/no street number/i, "No street number (inside a market, station or mall)"],
];

// Per-frame capture reasons (streetview.candidate_views() and judge.framing_verdict()).
const CAPTURE_RULES: Rule[] = [
  [/^third-party panorama/i, "Third-party panorama (often an interior)"],
  [/^pano \d+ m from venue/i, "Panorama too close to / far from the venue"],
  [/^imagery from .* older than/i, "Street View imagery too old"],
  [/^no outdoor street view panorama/i, "No Street View panorama nearby"],
  [/^not an exterior view/i, "Not an exterior view of a shopfront"],
  [/^probably not the target business/i, "A different business in frame"],
  [/^entrance not visible/i, "Entrance not visible"],
  [/^door top or threshold cut off/i, "Door cut off (scale can't be measured)"],
  [/^entrance obstructed/i, "Entrance obstructed"],
  [/^door only \d+% of image height/i, "Door too small / too far away"],
  [/^image quality/i, "Image quality too low"],
  [/already dressed with greenery/i, "Already has greenery"],
  [/^pavement already in use/i, "Pavement already used (seating/furniture)"],
  [/^no clear pavement/i, "No clear pavement beside the door"],
  [/occupied by people, objects or vehicles/i, "People, objects or vehicles beside the door"],
  [/^error:|could not decode/i, "Download or API error"],
];

const RANKING_RULES: Rule[] = [[/ranked lower/i, "Captured fine, but the target was already met"]];

const categorise = (reason: string, rules: Rule[]) => rules.find(([re]) => re.test(reason))?.[1] ?? reason;

function tally(reasons: string[], rules: Rule[]): [string, number][] {
  const c = new Map<string, number>();
  for (const r of reasons) {
    const k = categorise(r, rules);
    c.set(k, (c.get(k) ?? 0) + 1);
  }
  return [...c.entries()].sort((a, b) => b[1] - a[1]);
}

function Bars({ rows, unit }: { rows: [string, number][]; unit: string }) {
  const max = Math.max(1, ...rows.map(([, n]) => n));
  return (
    <ul className="bars" aria-label={`reasons, counted per ${unit}`}>
      {rows.map(([label, n]) => (
        <li key={label}>
          <span className="bar-label">{label}</span>
          <span className="bar-track"><i style={{ width: `${(n / max) * 100}%` }} /></span>
          <span className="bar-n">{n}</span>
        </li>
      ))}
    </ul>
  );
}

// The QA gates a rejected render failed (same rule as pipeline.render()).
function qaFails(q: QA): string[] {
  const r = q.result;
  if (!r) return [`QA call failed${q.error ? ` (${q.error})` : ""}`];
  const out: string[] = [];
  if ((r.realism ?? 0) < 3) out.push(`realism ${r.realism}/5 (needs ≥ 3)`);
  if (r.verdict !== "send") out.push(`verdict: ${r.verdict ?? "none"}`);
  if (!r.planters_grounded) out.push("not grounded");
  if (!r.scale_plausible) out.push("scale implausible");
  if (r.blocks_entrance) out.push("blocks the entrance");
  if (r.product_matches_reference === false) out.push("product doesn't match the reference");
  if (r.building_altered) out.push("building altered");
  return out;
}

// One line per product tried: failed geometry gates, or the QA result.
function productLine(x: Render): string {
  const failed = x.failed_checks?.length ? x.failed_checks : x.checks.filter((c) => !c.pass).map((c) => c.check);
  if (failed.length) return `${x.product}: failed ${failed.join(", ")}`;
  const q = x.qa?.find((y) => y.result) ?? x.qa?.[0];
  if (q?.result) return `${x.product}: QA realism ${q.result.realism}/5, ${q.result.verdict}`;
  if (q?.error) return `${x.product}: QA failed (${q.error})`;
  return `${x.product}: ${x.outcome ?? "not sent"}`;
}

function StageTable({ rows, detail }: { rows: Rejected[]; detail?: (r: Rejected) => React.ReactNode }) {
  return (
    <details className="all-rows">
      <summary>Show all {rows.length}</summary>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Venue</th><th>Reason</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td>{r.name}<br /><span className="muted">{r.address}</span></td>
                <td>{r.reason}{detail?.(r)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export default function Rejections({ m }: { m: Manifest }) {
  const dataDir = path.join(process.cwd(), "public", "data");
  const exists = (dir: string | undefined, file: string | null | undefined) =>
    !!dir && !!file && fs.existsSync(path.join(dataDir, dir, file));

  const by = (stage: string) => m.rejected.filter((r) => r.stage === stage);
  const filters = by("discovery"), capture = by("capture"), render = by("render"), ranking = by("ranking");

  // capture: every rejected frame of the venues rejected at capture
  const frames = capture.flatMap((r) => (r.attempts ?? []).filter((t) => !t.accepted).map((t) => ({ r, t })));
  const captureRows = tally(frames.map(({ t }) => t.reason), CAPTURE_RULES);
  // 3 example frames with an image, from the most common categories first
  const examples: { r: Rejected; t: Attempt; cat: string }[] = [];
  for (const [cat] of captureRows) {
    const hit = frames.find(({ r, t }) => categorise(t.reason, CAPTURE_RULES) === cat && exists(r.dir, t.image));
    if (hit) examples.push({ ...hit, cat });
    if (examples.length === 3) break;
  }

  // render/QA: best rejected image per venue = highest QA realism among saved images
  const renderCards = render.map((r) => {
    const tried = r.renders ?? [];
    let best: { x: Render; q: QA } | undefined;
    for (const x of tried)
      for (const q of x.qa ?? [])
        if (exists(r.dir, q.image) && (!best || (q.result?.realism ?? 0) > (best.q.result?.realism ?? 0))) best = { x, q };
    return { r, tried, best };
  });

  const stages = [
    {
      key: "filters", n: 1, title: "Filters", rows: filters,
      what: "Each Places result must be operating, independent (not a chain), a street-facing hospitality or beauty business, under 2,500 reviews, and at an address with a street number.",
      body: <Bars rows={tally(filters.map((r) => r.reason), FILTER_RULES)} unit="venue" />,
    },
    {
      key: "capture", n: 2, title: "Capture", rows: capture,
      what: "Street View frames aimed at the venue (then the venue's Google Business photos) must show this business's own exterior, with the whole door in frame, a clear pavement beside it and no existing greenery or seating.",
      body: (
        <>
          <p className="note">
            Counted per rejected frame: {frames.length} frames across {capture.length} venues that ended with no usable photo.
          </p>
          <Bars rows={captureRows} unit="frame" />
          {examples.length > 0 && (
            <div className="examples">
              {examples.map(({ r, t, cat }, i) => (
                <figure key={i}>
                  <a href={`data/${r.dir}/${t.image}`} target="_blank" rel="noopener" title="Open full image">
                    <img src={`data/${r.dir}/${t.image}`} alt={`${r.name}: rejected frame`} loading="lazy" />
                  </a>
                  <figcaption>
                    <strong>{cat}</strong>
                    <span className="muted">{r.name} · {t.source === "street_view" ? "Street View" : "Business photo"}</span>
                    <span className="bad-text">{t.reason}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
          )}
        </>
      ),
      detail: (r: Rejected) => (
        <ul className="reason-detail">
          {(r.attempts ?? []).filter((t) => !t.accepted).map((t, j) => <li key={j}>{t.reason}</li>)}
        </ul>
      ),
    },
    {
      key: "render", n: 3, title: "Render / QA", rows: render,
      what: "Each product is composited at door-measured scale and must pass the geometry gates; the image (AI-shadowed, then cut-out only) must then pass the QA judge. Both its verdict (\"send\") and its realism score (at least 3/5) must pass, and the planters must be grounded, plausibly scaled, clear of the entrance, true to the product, with the building unaltered.",
      body: (
        <div className="reject-cards">
          {renderCards.map(({ r, tried, best }) => (
            <article key={r.name} className="reject-card">
              {best ? (
                <a href={`data/${r.dir}/${best.q.image}`} target="_blank" rel="noopener" title="Open full image">
                  <img src={`data/${r.dir}/${best.q.image}`} alt={`${r.name}: best rejected render`} loading="lazy" />
                </a>
              ) : (
                <div className="noimg">no render saved (failed geometry gates)</div>
              )}
              <div>
                <h4>{r.name}</h4>
                {best && (
                  <p className="small">
                    Best try: {best.x.product}, {best.q.stage === "step2" ? "AI-shadowed" : "cut-out"}
                    {best.q.result?.realism !== undefined ? `, realism ${best.q.result.realism}/5` : ""}
                  </p>
                )}
                {best && <p className="bad-text small">Failed: {qaFails(best.q).join(", ")}</p>}
                {best?.q.result?.reason && <p className="judge small">&ldquo;{best.q.result.reason}&rdquo;</p>}
                <ul className="reason-detail">
                  {tried.map((x) => <li key={x.product}>{productLine(x)}</li>)}
                </ul>
              </div>
            </article>
          ))}
        </div>
      ),
      detail: (r: Rejected) => (
        <ul className="reason-detail">{(r.renders ?? []).map((x) => <li key={x.product}>{productLine(x)}</li>)}</ul>
      ),
    },
    {
      key: "ranking", n: 4, title: "Ranking", rows: ranking,
      what: "Captured venues are rendered in order of bareness; once the target number had passed QA, the rest were not rendered.",
      body: <Bars rows={tally(ranking.map((r) => r.reason), RANKING_RULES)} unit="venue" />,
    },
  ].filter((st) => st.rows.length > 0);

  return (
    <section className="why" aria-labelledby="why-h">
      <h2 id="why-h">Why some venues didn&apos;t make it</h2>
      {stages.map((st) => (
        <div key={st.key} className="why-stage">
          <h3>
            <span className="why-n">{st.n}</span> {st.title} <span className="muted">· {st.rows.length} venue{st.rows.length === 1 ? "" : "s"} rejected</span>
          </h3>
          <p className="what">{st.what}</p>
          {st.body}
          <StageTable rows={st.rows} detail={"detail" in st ? st.detail : undefined} />
        </div>
      ))}
    </section>
  );
}
