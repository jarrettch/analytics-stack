export type PlayerType = "batter" | "pitcher";

/** Parses CSV with quoted fields, which Savant uses for "Last, First" names. */
export function parseCsv(text: string): Record<string, string>[] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  const input = text.replace(/^\uFEFF/, "");

  for (let i = 0; i < input.length; i++) {
    const char = input[i];
    if (quoted) {
      if (char === '"' && input[i + 1] === '"') {
        field += '"';
        i++;
      } else if (char === '"') {
        quoted = false;
      } else {
        field += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(field);
      field = "";
    } else if (char === "\n") {
      rows.push([...row, field]);
      row = [];
      field = "";
    } else if (char !== "\r") {
      field += char;
    }
  }
  if (field || row.length) rows.push([...row, field]);

  const [header, ...body] = rows;
  if (!header) return [];
  return body
    .filter((cells) => cells.some(Boolean))
    .map((cells) =>
      Object.fromEntries(header.map((name, i) => [name, cells[i] ?? ""])),
    );
}

/** Maps player id to xwOBA percentile. Unqualified players are left out. */
export function parseXwobaPercentiles(csv: string): Map<number, number> {
  // Savant can answer 200 with an HTML error page. Zero rows is fine, though:
  // that is what the first days of a season look like.
  const header = csv.split("\n", 1)[0] ?? "";
  if (!header.includes("player_id") || !header.includes("xwoba")) {
    throw new Error("Savant percentile response is not the expected CSV");
  }
  const percentiles = new Map<number, number>();
  for (const row of parseCsv(csv)) {
    const id = Number(row.player_id);
    const percentile = Number(row.xwoba?.trim() || NaN);
    if (Number.isFinite(id) && Number.isFinite(percentile)) {
      percentiles.set(id, percentile);
    }
  }
  return percentiles;
}

export async function fetchXwobaPercentiles(
  type: PlayerType,
  season: number,
): Promise<Map<number, number>> {
  const response = await fetch(
    `https://baseballsavant.mlb.com/leaderboard/percentile-rankings?type=${type}&year=${season}&csv=true`,
    { next: { revalidate: 21600 }, signal: AbortSignal.timeout(20_000) },
  );
  if (!response.ok) throw new Error(`Savant returned ${response.status}`);
  return parseXwobaPercentiles(await response.text());
}
