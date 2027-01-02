//! Exact PLO5 equity for known hands: every runout of the remaining deck.
//!
//! For reviewing hands where everyone's cards were shown (an all-in, or a
//! showdown), so there's no random opponent to simulate. Up to [`MAX_HANDS`]
//! hands, a full table: preflop heads-up is C(42, 5) = 850,668 runouts, and
//! each extra hand shrinks the deck. A hand can be in some pots and not others (side pots),
//! so each pot is scored over its own players.
//!
//! Shares are tallied as integers in units of 1/840 of a pot (840 is the
//! smallest number that 1 to 8 winners all divide), so a split pot adds up
//! exactly however many runouts there are.

use crate::card::{Card, DuplicateCard, distinct_mask};
use crate::plo::{Board, Hole};
use rayon::prelude::*;
use std::fmt;

/// Each pot is split among up to this many players.
pub const MAX_HANDS: usize = 8;

/// A pot split `w` ways pays each winner `SHARE_UNIT / w`.
const SHARE_UNIT: u64 = 840;

/// What can be wrong with a request.
#[derive(Debug, PartialEq, Eq)]
pub enum EquityError {
    Duplicate(DuplicateCard),
    BoardSize(usize),
    HandCount(usize),
    /// A pot names a hand that doesn't exist.
    PotHand(usize),
    /// A pot names the same hand twice.
    PotRepeat(usize),
    EmptyPot,
    /// The deck can't fill the hands to deal and the board.
    DeckShort,
    /// Opponents to deal from a range: 1 to `sim::MAX_RANGED`.
    RangedCount(usize),
}

impl fmt::Display for EquityError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            EquityError::Duplicate(d) => write!(f, "{d}"),
            EquityError::BoardSize(n) => write!(f, "a board has 0, 3, 4 or 5 cards, not {n}"),
            EquityError::HandCount(n) => write!(f, "between 1 and {MAX_HANDS} hands, not {n}"),
            EquityError::PotHand(i) => write!(f, "a pot names hand {i}, which isn't given"),
            EquityError::PotRepeat(i) => write!(f, "a pot names hand {i} twice"),
            EquityError::EmptyPot => write!(f, "a pot has no players"),
            EquityError::DeckShort => write!(f, "not enough cards left to deal"),
            EquityError::RangedCount(n) => {
                write!(f, "between 1 and {} opponents from a range, not {n}", crate::sim::MAX_RANGED)
            }
        }
    }
}

impl std::error::Error for EquityError {}

/// Each hand's share of each pot over every runout.
#[derive(Debug, Clone, PartialEq)]
pub struct Exact {
    /// `shares[pot][hand]`: the hand's expected share of that pot, 0 to 1
    /// (0 for a hand not in the pot). Each pot's shares sum to 1.
    pub shares: Vec<Vec<f64>>,
    /// How many runouts were dealt (1 when the board is complete).
    pub runouts: u64,
}

