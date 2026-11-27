//! Five-card hand evaluator.
//!
//! Every five-card hand falls into one of 7,462 strength classes. A hand's
//! [`HandRank`] is its class number, 1 (7-5-4-3-2 offsuit) to 7462 (royal
//! flush), so a larger rank is a stronger hand and equal ranks tie. This is
//! the reverse of Cactus Kev's numbering: ours = 7463 − his.
//!
//! Two lookup tables, built once on first use:
//! - flush: indexed by the 13-bit mask of ranks, for five cards of one suit.
//! - rank sum: indexed by the sum of per-rank keys ([`RANK_KEYS`]), for
//!   everything else. The keys are chosen so that no two five-card rank
//!   multisets share a sum, which turns paired hands into one array lookup.

use crate::card::{Card, DuplicateCard, distinct_mask};
use std::sync::OnceLock;

/// Per-rank keys whose five-card sums are unique across all rank multisets
/// (each rank used at most four times). Found by greedy search: each key is
/// the smallest value above the previous one that keeps every sum unique.
/// `rank_keys_give_unique_sums` checks the property.
pub(crate) const RANK_KEYS: [u32; 13] = [
    0, 1, 5, 22, 94, 312, 992, 2422, 5624, 12522, 19998, 43258, 79415,
];

/// Largest possible key sum: four aces and a king.
const MAX_RANK_SUM: usize = (4 * RANK_KEYS[12] + RANK_KEYS[11]) as usize;

/// Strength class of a five-card hand, 1..=7462; larger is stronger.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub struct HandRank(u16);

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub enum Category {
    HighCard,
    OnePair,
    TwoPair,
    Trips,
    Straight,
    Flush,
    FullHouse,
    Quads,
    StraightFlush,
}

impl Category {
    /// Weakest to strongest.
    pub const ALL: [Category; 9] = [
        Category::HighCard,
        Category::OnePair,
        Category::TwoPair,
        Category::Trips,
        Category::Straight,
        Category::Flush,
        Category::FullHouse,
        Category::Quads,
        Category::StraightFlush,
    ];

    /// Number of distinct strength classes in each category.
    pub const fn class_count(self) -> u16 {
        match self {
            Category::HighCard => 1277,
            Category::OnePair => 2860,
            Category::TwoPair => 858,
            Category::Trips => 858,
            Category::Straight => 10,
            Category::Flush => 1277,
            Category::FullHouse => 156,
            Category::Quads => 156,
            Category::StraightFlush => 10,
        }
    }
}

impl HandRank {
    pub const WORST: HandRank = HandRank(1);
    pub const BEST: HandRank = HandRank(7462);

    /// Only the tables produce ranks, so every `HandRank` is in range.
    pub(crate) const fn from_table(value: u16) -> HandRank {
        HandRank(value)
    }

    pub const fn value(self) -> u16 {
        self.0
    }

    pub fn category(self) -> Category {
        let mut ceiling = 0u16;
        for cat in Category::ALL {
            ceiling += cat.class_count();
            if self.0 <= ceiling {
                return cat;
            }
        }
        unreachable!("hand rank {} out of range", self.0)
    }
}

pub(crate) struct Tables {
    flush: Box<[u16; 8192]>,
    rank_sum: Box<[u16]>,
}

impl Tables {
    /// Five suited cards with these ranks.
    #[inline]
    pub(crate) fn flush(&self, rank_mask: u16) -> u16 {
        self.flush[rank_mask as usize]
    }

    /// Five cards, not all one suit, whose [`RANK_KEYS`] add to `sum`.
    #[inline]
    pub(crate) fn unsuited(&self, sum: u32) -> u16 {
        self.rank_sum[sum as usize]
    }
}

pub(crate) fn tables() -> &'static Tables {
    static TABLES: OnceLock<Tables> = OnceLock::new();
    TABLES.get_or_init(build_tables)
}

/// Evaluates five cards, rejecting repeats.
pub fn eval5(cards: &[Card; 5]) -> Result<HandRank, DuplicateCard> {
    distinct_mask(cards)?;
    let tables = tables();
    let suit = cards[0].suit();
    let value = if cards.iter().all(|c| c.suit() == suit) {
        tables.flush(cards.iter().fold(0, |m, c| m | 1 << c.rank()))
    } else {
        tables.unsuited(cards.iter().map(|c| RANK_KEYS[c.rank() as usize]).sum())
    };
    Ok(HandRank(value))
}

/// Calls `f` with the rank counts of every five-card rank multiset (each
/// rank at most four times): 6,175 in all.
pub(crate) fn for_each_rank_multiset(mut f: impl FnMut(&[u8; 13])) {
    fn walk(rank: usize, left: u8, counts: &mut [u8; 13], f: &mut impl FnMut(&[u8; 13])) {
        if rank == 13 {
            if left == 0 {
                f(counts);
            }
            return;
        }
        for n in 0..=left.min(4) {
            counts[rank] = n;
            walk(rank + 1, left - n, counts, f);
        }
        counts[rank] = 0;
    }
    walk(0, 5, &mut [0; 13], &mut f);
}

