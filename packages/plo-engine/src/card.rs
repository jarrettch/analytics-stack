//! Card representation: a single byte, `rank * 4 + suit`.
//!
//! Ranks run 0 (deuce) to 12 (ace); suits are 0..4 in `c d h s` order.

use std::fmt;
use std::str::FromStr;

/// Rank characters, deuce to ace.
pub const RANK_CHARS: &[u8; 13] = b"23456789TJQKA";
pub(crate) const SUIT_CHARS: &[u8; 4] = b"cdhs";

#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Debug)]
pub struct Card(u8);

impl Card {
    /// Builds a card from rank (0..13) and suit (0..4).
    pub const fn new(rank: u8, suit: u8) -> Card {
        assert!(rank < 13 && suit < 4);
        Card(rank * 4 + suit)
    }

    /// Builds a card from its index in a 52-card deck.
    pub const fn from_index(index: u8) -> Card {
        assert!(index < 52);
        Card(index)
    }

    pub const fn index(self) -> u8 {
        self.0
    }

    pub const fn rank(self) -> u8 {
        self.0 >> 2
    }

    pub const fn suit(self) -> u8 {
        self.0 & 3
    }

    /// This card's bit in a 52-bit deck mask.
    pub const fn bit(self) -> u64 {
        1 << self.0
    }
}

/// A card that appears more than once in a deal.
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub struct DuplicateCard(pub Card);

impl fmt::Display for DuplicateCard {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "card {} appears more than once", self.0)
    }
}

impl std::error::Error for DuplicateCard {}

/// Deck mask of `cards`. Repeated cards collapse into one bit; use
/// [`distinct_mask`] when repeats must be caught.
pub fn mask_of(cards: &[Card]) -> u64 {
    cards.iter().fold(0, |m, c| m | c.bit())
}

/// Calls `f` with each of the 2,598,960 five-card hands in a full deck.
pub(crate) fn for_each_five_card_hand(mut f: impl FnMut(&[Card; 5])) {
    let deck: Vec<Card> = (0..52).map(Card::from_index).collect();
    for a in 0..52 {
        for b in a + 1..52 {
            for c in b + 1..52 {
                for d in c + 1..52 {
                    for e in d + 1..52 {
                        f(&[deck[a], deck[b], deck[c], deck[d], deck[e]]);
                    }
                }
            }
        }
    }
}

/// Deck mask of `cards`, or the first card that repeats.
pub fn distinct_mask(cards: &[Card]) -> Result<u64, DuplicateCard> {
    let mut mask = 0u64;
    for &card in cards {
        if mask & card.bit() != 0 {
            return Err(DuplicateCard(card));
        }
        mask |= card.bit();
    }
    Ok(mask)
}

#[derive(Debug, PartialEq, Eq)]
pub struct ParseCardError(String);

impl fmt::Display for ParseCardError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "invalid card {:?}", self.0)
    }
}

impl std::error::Error for ParseCardError {}

impl FromStr for Card {
    type Err = ParseCardError;

    fn from_str(s: &str) -> Result<Card, ParseCardError> {
        let err = || ParseCardError(s.to_string());
        let b = s.as_bytes();
        if b.len() != 2 {
            return Err(err());
        }
        let rank = RANK_CHARS
            .iter()
            .position(|&c| c == b[0].to_ascii_uppercase())
            .ok_or_else(err)?;
        let suit = SUIT_CHARS
            .iter()
            .position(|&c| c == b[1].to_ascii_lowercase())
            .ok_or_else(err)?;
        Ok(Card::new(rank as u8, suit as u8))
    }
}

impl fmt::Display for Card {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}{}",
            RANK_CHARS[self.rank() as usize] as char,
            SUIT_CHARS[self.suit() as usize] as char
        )
    }
}

/// Parses a run of distinct cards like `"AsAhKsQhJd"` or `"As Ah Ks"`.
/// Rejects anything that isn't ASCII rank/suit pairs, and repeated cards.
pub fn parse_cards(s: &str) -> Result<Vec<Card>, ParseCardError> {
    let err = || ParseCardError(s.to_string());
    let compact: Vec<u8> = s.bytes().filter(|b| !b.is_ascii_whitespace()).collect();
    if !compact.is_ascii() || !compact.len().is_multiple_of(2) {
        return Err(err());
    }
    let cards = compact
        .chunks(2)
        .map(|pair| {
            // ASCII was checked above, so each chunk is valid UTF-8.
            std::str::from_utf8(pair).map_err(|_| err())?.parse()
        })
        .collect::<Result<Vec<Card>, _>>()?;
    distinct_mask(&cards).map_err(|_| err())?;
    Ok(cards)
}

/// Parses exactly `N` distinct cards, for fixed-size hands and boards.
pub fn parse_exact<const N: usize>(s: &str) -> Result<[Card; N], ParseCardError> {
    parse_cards(s)?
        .try_into()
        .map_err(|_| ParseCardError(s.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trips_every_card() {
        for i in 0..52 {
            let card = Card::from_index(i);
            assert_eq!(card.to_string().parse::<Card>().unwrap(), card);
        }
    }

    #[test]
    fn parses_runs_and_rejects_junk() {
        let cards = parse_cards("AsAh Kd").unwrap();
        assert_eq!(cards.len(), 3);
        assert_eq!(cards[0], Card::new(12, 3));
        assert!(parse_cards("Ax").is_err());
        assert!(parse_cards("A").is_err());
        assert!(parse_exact::<5>("AsAhKs").is_err());
    }

    #[test]
    fn rejects_non_ascii_without_panicking() {
        assert!(parse_cards("A\u{e9}x").is_err());
        assert!(parse_cards("A\u{2660}").is_err()); // "A♠": even byte length
        assert!(parse_cards("As \u{a0}Kd").is_err()); // non-breaking space
    }

    #[test]
    fn rejects_repeated_cards() {
        assert!(parse_cards("AsAs").is_err());
        assert!(parse_exact::<5>("AsKsQsJsAs").is_err());
        assert_eq!(
            distinct_mask(&parse_cards("AsKd").unwrap()),
            Ok(Card::new(12, 3).bit() | Card::new(11, 1).bit())
        );
    }
}
