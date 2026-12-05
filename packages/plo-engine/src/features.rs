//! Hand-shape features for filtering and explaining rankings: how a hand's
//! cards relate to each other, not how it does at showdown. Definitions are
//! in the spec's Dataset schema.

use crate::card::Card;

const ACE: u8 = 12;

/// Every suit pattern a five-card hand can have, in the order the dataset's
/// web files number them.
pub const SUIT_PATTERNS: [&str; 6] = ["2111", "221", "311", "32", "41", "5"];

/// Bits of [`Features::flags`].
pub const FLAG_DOUBLE_SUITED: u8 = 1;
pub const FLAG_NUT_SUIT: u8 = 2;
pub const FLAG_TRIPS: u8 = 4;

/// Rank bits (bit r = rank r) of each five-rank straight window, wheel first.
const WINDOWS: [u16; 10] = {
    let mut w = [0u16; 10];
    w[0] = 0b1111 | 1 << ACE; // A-2-3-4-5
    let mut low = 0;
    while low < 9 {
        w[low + 1] = 0b11111 << low;
        low += 1;
    }
    w
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Features {
    /// Cards per suit, largest first, e.g. `[2, 2, 1, 0]`.
    pub suit_counts: [u8; 4],
    /// Two suits with at least two cards each.
    pub double_suited: bool,
    /// Holds the ace of a suit it holds another card of.
    pub nut_suit: bool,
    /// Most distinct ranks inside one five-rank straight window (1–5).
    pub connected_count: u8,
    /// Highest rank, 0 (deuce) to 12 (ace).
    pub top_rank: u8,
    /// Highest rank held two or more times.
    pub pair_rank: Option<u8>,
    /// Some rank held three or more times.
    pub has_trips: bool,
    /// Cards that share no suit and no rank with another card, and no
    /// straight window with another card's rank.
    pub danglers: u8,
}

impl Features {
    pub fn of(cards: &[Card; 5]) -> Features {
        let (mut by_suit, mut by_rank, mut rank_bits) = ([0u8; 4], [0u8; 13], 0u16);
        for c in cards {
            by_suit[c.suit() as usize] += 1;
            by_rank[c.rank() as usize] += 1;
            rank_bits |= 1 << c.rank();
        }
        let mut suit_counts = by_suit;
        suit_counts.sort_unstable_by(|a, b| b.cmp(a));

        let shares_window = |a: u8, b: u8| WINDOWS.iter().any(|w| w >> a & 1 == 1 && w >> b & 1 == 1);
        let danglers = cards
            .iter()
            .filter(|c| {
                by_suit[c.suit() as usize] == 1
                    && by_rank[c.rank() as usize] == 1
                    && !cards.iter().any(|d| d.rank() != c.rank() && shares_window(c.rank(), d.rank()))
            })
            .count() as u8;

        Features {
            suit_counts,
            double_suited: suit_counts[1] >= 2,
            nut_suit: cards.iter().any(|c| c.rank() == ACE && by_suit[c.suit() as usize] >= 2),
            connected_count: WINDOWS.iter().map(|w| (w & rank_bits).count_ones() as u8).max().unwrap_or(0),
            top_rank: cards.iter().map(|c| c.rank()).max().unwrap_or(0),
            pair_rank: (0..13u8).rev().find(|&r| by_rank[r as usize] >= 2),
            has_trips: by_rank.iter().any(|&n| n >= 3),
            danglers,
        }
    }

    /// Suit counts as a short string, e.g. `"221"`.
    pub fn suit_pattern(&self) -> String {
        self.suit_counts.iter().filter(|&&n| n > 0).map(|n| char::from(b'0' + n)).collect()
    }

    /// Position of [`Features::suit_pattern`] in [`SUIT_PATTERNS`].
    pub fn suit_pattern_index(&self) -> u8 {
        let pattern = self.suit_pattern();
        SUIT_PATTERNS.iter().position(|&p| p == pattern).expect("five cards make a listed pattern") as u8
    }

    /// The boolean features packed as [`FLAG_DOUBLE_SUITED`] | [`FLAG_NUT_SUIT`] | [`FLAG_TRIPS`].
    pub fn flags(&self) -> u8 {
        let bit = |on: bool, flag: u8| if on { flag } else { 0 };
        bit(self.double_suited, FLAG_DOUBLE_SUITED) | bit(self.nut_suit, FLAG_NUT_SUIT) | bit(self.has_trips, FLAG_TRIPS)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::parse_exact;
    use crate::test_util::classes;

    fn f(hand: &str) -> Features {
        Features::of(&parse_exact(hand).unwrap())
    }

    #[test]
    fn double_suited_rundown() {
        let x = f("JsTh9s8h7d");
        assert_eq!(x.suit_pattern(), "221");
        assert!(x.double_suited && !x.nut_suit);
        assert_eq!((x.connected_count, x.top_rank, x.pair_rank, x.danglers), (5, 9, None, 0));
    }

    #[test]
    fn aces_with_nut_suit() {
        let x = f("AsAhKsQhJd");
        assert!(x.double_suited && x.nut_suit && !x.has_trips);
        assert_eq!(x.flags(), FLAG_DOUBLE_SUITED | FLAG_NUT_SUIT);
        assert_eq!(x.pair_rank, Some(ACE));
        // A, K, Q, J in the T-A window.
        assert_eq!(x.connected_count, 4);
        assert_eq!(x.danglers, 0);
    }

    #[test]
    fn suited_ace_without_a_partner_isnt_nut_suit() {
        assert!(!f("AsKhQdJc9h").nut_suit);
        assert!(f("AsKhQdJc9s").nut_suit);
    }

    #[test]
    fn wheel_window_connects_ace_and_deuce() {
        let x = f("As5h4d3c2h");
        assert_eq!(x.connected_count, 5);
        assert_eq!(x.danglers, 0);
    }

    #[test]
    fn a_card_with_no_suit_rank_or_window_partner_dangles() {
        // Kd: no diamond partner, no pair, and 2–5 are all more than a window away.
        let x = f("Kd5s4h3s2h");
        assert_eq!(x.danglers, 1);
        assert_eq!(x.suit_pattern(), "221");
        // Two cards a window apart (9, K) still work together.
        assert_eq!(f("Kd9s5h3s2h").danglers, 0);
    }

    #[test]
    fn trips_and_quads() {
        let x = f("AsAhAdKsQh");
        assert!(x.has_trips);
        assert_eq!(x.pair_rank, Some(ACE));
        assert_eq!(f("AsAhAdAcKs").suit_pattern(), "2111");
    }

    /// Suit counts and features depend only on the class, not the relabeling.
    #[test]
    fn every_class_has_a_valid_pattern() {
        for class in classes().iter() {
            let x = Features::of(class.cards());
            assert_eq!(SUIT_PATTERNS[x.suit_pattern_index() as usize], x.suit_pattern(), "{class}");
            assert_eq!(x.double_suited, matches!(x.suit_pattern().as_str(), "221" | "32"), "{class}");
            assert!((1..=5).contains(&x.connected_count) && x.danglers <= 5, "{class}");
        }
    }
}