fn rank_key_sum(counts: &[u8; 13]) -> u32 {
    (0..13).map(|r| counts[r] as u32 * RANK_KEYS[r]).sum()
}

/// Sort key for a hand class, from first principles: the category in the
/// top bits, then the ranks that break ties within it, most important first.
/// Only used to build the tables.
fn class_key(counts: &[u8; 13], suited: bool) -> u32 {
    // (count, rank), most copies first, then highest rank first.
    let mut groups: Vec<(u8, u8)> = (0..13u8)
        .filter(|&r| counts[r as usize] > 0)
        .map(|r| (counts[r as usize], r))
        .collect();
    groups.sort_by(|a, b| b.0.cmp(&a.0).then(b.1.cmp(&a.1)));

    let straight_high = if groups.len() == 5 {
        let (hi, lo) = (groups[0].1, groups[4].1);
        if hi - lo == 4 {
            Some(hi)
        } else if hi == 12 && groups[1].1 == 3 {
            Some(3) // wheel: A-2-3-4-5 plays five-high
        } else {
            None
        }
    } else {
        None
    };

    let shape: Vec<u8> = groups.iter().map(|g| g.0).collect();
    let category = match (straight_high, suited, shape.as_slice()) {
        (Some(_), true, _) => Category::StraightFlush,
        (_, _, [4, 1]) => Category::Quads,
        (_, _, [3, 2]) => Category::FullHouse,
        (None, true, _) => Category::Flush,
        (Some(_), false, _) => Category::Straight,
        (_, _, [3, 1, 1]) => Category::Trips,
        (_, _, [2, 2, 1]) => Category::TwoPair,
        (_, _, [2, 1, 1, 1]) => Category::OnePair,
        _ => Category::HighCard,
    };

    let tiebreak: Vec<u8> = match straight_high {
        Some(hi) => vec![hi],
        None => groups.iter().map(|g| g.1).collect(),
    };
    let mut key = (category as u32) << 20;
    for (i, r) in tiebreak.iter().enumerate() {
        key |= (*r as u32) << (16 - 4 * i);
    }
    key
}

