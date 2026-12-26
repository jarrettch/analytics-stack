import { readFile } from "node:fs/promises";
import path from "node:path";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { ParkChart } from "../../../src/components/ParkChart";
import {
  SwingChart,
  type SwingPeriod,
} from "../../../src/components/SwingChart";
import { parseStory } from "../../../src/lib/story";
import data from "../../../stories/royce-lewis/data.json";
import "./story.css";

export const dynamic = "force-static";

const STEPS: Record<string, number> = { swings: 6, misses: 3, park: 4 };

async function getStory() {
  const file = path.join(process.cwd(), "stories/royce-lewis/draft.md");
  return parseStory(await readFile(file, "utf8"));
}

export async function generateMetadata(): Promise<Metadata> {
  const { title, isDraft } = await getStory();
  const description =
    "He has his 2023 bat speed back. The breaking ball is the problem now.";
  return {
    title,
    description,
    openGraph: { title, description, type: "article" },
    twitter: { card: "summary_large_image" },
    robots: isDraft ? { index: false } : undefined,
  };
}

export default async function RoyceLewisStory() {
  const { title, blocks, isDraft } = await getStory();
  // Previews show the draft. The live site waits until the notes are gone.
  if (isDraft && process.env.VERCEL_ENV === "production") notFound();

  return (
    <article>
      <h1 className="mx-auto max-w-[42rem] font-display text-5xl leading-[1.05] font-bold text-dodger sm:text-6xl">
        {title}
      </h1>
      {blocks.map((block, i) => {
        if (block.type === "html") {
          return (
            <div
              key={i}
              className="story-text"
              dangerouslySetInnerHTML={{ __html: block.html }}
            />
          );
        }
        const { chart, steps } = block;
        if (STEPS[chart] !== steps.length) {
          throw new Error(
            `Chart "${chart}" needs ${STEPS[chart] ?? "a known name and"} captions, but the draft has ${steps.length}`,
          );
        }
        if (chart === "park") {
          return <ParkChart key={i} balls={data.balls} steps={steps} />;
        }
        return (
          <SwingChart
            key={i}
            mode={chart as "swings" | "misses"}
            periods={data.periods as unknown as SwingPeriod[]}
            steps={steps}
          />
        );
      })}
    </article>
  );
}
