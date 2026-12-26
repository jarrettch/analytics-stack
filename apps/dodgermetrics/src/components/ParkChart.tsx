"use client";

import { curveCatmullRom, lineRadial } from "d3-shape";
import { Scrolly } from "./Scrolly";
import { Legend } from "./SwingChart";

export interface BattedBall {
  date: string;
  result: string;
  /** Degrees from dead center. Negative is left field. */
  angle: number;
  /** Feet. */
  distance: number;
  homeRun: boolean;
  targetField: boolean;
  dodgerStadium: boolean;
  parks: number;
}

type Park = "targetField" | "dodgerStadium";

/** MLB's posted distances from left to right, evenly spaced around the arc. */
const WALLS: Record<Park, number[]> = {
  targetField: [339, 377, 404, 367, 328],
  dodgerStadium: [330, 385, 395, 385, 330],
};

const FEET = 0.68;
const HOME = { x: 200, y: 322 };
const radians = (degrees: number) => (degrees * Math.PI) / 180;

const wallPath = lineRadial<number>()
  .angle((_, i) => radians(-45 + i * 22.5))
  .radius((feet) => feet * FEET)
  .curve(curveCatmullRom);

function place(angle: number, feet: number) {
  return {
    cx: Math.sin(radians(angle)) * feet * FEET,
    cy: -Math.cos(radians(angle)) * feet * FEET,
  };
}

const VIEWS: { count: string; label: string; park?: Park }[] = [
  { count: "338", label: "balls in play" },
  { count: "15", label: "home runs, as it happened" },
  { count: "16", label: "home runs at Target Field", park: "targetField" },
  { count: "19", label: "home runs at Dodger Stadium", park: "dodgerStadium" },
];

export function ParkChart({
  balls,
  steps,
}: {
  balls: BattedBall[];
  steps: string[];
}) {
  return (
    <Scrolly steps={steps}>
      {(step) => <Field balls={balls} step={step} />}
    </Scrolly>
  );
}

/** Home runs last, then the balls a park adds, so nothing covers them. */
const layer = (ball: BattedBall) =>
  ball.homeRun ? 1 : ball.targetField || ball.dodgerStadium ? 2 : 0;

function Field({ balls, step }: { balls: BattedBall[]; step: number }) {
  const view = VIEWS[step] ?? VIEWS[0]!;

  const drawOrder = [...balls].sort((a, b) => layer(a) - layer(b));

  const look = (ball: BattedBall) => {
    const quiet = { r: 2.4, className: "fill-muted opacity-25" };
    if (step === 0) return { r: 2.6, className: "fill-dodger opacity-60" };
    const leaves = view.park ? ball[view.park] : ball.homeRun;
    if (ball.homeRun && leaves) {
      return { r: 4.5, className: "fill-number stroke-white" };
    }
    if (ball.homeRun) return { r: 4, className: "fill-white stroke-number" };
    if (leaves) return { r: 4.5, className: "fill-dodger stroke-white" };
    return quiet;
  };

  return (
    <figure>
      <p className="flex items-baseline gap-3">
        <span className="font-display text-4xl lg:text-6xl leading-none font-bold text-dodger">
          {view.count}
        </span>
        <span className="text-ink lg:text-lg">{view.label}</span>
      </p>
      <svg
        viewBox="0 0 400 350"
        className="mt-2 max-h-[36svh] w-full lg:max-h-[65vh]"
        role="img"
        aria-label={`Lewis's 2026 batted balls on a field: ${view.count} ${view.label}`}
      >
        <g transform={`translate(${HOME.x} ${HOME.y})`}>
          {[-45, 45].map((angle) => {
            const end = place(angle, 332);
            return (
              <line
                key={angle}
                x2={end.cx}
                y2={end.cy}
                className="stroke-line"
                strokeWidth={1.5}
              />
            );
          })}
          <path
            d={`M0 0L${[
              [-45, 90],
              [0, 127.3],
              [45, 90],
            ]
              .map(([angle, feet]) => place(angle!, feet!))
              .map(({ cx, cy }) => `${cx} ${cy}`)
              .join("L")}Z`}
            className="fill-none stroke-line"
            strokeWidth={1.5}
          />
          {(["targetField", "dodgerStadium"] as const).map((park) => (
            <path
              key={park}
              d={wallPath(WALLS[park]) ?? ""}
              className={`fill-none transition-opacity duration-500 motion-reduce:transition-none ${
                park === "dodgerStadium" ? "stroke-dodger" : "stroke-ink"
              } ${view.park === park ? "opacity-100" : "opacity-0"}`}
              strokeWidth={2.5}
            />
          ))}
          {drawOrder.map((ball, i) => {
            const { r, className } = look(ball);
            return (
              <circle
                key={i}
                {...place(ball.angle, ball.distance)}
                r={r}
                strokeWidth={1.5}
                className={`transition-all duration-500 motion-reduce:transition-none ${className}`}
              >
                <title>
                  {`${ball.date}: ${ball.result.replaceAll("_", " ")}, ${ball.distance} ft, out in ${ball.parks} of 30 parks`}
                </title>
              </circle>
            );
          })}
        </g>
      </svg>
      <Legend
        items={
          step === 0
            ? [["bg-dodger/60", "Ball in play"]]
            : [
                ["bg-number", "Home run"],
                ...(view.park
                  ? ([["bg-dodger", "Added by this park"]] as [
                      string,
                      string,
                    ][])
                  : []),
                ...(view.park === "targetField"
                  ? ([
                      ["border-2 border-number bg-white", "Lost in this park"],
                    ] as [string, string][])
                  : []),
              ]
        }
      />
      {view.park && (
        <p className="mt-2 text-xs text-muted">
          Walls are drawn from posted distances. Statcast makes the home run
          calls, and it counts wall height too.
        </p>
      )}
    </figure>
  );
}