/// Exact equity of `hands` on `board` (0, 3, 4 or 5 cards), with `dead` cards
/// out of the deck. `pots` lists the hands in each pot, by index; an empty
/// list means one pot among every hand.
pub fn exact_equity(
    hands: &[[Card; 5]],
    board: &[Card],
    dead: &[Card],
    pots: &[Vec<usize>],
) -> Result<Exact, EquityError> {
    if hands.is_empty() || hands.len() > MAX_HANDS {
        return Err(EquityError::HandCount(hands.len()));
    }
    if !matches!(board.len(), 0 | 3 | 4 | 5) {
        return Err(EquityError::BoardSize(board.len()));
    }
    let all_pots: Vec<Vec<usize>> = if pots.is_empty() { vec![(0..hands.len()).collect()] } else { pots.to_vec() };
    for pot in &all_pots {
        if pot.is_empty() {
            return Err(EquityError::EmptyPot);
        }
        if let Some(&i) = pot.iter().find(|&&i| i >= hands.len()) {
            return Err(EquityError::PotHand(i));
        }
        if let Some((_, &i)) = pot.iter().enumerate().find(|&(at, i)| pot[..at].contains(i)) {
            return Err(EquityError::PotRepeat(i));
        }
    }
    let known: Vec<Card> = hands.iter().flatten().chain(board).chain(dead).copied().collect();
    let used = distinct_mask(&known).map_err(EquityError::Duplicate)?;
    let deck: Vec<Card> = (0..52).map(Card::from_index).filter(|c| used & c.bit() == 0).collect();
    let need = 5 - board.len();
    if deck.len() < need {
        return Err(EquityError::DeckShort);
    }

    let holes: Vec<Hole> = hands.iter().map(Hole::new).collect();
    let score = |runout: &[Card]| -> Vec<Vec<u64>> {
        let mut cards = [Card::from_index(0); 5];
        cards[..board.len()].copy_from_slice(board);
        cards[board.len()..].copy_from_slice(runout);
        let made = Board::new(&cards);
        let ranks: Vec<_> = holes.iter().map(|h| made.best(h)).collect();
        all_pots
            .iter()
            .map(|pot| {
                let best = pot.iter().map(|&i| ranks[i]).max().expect("pots aren't empty");
                let winners = pot.iter().filter(|&&i| ranks[i] == best).count() as u64;
                let mut won = vec![0u64; hands.len()];
                for &i in pot {
                    if ranks[i] == best {
                        won[i] = SHARE_UNIT / winners;
                    }
                }
                won
            })
            .collect()
    };

    let empty = || vec![vec![0u64; hands.len()]; all_pots.len()];
    let add = |mut a: Vec<Vec<u64>>, b: Vec<Vec<u64>>| {
        for (pa, pb) in a.iter_mut().zip(b) {
            for (x, y) in pa.iter_mut().zip(pb) {
                *x += y;
            }
        }
        a
    };
    // Split on the first runout card so the work spreads across cores.
    let (tally, runouts) = if need == 0 {
        (score(&[]), 1)
    } else {
        (0..deck.len())
            .into_par_iter()
            .map(|first| {
                let mut tally = empty();
                let mut count = 0u64;
                let mut runout = vec![deck[first]];
                for_each_runout(&deck[first + 1..], need - 1, &mut runout, &mut |r| {
                    tally = add(std::mem::take(&mut tally), score(r));
                    count += 1;
                });
                (tally, count)
            })
            .reduce(|| (empty(), 0), |(a, n), (b, m)| (add(a, b), n + m))
    };
    let total = (runouts * SHARE_UNIT) as f64;
    Ok(Exact {
        shares: tally.iter().map(|pot| pot.iter().map(|&w| w as f64 / total).collect()).collect(),
        runouts,
    })
}

