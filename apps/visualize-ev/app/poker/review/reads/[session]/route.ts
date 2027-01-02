/**
 * Saves one answer to the review queue in the session's answers file
 * (`<PLO_REVIEW_DIR>/corrections/<session>.reads.json`), then rebuilds the
 * session's hands, which applies it to the cached read. Body:
 * `{ key, value }`: a value in the region's format, `null` for "can't tell",
 * or `value` left out to remove the answer. 404 unless the review is turned
 * on (see ../../data.ts).
 */
import { existsSync } from "node:fs";
import { readFile } from "node:fs/promises";

import { isSessionId, readsFile, reviewDir } from "../../data";
import { rebuildHands, writeJson } from "../../rebuild";

const KEY = /^\d+\/(?:pot|board\d|hero\d|seat\d\.(?:stack|bet|action|backs|button|shown))@\d+\.\d{3}$/;
const AMOUNT = /^\d+(?:\.\d{1,2})?$/;
const CARD = /^[2-9TJQKA][cdhs]$/;
const ACTIONS = new Set(["CALL", "CHECK", "FOLD", "BET", "RAISE", "BB", "SB", "ALL-IN", "STRADDLE", "POST", "SITTING OUT"]);

/** The value in the cache's format for the region, or an error message. */
function check(roi: string, value: string): string | { error: string } {
  const kind = roi.replace(/^seat\d\./, "").replace(/\d$/, "");
  if (kind === "backs" || kind === "button") return value === "yes" || value === "no" ? value : { error: "yes or no" };
  if (value === "none") return value;
  if (kind === "stack" || kind === "bet" || kind === "pot") return AMOUNT.test(value) ? value : { error: "an amount like 12.86, or none" };
  if (kind === "board") return CARD.test(value) ? value : { error: "a card like Td, or none" };
  if (kind === "hero") return CARD.test(value.replace(/~$/, "")) ? value : { error: "a card like Td (Td~ if dimmed), or none" };
  if (kind === "action") return ACTIONS.has(value) ? value : { error: `one of ${[...ACTIONS].join(", ")}, or none` };
  const cards = value.split(" ");
  return cards.length === 5 && cards.every((c) => CARD.test(c)) ? value : { error: "five cards like As Qh 9d 8s 5c, or none" };
}

export async function POST(request: Request, { params }: { params: Promise<{ session: string }> }) {
  const { session } = await params;
  const id = decodeURIComponent(session);
  const dir = reviewDir();
  if (!dir || !isSessionId(id)) return new Response(null, { status: 404 });
  const body = (await request.json().catch(() => null)) as { key?: unknown; value?: unknown } | null;
  if (!body || typeof body.key !== "string" || !KEY.test(body.key)) {
    return Response.json({ error: "key: TRACK/REGION@TIME" }, { status: 400 });
  }
  let value: string | null | undefined;
  if (typeof body.value === "string") {
    const checked = check(body.key.slice(body.key.indexOf("/") + 1, body.key.indexOf("@")), body.value.trim());
    if (typeof checked !== "string") return Response.json(checked, { status: 400 });
    value = checked;
  } else if (body.value === null || body.value === undefined) {
    value = body.value;
  } else {
    return Response.json({ error: "value: a string, null, or left out" }, { status: 400 });
  }

  const file = readsFile(id)!;
  const reads = existsSync(file) ? ((JSON.parse(await readFile(file, "utf8")) as { reads?: Record<string, { value: string | null }> }).reads ?? {}) : {};
  if (value === undefined) delete reads[body.key];
  else reads[body.key] = { value };
  await writeJson(file, { reads });

  const result = await rebuildHands(dir, id, (l) => l.startsWith("answered read") || l.includes("hands, "));
  return Response.json(result, { status: result.ok ? 200 : 500 });
}
