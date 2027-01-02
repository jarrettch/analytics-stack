/** Shared formatting for the review pages (client and server). */

export function money(x: number | null | undefined, signed = false): string {
  if (x === null || x === undefined) return "?";
  const text = Math.abs(x).toFixed(2);
  if (!signed) return x < 0 ? `-${text}` : text;
  return x > 0 ? `+${text}` : x < 0 ? `−${text}` : text;
}

export function signedClass(x: number | null | undefined): string {
  if (!x) return "";
  return x > 0 ? "text-emerald-400" : "text-red-400";
}

export const pct = (x: number, digits = 1) => `${(x * 100).toFixed(digits)}%`;

/** Seconds into a recording as m:ss. */
export function clock(t: number): string {
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

/** Suit colours as the trainer page draws them (the client's four-colour deck): c d h s. */
export const SUIT_CLASS: Record<string, string> = {
  c: "text-emerald-400",
  d: "text-sky-400",
  h: "text-red-400",
  s: "text-foreground",
};

/** "As Kd 7c" or "AsKd7c" -> ["As", "Kd", "7c"]; "10" for T, "?" for unread. Null if anything else is in there. */
export function parseCards(text: string): (string | null)[] | null {
  const card = /(10|[2-9TJQKA])([cdhs])|\?\??/gi;
  if (text.replace(card, "").replace(/[\s,]/g, "")) return null;
  return [...text.matchAll(card)].map(([, rank, suit]) =>
    rank && suit ? (rank === "10" ? "T" : rank.toUpperCase()) + suit.toLowerCase() : null,
  );
}
