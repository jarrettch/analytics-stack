//! The nuts: the best hand any two cards could make with a board.
//!
//! Board-relative, as the spec defines it: hero has the nuts when no two
//! cards outside the board would make a better hand, ignoring which cards
//! anyone holds. Ties count (two players with the nut straight both have it).
//! So the nut hand depends only on the board, and hero has it when hero's
//! best hand equals it.
//!
//! **Cost.** Trying all 1,081 two-card pairs against a board's 10 triples is
//! about 100 showdowns. Instead, [`nut_rank`] reads a table of every board's
//! nut hand (2,598,960 boards × 2 bytes ≈ 5 MB), built once in about 0.3 s
//! on 10 threads. A lookup is a sort of five cards plus five adds.
//!
//! Building one board's entry doesn't try every pair either. Non-flush hands
//! depend only on ranks, so it tries each pair of *ranks* still available
//! (at most 91). Flushes need both hole cards in the triple's suit, so it
//! tries each pair of off-board cards of that suit. The test checks this
//! against all 1,081 pairs.

use crate::card::{Card, distinct_mask};
use crate::eval::{HandRank, RANK_KEYS, tables};
use rayon::prelude::*;
use std::sync::OnceLock;

/// C(n, k) for n < 52, k ≤ 5.
const BINOM: [[u32; 6]; 52] = {
    let mut t = [[0u32; 6]; 52];
    let mut n = 0;
    while n < 52 {
        t[n][0] = 1;
        let mut k = 1;
        while k <= 5 && k <= n {
            t[n][k] = if k == n {
                1
            } else {
                t[n - 1][k - 1] + t[n - 1][k]
            };
            k += 1;
        }
        n += 1;
    }
    t
};

const BOARD_COUNT: usize = 2_598_960;

/// Index of a five-card set in 0..C(52,5): its colexicographic rank.
fn board_index(cards: &[Card; 5]) -> usize {
    let mut idx = cards.map(Card::index);
    idx.sort_unstable();
    idx.iter()
        .enumerate()
        .map(|(k, &c)| BINOM[c as usize][k + 1] as usize)
        .sum()
}

/// The nut hand on `board`, computed directly. The cards must be distinct.
fn compute_nut(board: &[Card; 5]) -> u16 {
    let tables = tables();
    let mut rank_count = [0u8; 13];
    let mut suit_ranks = [0u16; 4]; // ranks of each suit on the board
    for c in board {
        rank_count[c.rank() as usize] += 1;
        suit_ranks[c.suit() as usize] |= 1 << c.rank();
    }

    // Rank pairs some two off-board cards can have.
    let mut rank_pairs = [0u32; 91];
    let mut n = 0;
    for a in 0..13 {
        for b in a..13 {
            let available = if a == b {
                rank_count[a] <= 2
            } else {
                rank_count[a] < 4 && rank_count[b] < 4
            };
            if available {
                rank_pairs[n] = RANK_KEYS[a] + RANK_KEYS[b];
                n += 1;
            }
        }
    }

    let mut best = 0u16;
    for i in 0..5 {
        for j in i + 1..5 {
            for k in j + 1..5 {
                let triple = [board[i], board[j], board[k]];
                let sum: u32 = triple.iter().map(|c| RANK_KEYS[c.rank() as usize]).sum();
                for &pair in &rank_pairs[..n] {
                    best = best.max(tables.unsuited(sum + pair));
                }
                let suit = triple[0].suit();
                if triple.iter().all(|c| c.suit() == suit) {
                    let triple_mask = triple.iter().fold(0u16, |m, c| m | 1 << c.rank());
                    let off_board = !suit_ranks[suit as usize] & 0x1FFF;
                    for a in 0..13 {
                        if off_board & 1 << a == 0 {
                            continue;
                        }
                        for b in a + 1..13 {
                            if off_board & 1 << b != 0 {
                                best = best.max(tables.flush(triple_mask | 1 << a | 1 << b));
                            }
                        }
                    }
                }
            }
        }
    }
    best
}

