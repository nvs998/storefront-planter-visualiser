"use client";

import { useState } from "react";

// Before/after slider. A range input drives a clip on the "after" image, so it
// works with mouse, touch and keyboard without any library.
export default function Compare({ before, after, alt }: { before: string; after: string; alt: string }) {
  const [pos, setPos] = useState(50);
  return (
    <div className="compare">
      <img src={before} alt={`${alt}: today`} className="compare-img" />
      <img
        src={after}
        alt={`${alt}: with planters`}
        className="compare-img compare-after"
        style={{ clipPath: `inset(0 0 0 ${pos}%)` }}
      />
      <div className="compare-line" style={{ left: `${pos}%` }} aria-hidden />
      {/* Labels ride either side of the line, so each always sits on its own image. Near an edge a
          label slides out of view with its side (the frame clips it). */}
      <span className="compare-tag left" style={{ left: `${pos}%` }}>Today</span>
      <span className="compare-tag right" style={{ left: `${pos}%` }}>With planters</span>
      <input
        type="range"
        min={0}
        max={100}
        value={pos}
        onChange={(e) => setPos(Number(e.target.value))}
        aria-label="Drag to compare before and after"
        className="compare-range"
      />
    </div>
  );
}
