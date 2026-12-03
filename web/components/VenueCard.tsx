"use client";

import { useState } from "react";
import Compare from "./Compare";
import type { Selected } from "@/lib/types";

const TYPE: Record<string, string> = {
  cafe: "Cafe", coffee_shop: "Coffee shop", restaurant: "Restaurant", hair_salon: "Hair salon",
  beauty_salon: "Beauty salon", barber_shop: "Barber", bakery: "Bakery",
};

function fmt(v: unknown) {
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2);
  if (Array.isArray(v)) return v.join(", ");
  return v == null ? "n/a" : String(v);
}

export default function VenueCard({ s, index }: { s: Selected; index: number }) {
  const base = `data/${s.dir}/`;
  const render = s.renders.find((r) => r.outcome?.startsWith("accepted")) ?? s.renders[s.renders.length - 1];
  const step2 = render.qa?.find((q) => q.stage === "step2");
  const [stage, setStage] = useState<"final" | "step1" | "step2">("final");
  const after =
    stage === "final" ? s.final_image : stage === "step1" ? render.step1_image ?? s.final_image : step2?.image ?? s.final_image;
  const a = s.capture.assessment;
  const g = render.geometry as Record<string, unknown>;

  return (
    <article className="card" id={s.venue.place_id}>
      <header className="card-head">
        <span className="num">{index + 1}</span>
        <div>
          <h2>{s.venue.name}</h2>
          <p className="muted">
            {TYPE[s.venue.primary_type] ?? s.venue.primary_type.replace(/_/g, " ")} · {s.venue.address}
          </p>
        </div>
      </header>

      <Compare before={base + "frontage.jpg"} after={base + after} alt={s.venue.name} />

      <div className="stage-switch" role="group" aria-label="Which render to show">
        <button className={stage === "final" ? "on" : ""} onClick={() => setStage("final")}>
          Sent version ({s.final_stage === "step2" ? "AI-harmonised" : "deterministic"})
        </button>
        {render.step1_image && (
          <button className={stage === "step1" ? "on" : ""} onClick={() => setStage("step1")}>
            Step 1: cut-out only
          </button>
        )}
        {step2 && (
          <button className={stage === "step2" ? "on" : ""} onClick={() => setStage("step2")}>
            Step 2: + AI shadows
          </button>
        )}
      </div>
      <p className="caption">{s.capture.attribution}. Product: {s.product_name}.</p>

      <div className="facts">
        <section>
          <h3>Why it was picked</h3>
          <dl>
            <dt>Bareness</dt><dd>{a.bareness}/10</dd>
            <dt>Existing greenery</dt><dd>{a.existing_greenery}</dd>
            <dt>Facade tone</dt><dd>{a.facade_tone} → {s.product}</dd>
            <dt>Model said</dt><dd>{a.reason}</dd>
          </dl>
        </section>
        <section>
          <h3>Capture</h3>
          <dl>
            <dt>Source</dt><dd>{s.capture.source === "street_view" ? "Street View" : "Google Business photo (fallback)"}</dd>
            {s.capture.view && (
              <>
                <dt>Camera</dt>
                <dd>heading {s.capture.view.heading}°, FOV {s.capture.view.fov}°, {s.capture.view.distance_m} m away</dd>
                <dt>Imagery date</dt><dd>{s.capture.view.date}</dd>
              </>
            )}
            <dt>Signage read</dt><dd>{a.signage_text || "none"}</dd>
          </dl>
        </section>
        <section>
          <h3>Scale</h3>
          <dl>
            <dt>Door (reference)</dt><dd>{fmt(g.px_per_m_facade)} px/m at the facade</dd>
            <dt>Camera distance</dt><dd>{g.camera_distance_m ? `${fmt(g.camera_distance_m)} m` : "unknown (owner photo)"}</dd>
            <dt>Planter scale</dt><dd>{fmt(g.px_per_m_planter)} px/m (×{fmt(g.depth_scale)} for 0.35 m setback)</dd>
            <dt>Product height</dt><dd>{fmt(g.product_height_m)} m</dd>
          </dl>
        </section>
        <section>
          <h3>Gates</h3>
          <ul className="checks">
            {render.checks.map((c) => (
              <li key={c.check} className={c.skipped ? "" : c.pass ? "pass" : "fail"}>
                {c.skipped ? "–" : c.pass ? "✓" : "✗"} {c.check}
                {c.skipped
                  ? ` (skipped: side dropped${c.reason ? `, ${c.reason}` : ""})`
                  : c.gap_m !== undefined
                    ? ` (gap ${c.gap_m} m${c.slide_m ? `, slid ${c.slide_m} m for ${(c.slid_for ?? []).join(", ")}` : ""})`
                  : Array.isArray(c.value)
                    ? c.value.length ? ` (blocked: ${c.value.map((h) => h.side).join(", ")})` : ""
                    : c.value !== undefined ? ` (${c.value})` : c.value_m !== undefined ? ` (${c.value_m} m)` : ""}
              </li>
            ))}
            {render.harmonise && (
              <li className={render.harmonise.accepted ? "pass" : "fail"}>
                {render.harmonise.accepted ? "✓" : "✗"} AI pass kept scene aligned
                {render.harmonise.outside_mean_abs_diff !== undefined
                  ? ` (diff ${render.harmonise.outside_mean_abs_diff} / max ${render.harmonise.threshold})`
                  : render.harmonise.reason ? ` (${render.harmonise.reason})` : ""}
              </li>
            )}
            {render.qa?.map((q) => (
              <li key={q.stage} className={q.send ? "pass" : "fail"}>
                {q.send ? "✓" : "✗"} QA judge on {q.stage}:{" "}
                {q.result
                  ? `realism ${q.result.realism}/5, ${q.result.verdict}${q.result.reason ? `: ${q.result.reason}` : ""}`
                  : `failed (${q.error ?? "unknown error"})`}
              </li>
            ))}
          </ul>
        </section>
      </div>

      <details className="attempts">
        <summary>Capture attempts ({s.capture.attempts.length})</summary>
        <div className="attempt-grid">
          {s.capture.attempts.map((t, i) => (
            <figure key={i} className={t.accepted ? "ok" : "no"}>
              {t.image ? <img src={base + t.image} alt={`attempt ${i + 1}`} loading="lazy" /> : <div className="noimg">no image fetched</div>}
              <figcaption>
                <strong>{t.accepted ? "Accepted" : "Rejected"}</strong> · {t.source === "street_view" ? "Street View" : "Business photo"}
                {t.view ? ` · ${t.view.heading}° / ${t.view.distance_m} m` : ""}
                <br />
                {t.reason}
              </figcaption>
            </figure>
          ))}
        </div>
      </details>
    </article>
  );
}
