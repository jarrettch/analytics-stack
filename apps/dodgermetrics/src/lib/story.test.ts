import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import data from "../../stories/royce-lewis/data.json";
import { parseStory } from "./story";

describe("parseStory", () => {
  it("splits text from charts, one step per paragraph", () => {
    const story = parseStory(
      "# Title\n\nIntro.\n\n```scroll park\nOne.\n\nTwo\nlines.\n```\n\nEnd.",
    );
    expect(story.title).toBe("Title");
    expect(story.isDraft).toBe(false);
    expect(story.blocks).toEqual([
      { type: "html", html: expect.stringContaining("Intro.") },
      { type: "scroll", chart: "park", steps: ["One.", "Two\nlines."] },
      { type: "html", html: expect.stringContaining("End.") },
    ]);
  });

  it("flags unfinished notes", () => {
    expect(parseStory("# T\n\n[YOU: opinion]").isDraft).toBe(true);
  });
});

describe("the Royce Lewis story", () => {
  const text = readFileSync(
    new URL("../../stories/royce-lewis/draft.md", import.meta.url),
    "utf8",
  );

  it("quotes the same numbers the charts draw", () => {
    const table = text.split("\n").filter((line) => /^\| 20/.test(line));
    expect(table).toHaveLength(data.periods.length);
    data.periods.forEach((period, i) => {
      const cells = (table[i] ?? "").split("|").map((c) => c.trim());
      expect(cells[1]).toBe(period.label);
      expect(cells.slice(2, 5).map((c) => parseFloat(c))).toEqual([
        period.batSpeed,
        period.contactPoint,
        Math.round(period.breakingMissRate * 100),
      ]);
    });
  });

  it("counts home runs the way the text does", () => {
    const count = (key: "homeRun" | "targetField" | "dodgerStadium") =>
      data.balls.filter((ball) => ball[key]).length;
    expect(data.balls).toHaveLength(338);
    // The text says he keeps all 15 at Dodger Stadium.
    expect(data.balls.filter((b) => b.homeRun && !b.dodgerStadium)).toEqual([]);
    expect([
      count("homeRun"),
      count("targetField"),
      count("dodgerStadium"),
    ]).toEqual([15, 16, 19]);
  });
});
