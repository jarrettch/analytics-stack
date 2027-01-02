/**
 * Saves one hand's corrections and note to the session's overlay file
 * (`<PLO_REVIEW_DIR>/corrections/<session>.json`), then rebuilds the
 * session's hands with `plo-review hands`, which applies the overlay and
 * reruns the equity pass. Body: `{ key, entry }`; `entry: null` removes it.
 * 404 unless the review is turned on (see ../../data.ts).
 */
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";

import { correctionsFile, isSessionId, reviewDir } from "../../data";
import type { CorrectionEntry } from "../../types";

const run = promisify(execFile);
const KEY = /^[\w.-]+@\d+\.\d{2}$/;

/** `plo-review`'s folder: `PLO_REVIEW_PACKAGE`, or this repo's copy. */
function packageDir(): string {
  return process.env.PLO_REVIEW_PACKAGE ?? path.resolve(process.cwd(), "../../packages/plo-review");
}

export async function POST(request: Request, { params }: { params: Promise<{ session: string }> }) {
  const { session } = await params;
  const id = decodeURIComponent(session);
  const dir = reviewDir();
  if (!dir || !isSessionId(id)) return new Response(null, { status: 404 });
  const body = (await request.json().catch(() => null)) as { key?: unknown; entry?: unknown } | null;
  if (!body || typeof body.key !== "string" || !KEY.test(body.key)) {
    return Response.json({ error: "key: TABLE@START" }, { status: 400 });
  }
  if (body.entry !== null && (typeof body.entry !== "object" || Array.isArray(body.entry))) {
    return Response.json({ error: "entry: an object, or null to remove it" }, { status: 400 });
  }

  const file = correctionsFile(id)!;
  const overlay = existsSync(file) ? (JSON.parse(await readFile(file, "utf8")) as { hands?: Record<string, CorrectionEntry> }) : {};
  const hands = overlay.hands ?? {};
  if (body.entry === null) delete hands[body.key];
  else hands[body.key] = body.entry as CorrectionEntry;
  await mkdir(path.dirname(file), { recursive: true });
  const part = `${file}.part`;
  await writeFile(part, JSON.stringify({ hands }, null, 1) + "\n");
  await rename(part, file);

  try {
    const { stdout } = await run("uv", ["run", "plo-review", "hands", id], {
      cwd: packageDir(),
      timeout: 300_000,
      // plo-review finds its cache, hands and corrections beside its assets folder.
      env: { ...process.env, PLO_REVIEW_ASSETS: path.join(dir, "assets") },
    });
    return Response.json({ ok: true, output: stdout.split("\n").filter((l) => l.startsWith("corrections") || l.includes("correction ")) });
  } catch (e) {
    const err = e as { stderr?: string; message: string };
    return Response.json({ ok: false, error: `saved, but rebuilding hands failed: ${(err.stderr || err.message).slice(-600)}` }, { status: 500 });
  }
}
