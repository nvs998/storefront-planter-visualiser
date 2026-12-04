import fs from "node:fs";
import path from "node:path";
import Rejections from "@/components/Rejections";
import VenueCard from "@/components/VenueCard";
import type { CatalogProduct, CutoutMeta, Manifest } from "@/lib/types";

const REPO = "https://github.com/nvs998/storefront-planter-visualiser";
const COST_CAP = 25; // MAX_CANDIDATES_TO_CAPTURE in pipeline/planters/config.py

// Display order of the venue cards. Venues not listed keep the manifest's order, after these.
const CARD_ORDER = [
  "ChIJAWCLRYocdkgRst-9Wy5l7pw", // Fantasy Hair Salon
  "ChIJMRdyjXsddkgRitNqcPSKV3o", // Wellness Beauty Clinic
  "ChIJnTXN9vAcdkgRPzjz-8Ezlx8", // Liz Hair and Beauty Salon
];

// Pixel size of a JPEG from its SOF marker (build time), so the scale overlay can use image pixels.
function jpegSize(file: string): { w: number; h: number } | undefined {
  if (!fs.existsSync(file)) return undefined;
  const b = fs.readFileSync(file);
  let i = 2;
  while (i + 9 < b.length) {
    if (b[i] !== 0xff) { i++; continue; }
    const marker = b[i + 1];
    const len = b.readUInt16BE(i + 2);
    if (marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc) {
      return { h: b.readUInt16BE(i + 5), w: b.readUInt16BE(i + 7) };
    }
    i += 2 + len;
  }
  return undefined;
}

// "Stoke Newington, London", "Hackney, London" -> "Stoke Newington, Hackney and Islington (London)"
function areaList(areas: string[]): string {
  const city = areas.length && areas.every((x) => x.endsWith(", London")) ? "London" : "";
  const names = city ? areas.map((x) => x.slice(0, -", London".length)) : areas;
  const joined = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names.join("");
  return city ? `${joined} (${city})` : joined;
}

function readJson<T>(...parts: string[]): T | null {
  const p = path.join(process.cwd(), "public", ...parts);
  return fs.existsSync(p) ? (JSON.parse(fs.readFileSync(p, "utf8")) as T) : null;
}

export default function Page() {
  const m = readJson<Manifest>("data", "manifest.json");
  const spec = readJson<{ products: CatalogProduct[] }>("catalog", "products.json");
  const meta = readJson<Record<string, CutoutMeta>>("catalog", "meta.json") ?? {};
  const products = spec?.products ?? [];
  const productById = Object.fromEntries(products.map((p) => [p.id, p]));

  const selected = m
    ? [...m.selected].sort((a, b) => {
        const ia = CARD_ORDER.indexOf(a.venue.place_id), ib = CARD_ORDER.indexOf(b.venue.place_id);
        return (ia < 0 ? CARD_ORDER.length : ia) - (ib < 0 ? CARD_ORDER.length : ib);
      })
    : [];
  // Candidates the run spent capture calls on. Older manifests lack candidates_tried: count every
  // venue that reached capture (selected + rejected at capture, ranking or render).
  const tried = m
    ? m.funnel.candidates_tried ?? m.selected.length + m.rejected.filter((r) => r.stage !== "discovery").length
    : 0;

  return (
    <main>
      <header className="hero">
        <p className="eyebrow">Prototype · storefront capture &amp; visualisation</p>
        <h1>What these London entrances could look like</h1>
        <p className="context">
          A planter company wants to show London shop owners what their own entrance would look like with its
          planters outside. This prototype does that automatically, from finding the venues to producing the image.
        </p>
        <p className="lede">
          The pipeline found independent venues with bare frontages, captured each one&apos;s real entrance from
          Street View (or the venue&apos;s Google photos when Street View failed), and placed the client&apos;s actual
          planters at measured scale. Every choice below was made by code and the vision model, not by hand.
        </p>
        <p className="summary">
          Google Places search → filters → Street View / Google Business photo capture checked by a vision model →
          client&apos;s planters placed at door-measured scale → masked AI shadow pass → QA judge.
        </p>
        {m && (
          <p className="recorded">
            This is a recorded run from{" "}
            {new Date(m.generated_at).toLocaleString("en-GB", { timeZone: "Europe/London", dateStyle: "long", timeStyle: "short" })}{" "}
            (London time), not a live search. The <a href={`${REPO}/blob/main/README.md`}>README</a> explains how to run it.
          </p>
        )}
      </header>

      {!m ? (
        <p className="empty">No run yet. Run <code>python -m planters run</code> in <code>pipeline/</code>.</p>
      ) : (
        <>
          <section className="funnel" aria-label="Pipeline funnel">
            {[
              ["venues found on Google Places", m.funnel.found],
              ["passed the business filters (open, independent, street-facing, right type)", m.funnel.after_filters],
              [`venues tried for a frontage photo (cost cap ${COST_CAP})`, tried],
              ["had a usable frontage photo", m.funnel.captured],
              ["rendered with planters and passed QA", m.funnel.rendered],
            ].map(([label, n]) => (
              <div key={label as string}>
                <span className="n">{n}</span>
                <span className="l">{label}</span>
              </div>
            ))}
          </section>

          {products.length > 0 && (
            <section className="catalog" aria-label="Client's products">
              <h2>Client&apos;s products</h2>
              <div className="catalog-grid">
                {products.map((p) => {
                  const c = meta[p.id];
                  const h = c ? c.base_y / c.px_per_m : null;
                  const w = c ? (c.footprint_x[1] - c.footprint_x[0]) / c.px_per_m : null;
                  return (
                    <figure key={p.id}>
                      <img src={`catalog/${path.basename(p.source)}`} alt={p.name} loading="lazy" />
                      <figcaption>
                        <strong>{p.name}</strong>
                        <span>
                          Assumed: {p.anchor.what} {p.anchor.m} m
                          {h && w ? `, so ≈${h.toFixed(2)} m tall incl. planting, ${w.toFixed(2)} m footprint` : ""}
                        </span>
                        <span className="muted">client reference photo, dimensions assumed</span>
                      </figcaption>
                    </figure>
                  );
                })}
              </div>
            </section>
          )}

          {selected.map((s, i) => (
            <VenueCard
              key={s.venue.place_id}
              s={s}
              index={i}
              total={selected.length}
              thumb={productById[s.product] ? `catalog/thumb_${s.product}.png` : undefined}
              frontageSize={jpegSize(path.join(process.cwd(), "public", "data", s.dir, "frontage.jpg"))}
            />
          ))}

          <Rejections m={m} />

          <footer className="foot">
            <p>
              Run on{" "}
              {new Date(m.generated_at).toLocaleString("en-GB", { timeZone: "Europe/London", dateStyle: "long", timeStyle: "short" })}{" "}
              (London time) · took {Math.round(m.runtime_s / 60)} minutes
            </p>
            <p>
              Vision model: <code>{m.models.vision}</code>
              {m.models.image && <> · Image model: <code>{m.models.image}</code></>}
            </p>
            <p>Areas searched: {areaList(m.search.areas)}</p>
            <p>
              This is an internal prototype. The imagery belongs to its owners and must not be used for outreach. See
              the imagery rights section of design.md.
            </p>
          </footer>
        </>
      )}
    </main>
  );
}
