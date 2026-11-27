//! PLO5 showdown: a player's hand is the best five cards using exactly two of
//! their five hole cards and exactly three of the five board cards.
//!
//! That is 10 hole pairs × 10 board triples = 100 candidates per player. The
//! pairs and triples are prepared once ([`Hole`], [`Board`]), so each
//! candidate costs one add and one table lookup. A flush is only possible when
//! the two hole cards and the three board cards all share one suit, which is
//! how the exactly-two rule falls out for flushes.
//!
//! Two ways in:
//! - [`best_hand`] checks that all ten cards are distinct. Use it for anything
//!   typed, pasted or read from outside.
//! - [`Hole::new`], [`Board::new`] and [`Board::best`] skip that check for the
//!   simulation, which deals from a deck and can't repeat a card. Debug builds
//!   still assert it.

use crate::card::{Card, DuplicateCard, distinct_mask};
use crate::eval::{HandRank, RANK_KEYS, tables};

const NO_SUIT: u8 = 4;

/// Two or three cards, summarized for the lookup.
#[derive(Clone, Copy, Debug)]
struct Part {
    rank_sum: u32,
    /// The shared suit, or `NO_SUIT` when the cards aren't all one suit.
    suit: u8,
    rank_mask: u16,
}

impl Part {
    const EMPTY: Part = Part { rank_sum: 0, suit: NO_SUIT, rank_mask: 0 };

    fn new(cards: &[Card]) -> Part {
        let suit = cards[0].suit();
        Part {
            rank_sum: cards.iter().map(|c| RANK_KEYS[c.rank() as usize]).sum(),
            suit: if cards.iter().all(|c| c.suit() == suit) { suit } else { NO_SUIT },
            rank_mask: cards.iter().fold(0, |m, c| m | 1 << c.rank()),
        }
    }
}

/// A five-card PLO5 hole hand, as its 10 two-card pairs.
#[derive(Clone, Debug)]
pub struct Hole {
    pairs: [Part; 10],
    card_mask: u64,
}

impl Hole {
    /// The cards must be distinct (asserted in debug builds).
    pub fn new(cards: &[Card; 5]) -> Hole {
        debug_assert!(distinct_mask(cards).is_ok(), "repeated card in hole {cards:?}");
        let mut pairs = [Part::EMPTY; 10];
        let mut i = 0;
        for a in 0..5 {
            for b in a + 1..5 {
                pairs[i] = Part::new(&[cards[a], cards[b]]);
                i += 1;
            }
        }
        Hole { pairs, card_mask: mask_of(cards) }
    }
}

/// A five-card board, as its 10 three-card triples.
#[derive(Clone, Debug)]
pub struct Board {
    triples: [Part; 10],
    card_mask: u64,
}

impl Board {
    /// The cards must be distinct (asserted in debug builds).
    pub fn new(cards: &[Card; 5]) -> Board {
        debug_assert!(distinct_mask(cards).is_ok(), "repeated card in board {cards:?}");
        let mut triples = [Part::EMPTY; 10];
        let mut i = 0;
        for a in 0..5 {
            for b in a + 1..5 {
                for c in b + 1..5 {
                    triples[i] = Part::new(&[cards[a], cards[b], cards[c]]);
                    i += 1;
                }
            }
        }
        Board { triples, card_mask: mask_of(cards) }
    }

    /// The best hand `hole` makes on this board. The hole and board must not
    /// share a card (asserted in debug builds).
    pub fn best(&self, hole: &Hole) -> HandRank {
        debug_assert_eq!(self.card_mask & hole.card_mask, 0, "hole and board share a card");
        let tables = tables();
        let mut best = 0u16;
        for pair in &hole.pairs {
            for triple in &self.triples {
                let value = if pair.suit == triple.suit && pair.suit != NO_SUIT {
                    tables.flush(pair.rank_mask | triple.rank_mask)
                } else {
                    tables.unsuited(pair.rank_sum + triple.rank_sum)
                };
                best = best.max(value);
            }
        }
        HandRank::from_table(best)
    }
}

fn mask_of(cards: &[Card]) -> u64 {
    cards.iter().fold(0, |m, c| m | c.bit())
}