fn nut_table() -> &'static [u16] {
    static TABLE: OnceLock<Box<[u16]>> = OnceLock::new();
    TABLE.get_or_init(|| {
        // Split by highest card so threads share the work; each board's index
        // is unique, so the chunks never collide.
        let entries: Vec<Vec<(u32, u16)>> = (4..52u8)
            .into_par_iter()
            .map(|e| {
                let mut out = Vec::with_capacity(BINOM[e as usize][4] as usize);
                for a in 0..e {
                    for b in a + 1..e {
                        for c in b + 1..e {
                            for d in c + 1..e {
                                let board = [a, b, c, d, e].map(Card::from_index);
                                out.push((board_index(&board) as u32, compute_nut(&board)));
                            }
                        }
                    }
                }
                out
            })
            .collect();
        let mut table = vec![0u16; BOARD_COUNT].into_boxed_slice();
        for (idx, value) in entries.into_iter().flatten() {
            table[idx as usize] = value;
        }
        table
    })
}

/// The best hand any two off-board cards make with `board` (the nuts). The
/// cards must be distinct (asserted in debug builds). The first call builds
/// the table.
pub fn nut_rank(board: &[Card; 5]) -> HandRank {
    debug_assert!(
        distinct_mask(board).is_ok(),
        "repeated card in board {board:?}"
    );
    HandRank::from_table(nut_table()[board_index(board)])
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::parse_exact;
    use crate::eval::Category;
    use crate::plo::best_hand;
    use crate::sim::Rng;

    fn nuts(board: &str) -> HandRank {
        nut_rank(&parse_exact(board).unwrap())
    }

    /// Reference: all 1,081 pairs of off-board cards × the board's 10
    /// triples, through the plain five-card evaluator.
    fn brute_force(board: &[Card; 5]) -> HandRank {
        let board_mask = distinct_mask(board).unwrap();
        let off: Vec<Card> = (0..52)
            .map(Card::from_index)
            .filter(|c| board_mask & c.bit() == 0)
            .collect();
        let mut best = HandRank::WORST;
        for a in 0..off.len() {
            for b in a + 1..off.len() {
                for i in 0..5 {
                    for j in i + 1..5 {
                        for k in j + 1..5 {
                            let five = [off[a], off[b], board[i], board[j], board[k]];
                            best = best.max(crate::eval::eval5(&five).unwrap());
                        }
                    }
                }
            }
        }
        best
    }

    #[test]
    fn board_index_is_a_bijection() {
        let mut seen = vec![false; BOARD_COUNT];
        crate::card::for_each_five_card_hand(|hand| {
            let i = board_index(hand);
            assert!(!seen[i], "{hand:?}");
            seen[i] = true;
        });
        assert!(seen.iter().all(|&s| s));
    }

    #[test]
    fn matches_every_pair_on_random_boards() {
        let mut rng = Rng::new(7);
        let mut deck: Vec<Card> = (0..52).map(Card::from_index).collect();
        for _ in 0..3_000 {
            rng.deal(&mut deck, 5);
            let board: [Card; 5] = deck[..5].try_into().unwrap();
            assert_eq!(nut_rank(&board), brute_force(&board), "{board:?}");
        }
    }

    #[test]
    fn known_boards() {
        // Dry rainbow: QT makes the king-high straight.
        assert_eq!(
            nuts("2c7d9hJsKc"),
            best_hand(
                &parse_exact("QdTc3s4s5h").unwrap(),
                &parse_exact("2c7d9hJsKc").unwrap()
            )
            .unwrap()
        );
        assert_eq!(nuts("2c7d9hJsKc").category(), Category::Straight);
        // Paired board: quads are the nuts (KK in hand).
        assert_eq!(nuts("KcKd7h3s2c").category(), Category::Quads);
        // 7s6s5s on board: 9s8s makes the nine-high straight flush.
        assert_eq!(nuts("7s6s5s2dKh").category(), Category::StraightFlush);
        // Four spades, no straight flush possible: AsQs makes the nut flush.
        assert_eq!(
            nuts("Ks9s5s2sTh"),
            best_hand(
                &parse_exact("AsQs3c4c8d").unwrap(),
                &parse_exact("Ks9s5s2sTh").unwrap()
            )
            .unwrap()
        );
    }

    #[test]
    fn nuts_never_beaten_by_a_dealt_hand() {
        let mut rng = Rng::new(11);
        let mut deck: Vec<Card> = (0..52).map(Card::from_index).collect();
        for _ in 0..20_000 {
            rng.deal(&mut deck, 10);
            let hole: [Card; 5] = deck[..5].try_into().unwrap();
            let board: [Card; 5] = deck[5..10].try_into().unwrap();
            assert!(best_hand(&hole, &board).unwrap() <= nut_rank(&board));
        }
    }
}
