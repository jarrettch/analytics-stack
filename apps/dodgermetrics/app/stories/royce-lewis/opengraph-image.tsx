import { ImageResponse } from "next/og";
import data from "../../../stories/royce-lewis/data.json";

export const alt =
  "Royce Lewis in 2023 and after his 2026 recall: same bat speed, more misses on breaking balls";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function Image() {
  const before = data.periods[0]!;
  const after = data.periods.at(-1)!;
  const percent = (rate: number) => `${Math.round(rate * 100)}%`;
  const rows = [
    ["Bat speed, mph", `${before.batSpeed}`, `${after.batSpeed}`],
    [
      "Breaking balls missed",
      percent(before.breakingMissRate),
      percent(after.breakingMissRate),
    ],
  ] as const;

  return new ImageResponse(
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        padding: 64,
        background: "#ffffff",
        color: "#14263a",
        borderTop: "28px solid #005a9c",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between" }}>
        <div style={{ display: "flex", fontSize: 76, color: "#005a9c" }}>
          Royce Lewis
        </div>
        <div style={{ display: "flex", fontSize: 32, color: "#55677a" }}>
          Dodgermetrics
        </div>
      </div>
      <div style={{ display: "flex", flexDirection: "column" }}>
        <div style={{ display: "flex", fontSize: 30, color: "#55677a" }}>
          <div style={{ display: "flex", width: 520 }} />
          <div style={{ display: "flex", width: 260 }}>2023</div>
          <div style={{ display: "flex" }}>2026, after recall</div>
        </div>
        {rows.map(([label, then, now], i) => (
          <div
            key={label}
            style={{ display: "flex", alignItems: "center", marginTop: 20 }}
          >
            <div style={{ display: "flex", width: 520, fontSize: 42 }}>
              {label}
            </div>
            <div style={{ display: "flex", width: 260, fontSize: 104 }}>
              {then}
            </div>
            <div
              style={{
                display: "flex",
                fontSize: 104,
                color: i === 1 ? "#c8102e" : "#14263a",
              }}
            >
              {now}
            </div>
          </div>
        ))}
      </div>
    </div>,
    size,
  );
}