/// Checked one-off evaluation: rejects any card that appears twice across
/// hole and board. The simulation uses `Hole`/`Board` directly instead.
pub fn best_hand(hole: &[Card; 5], board: &[Card; 5]) -> Result<HandRank, DuplicateCard> {
    let mut all = [hole[0]; 10];
    all[..5].copy_from_slice(hole);
    all[5..].copy_from_slice(board);
    distinct_mask(&all)?;
    Ok(Board::new(board).best(&Hole::new(hole)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::parse_exact;
    use crate::eval::{Category, eval5};

    fn best(hole: &str, board: &str) -> HandRank {
        best_hand(&parse_exact(hole).unwrap(), &parse_exact(board).unwrap()).unwrap()
    }

    fn rank_of(cards: &str) -> HandRank {
        eval5(&parse_exact(cards).unwrap()).unwrap()
    }

    /// Reference: try all 100 two-plus-three combinations through `eval5`.
    fn brute_force(hole: &[Card; 5], board: &[Card; 5]) -> HandRank {
        let mut best = HandRank::WORST;
        for a in 0..5 {
            for b in a + 1..5 {
                for x in 0..5 {
                    for y in x + 1..5 {
                        for z in y + 1..5 {
                            let five = [hole[a], hole[b], board[x], board[y], board[z]];
                            best = best.max(eval5(&five).unwrap());
                        }
                    }
                }
            }
        }
        best
    }

    #[test]
    fn four_flush_board_needs_two_suited_hole_cards() {
        // One heart in hand on a four-heart board: no flush.
        let r = best("AhQdJc8s6d", "2h5h9hKh3c");
        assert_ne!(r.category(), Category::Flush);
        assert_eq!(r, rank_of("AhQdKh9h5h")); // ace-high, no flush
        // Two hearts in hand: flush.
        assert_eq!(best("AhQhJc8s6d", "2h5h9hKh3c").category(), Category::Flush);
    }

    #[test]
    fn five_suited_board_needs_two_suited_hole_cards() {
        // A made flush on board plays only with two hearts from hand.
        let board = "2h5h9hKhJh";
        assert_ne!(best("AhQdQc8s6d", board).category(), Category::Flush);
        assert_eq!(best("AhQdQc8s6d", board), rank_of("QdQcKhJh9h")); // queens
        assert_eq!(best("Ah3hQc8s6d", board), rank_of("AhKhJh9h3h"));
    }

    #[test]
    fn rejects_a_card_shared_by_hole_and_board() {
        let hole = parse_exact("AhQdJc8s6d").unwrap();
        let board = parse_exact("2h5h9hKhAh").unwrap();
        assert!(best_hand(&hole, &board).is_err());
    }

    #[test]
    fn single_suited_hole_card_cannot_complete_a_royal() {
        // Ts alone can't use As Ks Qs Js; best is the K-high straight.
        let r = best("Ts9h8h7c3c", "AsKsQsJs2d");
        assert_eq!(r, rank_of("KsQsJsTs9h"));
        assert_eq!(r.category(), Category::Straight);
    }

    #[test]
    fn board_quads_play_as_trips() {
        assert_eq!(best("AcKdQhJcTs", "9c9d9h9s2c").category(), Category::Trips);
        // A hole pair fills up with three board nines.
        assert_eq!(best("AcAdQhJc3s", "9c9d9h9s2c"), rank_of("9c9d9hAcAd"));
    }

    #[test]
    fn hole_quads_play_as_one_pair() {
        assert_eq!(best("AcAdAhAsKd", "2c7d9hJs3c").category(), Category::OnePair);
    }

    #[test]
    fn board_straight_needs_two_hole_cards() {
        // Board 5-6-7-8-9 rainbow, nothing connecting in hand.
        let r = best("AcAdKhKsQd", "5c6d7h8s9c");
        assert_ne!(r.category(), Category::Straight);
        assert_eq!(r, rank_of("AcAd9c8s7h"));
        // T-J in hand makes the jack-high straight.
        assert_eq!(best("TcJd2h2s3d", "5c6d7h8s9c"), rank_of("JdTc9c8s7h"));
    }

    /// Random deals agree with the brute-force reference.
    #[test]
    fn matches_brute_force_on_random_deals() {
        let mut state = 0x9E37_79B9_7F4A_7C15u64;
        let mut next = move || {
            // splitmix64
            state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
            let mut z = state;
            z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            z ^ (z >> 31)
        };
        for _ in 0..50_000 {
            let mut deck: Vec<Card> = (0..52).map(Card::from_index).collect();
            for i in 0..10 {
                let j = i + (next() % (52 - i as u64)) as usize;
                deck.swap(i, j);
            }
            let hole: [Card; 5] = deck[0..5].try_into().unwrap();
            let board: [Card; 5] = deck[5..10].try_into().unwrap();
            assert_eq!(
                best_hand(&hole, &board).unwrap(),
                brute_force(&hole, &board),
                "hole {hole:?} board {board:?}"
            );
        }
    }
}
