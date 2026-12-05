// Where the PLO5 rankings data lives. build_dataset writes the files and
// packages/plo-engine/scripts/upload_web.sh puts them in Vercel Blob under
// plo5/<dataset version>/, so each version's files never change once uploaded.

/** The dataset this build of the site reads. */
export const PLO5_DATASET_VERSION = "2026.11.27";

/** Public base URL of the Blob store (no trailing slash). */
const BLOB_BASE = "https://06qgxhjzhz9knvko.public.blob.vercel-storage.com";

/**
 * Base URL of manifest.json, hands.bin and eq_*.bin. NEXT_PUBLIC_PLO5_DATA_URL
 * overrides it; without a Blob store, local dev serves the files copied into
 * public/poker/data.
 */
export const PLO5_DATA_URL =
  process.env.NEXT_PUBLIC_PLO5_DATA_URL ??
  (BLOB_BASE ? `${BLOB_BASE}/plo5/${PLO5_DATASET_VERSION}` : "/poker/data");
