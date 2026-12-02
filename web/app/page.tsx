import fs from "node:fs";
import path from "node:path";
import VenueCard from "@/components/VenueCard";
import type { Manifest } from "@/lib/types";

const REPO = "https://github.com/nvs998/storefront-planter-visualiser";

function loadManifest(): Manifest | null {
  const p = path.join(process.cwd(), "public", "data", "manifest.json");
  return fs.existsSync(p) ? (JSON.parse(fs.readFileSync(p, "utf8")) as Manifest) : null;
}

const STAGE: Record<string, string> = {
  discovery: "Filters",
  capture: "Capture",
  ranking: "Ranking",
  render: "Render / QA",
};

export default function Page() {
  const m = loadManifest();
  return (
    <main>
      <header className="hero">
        <p className="eyebrow">Prototype · storefront capture &amp; visualisation</p>
        <h1>What these London entrances could look like</h1>
        <p className="lede">
          The pipeline found independent venues with bare frontages, captured each one&apos;s real entrance from
          Street View (or the venue&apos;s Google photos when Street View failed), and placed the client&apos;s actual
          planters at measured scale. Every choice below was made by code and the vision model, not by hand.
        </p>
        <p className="links">
          <a href={REPO}>Code on GitHub</a> · <a href={`${REPO}/blob/main/design.md`}>design.md</a>
        </p>
      </header>

      {!m ? (
        <p className="empty">No run yet. Run <code>python -m planters run</code> in <code>pipeline/</code>.</p>
      ) : (
        <>
          <section className="funnel" aria-label="Pipeline funnel">
            {[
              ["Found on Google Places", m.funnel.found],
              ["Passed filters", m.funnel.after_filters],
              ["Usable frontage captured", m.funnel.captured],
              ["Rendered and passed QA", m.funnel.rendered],
            ].map(([label, n]) => (
              <div key={label as string}>
                <span className="n">{n}</span>
                <span className="l">{label}</span>
              </div>
            ))}
          </section>

          {m.selected.map((s, i) => (
            <VenueCard key={s.venue.place_id} s={s} index={i} />
          ))}

          <section className="rejects">
            <h2>What it rejected, and why</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Stage</th><th>Venue</th><th>Reason</th></tr>
                </thead>
                <tbody>
                  {m.rejected.map((r, i) => (
                    <tr key={i}>
                      <td>{STAGE[r.stage] ?? r.stage}</td>
                      <td>{r.name}<br /><span className="muted">{r.address}</span></td>
                      <td>{r.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <footer className="foot">
            Run {new Date(m.generated_at).toLocaleString("en-GB", { timeZone: "Europe/London" })} · {m.runtime_s}s ·
            vision model {m.models.vision}
            {m.models.image ? ` · image model ${m.models.image}` : ""}. Areas searched: {m.search.areas.join("; ")}.
            Internal prototype: imagery remains the property of its owners and is not for outreach use (see
            design.md, imagery rights).
          </footer>
        </>
      )}
    </main>
  );
}