/// Calls `f` with `runout` extended by each way to pick `k` more cards from
/// `rest`, in order.
fn for_each_runout(rest: &[Card], k: usize, runout: &mut Vec<Card>, f: &mut impl FnMut(&[Card])) {
    if k == 0 {
        f(runout);
        return;
    }
    for i in 0..rest.len() {
        if rest.len() - i < k {
            break;
        }
        runout.push(rest[i]);
        for_each_runout(&rest[i + 1..], k - 1, runout, f);
        runout.pop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::{parse_cards, parse_exact};
    use crate::plo::best_hand;

    fn hand(s: &str) -> [Card; 5] {
        parse_exact(s).unwrap()
    }

    fn cards(s: &str) -> Vec<Card> {
        parse_cards(s).unwrap()
    }

    #[test]
    fn a_complete_board_is_one_runout_won_outright() {
        let e = exact_equity(&[hand("AsAhKsKh2c"), hand("QdQcJdJc3h")], &cards("Ad8c7h4s2d"), &[], &[]).unwrap();
        assert_eq!(e.runouts, 1);
        assert_eq!(e.shares, vec![vec![1.0, 0.0]]);
    }

    #[test]
    fn a_tie_splits_the_pot() {
        // The same ranks in different suits, on a board with no flush: both make the wheel.
        let e = exact_equity(&[hand("AcKd8h5c2d"), hand("AdKc8s5d2c")], &cards("AhKh9s4c3d"), &[], &[]).unwrap();
        assert_eq!(e.shares, vec![vec![0.5, 0.5]]);
    }

    #[test]
    fn the_river_is_counted_card_by_card() {
        // Turn: hero has the nut flush draw against a set. 52 - 10 - 4 = 38 rivers.
        let hands = [hand("AhKh7c6d2s"), hand("9c9d8s5c3d")];
        let board = cards("9s4h2h5s");
        let e = exact_equity(&hands, &board, &[], &[]).unwrap();
        assert_eq!(e.runouts, 38);
        let mut hero = 0.0;
        for c in (0..52).map(Card::from_index) {
            let mut full = board.clone();
            full.push(c);
            let Ok(full) = <[Card; 5]>::try_from(full) else { continue };
            let (Ok(a), Ok(b)) = (best_hand(&hands[0], &full), best_hand(&hands[1], &full)) else { continue };
            hero += if a > b { 1.0 } else if a == b { 0.5 } else { 0.0 };
        }
        assert!((e.shares[0][0] - hero / 38.0).abs() < 1e-12, "{} vs {}", e.shares[0][0], hero / 38.0);
    }

    #[test]
    fn dead_cards_leave_the_deck() {
        let hands = [hand("AhKh7c6d2s"), hand("9c9d8s5c3d")];
        let board = cards("9s4h2h5s");
        let e = exact_equity(&hands, &board, &cards("3h6h"), &[]).unwrap();
        assert_eq!(e.runouts, 36);
    }

    #[test]
    fn side_pots_are_scored_over_their_own_players() {
        // Hand 0 wins the main pot; hand 2 is only in the side pot, which hand 1 wins.
        // No straight or flush anywhere: trip aces, then kings over queens.
        let hands = [hand("AsAhAd9cTc"), hand("KsKhKd6c7c"), hand("QsQhQd5h6h")];
        let board = cards("Ac8d3hJs2d");
        let e = exact_equity(&hands, &board, &[], &[vec![0, 1, 2], vec![1, 2]]).unwrap();
        assert_eq!(e.shares, vec![vec![1.0, 0.0, 0.0], vec![0.0, 1.0, 0.0]]);
    }

    #[test]
    fn shares_sum_to_one_preflop() {
        let hands = [hand("AsAhKsKh2c"), hand("QdQcJdJc3h"), hand("9s8s7d6d5h")];
        let e = exact_equity(&hands, &[], &[], &[]).unwrap();
        assert_eq!(e.runouts, 435_897); // C(37, 5)
        let sum: f64 = e.shares[0].iter().sum();
        assert!((sum - 1.0).abs() < 1e-12);
    }

    #[test]
    fn bad_requests_are_refused() {
        let a = hand("AsAhKsKh2c");
        assert_eq!(exact_equity(&[a, a], &[], &[], &[]), Err(EquityError::Duplicate(DuplicateCard(a[0]))));
        assert_eq!(exact_equity(&[a], &cards("Qd8c"), &[], &[]), Err(EquityError::BoardSize(2)));
        assert_eq!(exact_equity(&[], &[], &[], &[]), Err(EquityError::HandCount(0)));
        assert_eq!(exact_equity(&[a], &[], &[], &[vec![0, 1]]), Err(EquityError::PotHand(1)));
        assert_eq!(exact_equity(&[a], &[], &[], &[vec![]]), Err(EquityError::EmptyPot));
        let b = hand("QdQcJdJc3h");
        assert_eq!(exact_equity(&[a, b], &[], &[], &[vec![0, 0, 1]]), Err(EquityError::PotRepeat(0)));
    }
}
