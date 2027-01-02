/** A hand as `plo-review hands` writes it (see `plo_review/hands.py`'s `to_json` and `equity.py`). Money is in dollars. */

export type Street = "preflop" | "flop" | "turn" | "river";
export const STREETS: Street[] = ["preflop", "flop", "turn", "river"];
export const BOARD_AT: Record<Street, number> = { preflop: 0, flop: 3, turn: 4, river: 5 };

export type Action = {
  street: Street;
  seat: number;
  type: string;
  amount: number;
  to_amount: number;
  all_in: boolean;
  ts: number;
  inferred: boolean;
};

export type AllInPot = {
  street: Street;
  pot: number;
  equity: Record<string, number>;
  hero_won: number;
  hero_ev: number;
};

export type RangeStreet = {
  hero: number;
  std_error: number;
  known: Record<string, number>;
  ranged: number;
  unseen?: number;
};

export type Equity = {
  by_street: Partial<Record<Street, Record<string, number>>>;
  all_in: AllInPot[];
  hero_ev_net: number | null;
  vs_range?: { range: string; label: string; by_street: Partial<Record<Street, RangeStreet>> };
  all_in_skipped?: string;
  errors?: string[];
};

export type Hand = {
  session_id: string;
  table_name: string;
  table_size: string;
  game_type: string;
  start_ts: number;
  end_ts: number;
  video_file: string;
  stakes: number[];
  ante: number;
  button_seat: number | null;
  seats: { seat: number; name: string | null; stack_start: number | null; stack_end: number | null }[];
  hero: { seat: number; cards: (string | null)[] };
  showdown: Record<string, (string | null)[]>;
  board: (string | null)[];
  rabbit_hunt: (string | null)[];
  actions: Action[];
  pots: { amount: number; eligible_seats: number[]; winners: number[] }[];
  won: Record<string, number>;
  uncalled: Record<string, number>;
  rake: number | null;
  result: { hero_net: number | null };
  flags: {
    incomplete: boolean;
    covered: boolean;
    cards_resolved: string[];
    low_confidence: boolean;
    problems: string[];
  };
  equity?: Equity;
  /** Present when the corrections overlay has an entry for this hand. */
  review?: { key: string; corrected: string[]; skipped?: string[]; note?: string; checked?: boolean; cleared?: string[] };
};

/** A fixed amount, and the action it was made for: it isn't applied to any other (`was`: the amount read). */
export type ActionFix = { to_amount: number; street: Street; seat: number; type: string; was: number };

/** One hand's entry in the corrections overlay (see plo_review/corrections.py). */
export type CorrectionEntry = {
  hero?: (string | null)[];
  board?: (string | null)[];
  showdown?: Record<string, (string | null)[] | null>;
  actions?: Record<string, ActionFix>;
  won?: Record<string, number>;
  checked?: boolean;
  note?: string;
};

/** The overlay key for a hand, as plo_review.corrections.key makes it. */
export const handKey = (h: { table_name: string; start_ts: number }) => `${h.table_name}@${h.start_ts.toFixed(2)}`;

/** A read the hands had to drop, from `plo-review queue`; see plo_review/queue.py. */
export type QueueItem = {
  key: string;
  track: number;
  roi: string;
  t: number;
  since: number;
  table: string;
  read: string | null;
  agreement: number;
  hand: string | null;
  problems: string[];
  crop: string | null;
  /** From the answers file; `value: null` is "can't tell". */
  answer: { value: string | null } | null;
};

/** One clip from `plo-review clips`: recording time t is t - first_frame_ts in the clip. */
export type Clip = { file: string; first_frame_ts: number; end_ts: number; hands: string[]; bytes: number };

export type SessionSummary = {
  id: string;
  hands: number;
  flagged: number;
  incomplete: number;
  tables: number;
  stakes: string[];
  heroNet: number;
  heroEvNet: number | null;
  allInPots: number;
  video: string | null;
};