fn build_tables() -> Tables {
    enum Slot {
        Flush(usize),
        RankSum(usize),
    }

    let mut entries: Vec<(u32, Slot)> = Vec::with_capacity(7462);
    for_each_rank_multiset(|counts| {
        entries.push((class_key(counts, false), Slot::RankSum(rank_key_sum(counts) as usize)));
        if counts.iter().all(|&c| c <= 1) {
            let mask = (0..13).filter(|&r| counts[r] == 1).fold(0, |m, r| m | 1 << r);
            entries.push((class_key(counts, true), Slot::Flush(mask)));
        }
    });

    entries.sort_by_key(|e| e.0);
    let mut flush = Box::new([0u16; 8192]);
    let mut rank_sum = vec![0u16; MAX_RANK_SUM + 1].into_boxed_slice();
    let mut class = 0u16;
    let mut prev_key = None;
    for (key, slot) in entries {
        if prev_key != Some(key) {
            class += 1;
            prev_key = Some(key);
        }
        match slot {
            Slot::Flush(mask) => flush[mask] = class,
            Slot::RankSum(sum) => {
                assert_eq!(rank_sum[sum], 0, "rank key collision at {sum}");
                rank_sum[sum] = class;
            }
        }
    }
    assert_eq!(class, 7462, "expected 7,462 hand classes");
    Tables { flush, rank_sum }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::parse_exact;
    use std::collections::HashSet;

    fn rank_of(s: &str) -> HandRank {
        eval5(&parse_exact::<5>(s).unwrap()).unwrap()
    }

    #[test]
    fn rank_keys_give_unique_sums() {
        let mut seen = HashSet::new();
        for_each_rank_multiset(|counts| {
            let sum = rank_key_sum(counts);
            assert!(seen.insert(sum), "duplicate sum {sum}");
        });
        assert_eq!(seen.len(), 6175); // 7,462 classes minus 1,287 flush masks
    }

    /// Every five-card hand from a full deck: totals per category must match
    /// the textbook counts, and each category must use exactly its classes.
    #[test]
    fn full_deck_category_counts() {
        let expected: [(Category, u32); 9] = [
            (Category::HighCard, 1_302_540),
            (Category::OnePair, 1_098_240),
            (Category::TwoPair, 123_552),
            (Category::Trips, 54_912),
            (Category::Straight, 10_200),
            (Category::Flush, 5_108),
            (Category::FullHouse, 3_744),
            (Category::Quads, 624),
            (Category::StraightFlush, 40),
        ];
        let mut hands = [0u32; 9];
        let mut classes: Vec<HashSet<u16>> = vec![HashSet::new(); 9];
        let deck: Vec<Card> = (0..52).map(Card::from_index).collect();
        for a in 0..52 {
            for b in a + 1..52 {
                for c in b + 1..52 {
                    for d in c + 1..52 {
                        for e in d + 1..52 {
                            let r = eval5(&[deck[a], deck[b], deck[c], deck[d], deck[e]]).unwrap();
                            let cat = r.category() as usize;
                            hands[cat] += 1;
                            classes[cat].insert(r.value());
                        }
                    }
                }
            }
        }
        for (cat, count) in expected {
            assert_eq!(hands[cat as usize], count, "{cat:?} hand count");
            assert_eq!(
                classes[cat as usize].len() as u16,
                cat.class_count(),
                "{cat:?} class count"
            );
        }
    }

    /// One hand per category, weakest to strongest, each checked for its
    /// category and against the one below it. Catches categories swapped in
    /// the enum, which the counts alone would not.
    #[test]
    fn categories_rank_in_order() {
        let ladder = [
            ("AcKdQhJs9c", Category::HighCard),
            ("2c2d3h4s5c", Category::OnePair),
            ("AcAdKhKsQc", Category::TwoPair),
            ("2c2d2h3s4c", Category::Trips),
            ("5c4d3h2sAc", Category::Straight),
            ("7h5h4h3h2h", Category::Flush),
            ("2c2d2h3s3c", Category::FullHouse),
            ("2c2d2h2s3c", Category::Quads),
            ("5h4h3h2hAh", Category::StraightFlush),
        ];
        for (i, (cards, cat)) in ladder.iter().enumerate() {
            assert_eq!(rank_of(cards).category(), *cat, "{cards}");
            assert_eq!(Category::ALL[i], *cat);
            if i > 0 {
                assert!(rank_of(cards) > rank_of(ladder[i - 1].0), "{cards}");
            }
        }
    }

    /// Category edges against Cactus Kev's published numbering
    /// (1 = royal flush, 7462 = 7-5-4-3-2), an outside reference.
    #[test]
    fn matches_cactus_kev_category_edges() {
        let cactus_kev = [
            ("AsKsQsJsTs", 1),
            ("5s4s3s2sAs", 10),
            ("AcAdAhAsKc", 11),
            ("2c2d2h2s3c", 166),
            ("AcAdAhKsKc", 167),
            ("2c2d2h3s3c", 322),
            ("AhKhQhJh9h", 323),
            ("7h5h4h3h2h", 1599),
            ("AcKdQhJsTc", 1600),
            ("5c4d3h2sAc", 1609),
            ("AcAdAhKsQc", 1610),
            ("2c2d2h4s3c", 2467),
            ("AcAdKhKsQc", 2468),
            ("3c3d2h2s4c", 3325),
            ("AcAdKhQsJc", 3326),
            ("2c2d5h4s3c", 6185),
            ("AcKdQhJs9c", 6186),
            ("7c5d4h3s2c", 7462),
        ];
        for (cards, kev) in cactus_kev {
            assert_eq!(rank_of(cards).value(), 7463 - kev, "{cards}");
        }
    }

    #[test]
    fn rejects_repeated_cards() {
        let hand = parse_exact::<4>("AsKsQsJs").unwrap();
        assert!(eval5(&[hand[0], hand[1], hand[2], hand[3], hand[0]]).is_err());
    }

    #[test]
    fn orderings_within_categories() {
        // Wheel is the lowest straight; broadway the highest.
        assert!(rank_of("5c4d3h2sAc") < rank_of("6c5d4h3s2c"));
        assert!(rank_of("AcKdQhJsTc") > rank_of("KcQdJhTs9c"));
        // Steel wheel is the lowest straight flush, still above quads.
        assert!(rank_of("5h4h3h2hAh") < rank_of("6h5h4h3h2h"));
        assert!(rank_of("5h4h3h2hAh") > rank_of("AcAdAhAsKc"));
        // Kickers.
        assert!(rank_of("9c9d9h9sAc") > rank_of("9c9d9h9sKc"));
        assert!(rank_of("KcKdQhQs3c") > rank_of("KcKdQhQs2c"));
        assert!(rank_of("AcAdKhQs3c") > rank_of("AcAdKhJsTc"));
        // Full house compares trips first.
        assert!(rank_of("3c3d3hAsAc") > rank_of("2c2d2hAsAh"));
        // Suits never matter outside flushes.
        assert_eq!(rank_of("AcKdQhJs9c"), rank_of("AdKhQsJc9d"));
        // A-high flush beats K-high flush.
        assert!(rank_of("Ah9h7h5h3h") > rank_of("KhQhJh9h8h"));
    }
}
