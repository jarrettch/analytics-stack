import { describe, expect, it } from "vitest";
import {
  combineSplits,
  groupPlayers,
  percentileSeason,
  realHeadshots,
  statsSeason,
  toPlayer,
} from "./mlb";
import { parseCsv, parseXwobaPercentiles } from "./savant";

const entry = (id: number, abbreviation: string, type: string) => ({
  position: { abbreviation, type },
  person: { id, fullName: `Player ${id}` },
});

describe("statsSeason", () => {
  it("uses last season until the regular season starts", () => {
    expect(statsSeason("2027-03-23", "2027-03-24")).toBe(2026);
    expect(statsSeason("2027-03-24", "2027-03-24")).toBe(2027);
    expect(statsSeason("2026-12-24", "2026-03-25")).toBe(2026);
  });
});

describe("percentileSeason", () => {
  it("keeps last year's percentiles for the first 30 days", () => {
    expect(percentileSeason("2027-03-24", "2027-03-24")).toBe(2026);
    expect(percentileSeason("2027-04-22", "2027-03-24")).toBe(2026);
    expect(percentileSeason("2027-04-23", "2027-03-24")).toBe(2027);
  });
});

describe("combineSplits", () => {
  it("uses the combined line for a traded player, wherever it is listed", () => {
    const cubs = { stat: { era: "4.25" }, team: { name: "Chicago Cubs" } };
    const mets = { stat: { era: "2.39" }, team: { name: "New York Mets" } };
    const total = { stat: { era: "3.29" } };
    expect(combineSplits([cubs, total, mets])).toEqual({
      line: { era: "3.29" },
      teams: ["Chicago Cubs", "New York Mets"],
    });
  });

  it("returns null without stats", () => {
    expect(combineSplits([])).toBeNull();
  });
});

describe("groupPlayers", () => {
  it("places every player exactly once, including a DH", () => {
    const none = new Map<number, number>();
    const players = [
      entry(1, "P", "Pitcher"),
      entry(2, "TWP", "Two-Way Player"),
      entry(3, "DH", "Hitter"),
      entry(4, "SS", "Infielder"),
      entry(5, "??", "Something New"),
    ].map((e) => toPlayer(e, none, none, new Map()));
    const ids = groupPlayers(players).flatMap((g) =>
      g.players.map((p) => p.id),
    );
    expect(ids.sort()).toEqual([1, 2, 3, 4, 5]);
  });
});

describe("realHeadshots", () => {
  it("drops any image shared between ids", () => {
    const etags = new Map([
      [0, "generic"],
      [1, "a"],
      [2, "generic"],
      [3, "b"],
    ]);
    expect([...realHeadshots(etags).keys()]).toEqual([1, 3]);
  });
});

describe("realHeadshots without the silhouette", () => {
  it("trusts nothing", () => {
    expect(realHeadshots(new Map([[1, "a"]])).size).toBe(0);
  });
});

describe("Savant CSV", () => {
  it("keeps commas and escaped quotes inside quoted fields", () => {
    expect(parseCsv('\uFEFF"name","id"\r\n"Lewis, ""R""",7\r\n')).toEqual([
      { name: 'Lewis, "R"', id: "7" },
    ]);
  });

  it("omits unqualified players instead of scoring them zero", () => {
    const csv =
      '"player_name","player_id","xwoba"\n"A, B","1",29\n"C, D","2",\n"E, F","3",NA\n"G, H","4", \n';
    expect([...parseXwobaPercentiles(csv)]).toEqual([[1, 29]]);
  });

  it("rejects an HTML error page but accepts an empty season", () => {
    expect(() => parseXwobaPercentiles("<!DOCTYPE html>")).toThrow();
    expect(parseXwobaPercentiles('"player_id","xwoba"\n').size).toBe(0);
  });
});
