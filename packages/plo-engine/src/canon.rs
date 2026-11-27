//! Suit-isomorphic hand classes.
//!
//! Before the flop no suit is special, so two hole hands that differ only by
//! relabeling suits (`AsAhKsQhJd` and `AdAcKdQcJh`) have identical equity.
//! The 2,598,960 five-card hole hands collapse into 134,459 such classes.
//!
//! **Canonical form.** Sort the cards by rank, high first, and within a rank
//! by suit in `s h d c` order. Of the 24 ways to relabel suits, pick the one
//! whose sorted hand reads earliest; that hand is the class's canonical form.
//! It is a real hand, so its string (`AsAhKsQhJd`) parses and plays like any
//! other. In practice: the first suit to appear is spades, the next hearts,
//! then diamonds, then clubs, with ties between same-rank cards broken so the
//! result reads earliest.
//!
//! Cost: about 230 ns per hand (24 relabel-and-sort passes). Fine for the
//! precompute and for looking up a typed hand; too slow to call on every
//! dealt opponent inside the simulation.

use crate::card::{Card, DuplicateCard, distinct_mask, for_each_five_card_hand};
use std::collections::HashMap;
use std::fmt;

/// Number of suit-isomorphic classes of five-card hole hands.
pub const CLASS_COUNT: usize = 134_459;

/// Number of raw five-card hands, C(52, 5).
pub const RAW_HAND_COUNT: u32 = 2_598_960;

/// All 24 relabelings of the four suits; `perm[old_suit]` is the new suit.
pub(crate) const SUIT_PERMS: [[u8; 4]; 24] = {
    let mut perms = [[0u8; 4]; 24];
    let mut n = 0;
    let mut a = 0;
    while a < 4 {
        let mut b = 0;
        while b < 4 {
            let mut c = 0;
            while c < 4 {
                if a != b && a != c && b != c {
                    // The fourth suit is whichever of 0..4 is left: 0+1+2+3 = 6.
                    let d = 6 - a - b - c;
                    perms[n] = [a as u8, b as u8, c as u8, d as u8];
                    n += 1;
                }
                c += 1;
            }
            b += 1;
        }
        a += 1;
    }
    assert!(n == 24);
    perms
};

/// Position of a card in canonical order: rank high to low, then `s h d c`.
/// Card suits are numbered `c d h s` (0..4), so spades (3) sort first.
const fn order_key(card: Card) -> u8 {
    (12 - card.rank()) * 4 + (3 - card.suit())
}

fn in_canonical_order(mut cards: [Card; 5]) -> [Card; 5] {
    cards.sort_unstable_by_key(|&c| order_key(c));
    cards
}

/// Packs a hand already in canonical order into one integer: five 6-bit
/// order keys. Comparing packed values compares hands in canonical order.
fn pack(ordered: &[Card; 5]) -> u32 {
    ordered.iter().fold(0, |k, &c| k << 6 | order_key(c) as u32)
}

/// Inverse of [`pack`].
fn unpack(key: u32) -> [Card; 5] {
    let mut cards = [Card::from_index(0); 5];
    for (i, card) in cards.iter_mut().enumerate() {
        let order = ((key >> (6 * (4 - i))) & 63) as u8;
        *card = Card::new(12 - order / 4, 3 - order % 4);
    }
    cards
}

fn relabel(cards: &[Card; 5], perm: &[u8; 4]) -> [Card; 5] {
    cards.map(|c| Card::new(c.rank(), perm[c.suit() as usize]))
}

/// Packed key of the canonical form. The cards must be distinct.
fn canonical_key(cards: &[Card; 5]) -> u32 {
    SUIT_PERMS
        .iter()
        .map(|perm| pack(&in_canonical_order(relabel(cards, perm))))
        .min()
        .expect("24 relabelings")
}

/// The canonical form of `cards`' class, in canonical order. Rejects
/// repeated cards, which belong to no class.
pub fn canonicalize(cards: &[Card; 5]) -> Result<[Card; 5], DuplicateCard> {
    distinct_mask(cards)?;
    Ok(unpack(canonical_key(cards)))
}

/// One suit-isomorphic class of hole hands. Only [`Classes`] builds these,
/// so the cards are always a canonical form.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HandClass {
    cards: [Card; 5],
    combos: u32,
}

impl HandClass {
    /// Canonical form, in canonical order.
    pub fn cards(&self) -> &[Card; 5] {
        &self.cards
    }

    /// Raw hands in the class: 24 divided by the number of suit relabelings
    /// that leave the hand unchanged. 4, 6, 12 or 24.
    pub fn combos(&self) -> u32 {
        self.combos
    }
}

impl fmt::Display for HandClass {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.cards.iter().try_for_each(|c| write!(f, "{c}"))
    }
}

/// Every class, numbered 0..134,459 in canonical order (so ids are stable
/// across runs and machines), with a lookup from any raw hand to its id.
///
/// Building enumerates all 2.6M hands (~0.5 s native). The precompute builds
/// it once; the browser should load class ids from the dataset instead.
pub struct Classes {
    list: Vec<HandClass>,
    id_by_key: HashMap<u32, u32>,
}

impl fmt::Debug for Classes {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Classes").field("len", &self.list.len()).finish_non_exhaustive()
    }
}

impl Classes {
    pub fn build() -> Classes {
        let mut combos_by_key: HashMap<u32, u32> = HashMap::with_capacity(CLASS_COUNT);
        for_each_five_card_hand(|hand| {
            *combos_by_key.entry(canonical_key(hand)).or_default() += 1;
        });

        // Sorting the keys, not HashMap order, decides the ids.
        let mut keys: Vec<u32> = combos_by_key.keys().copied().collect();
        keys.sort_unstable();
        let list = keys
            .iter()
            .map(|&key| HandClass { cards: unpack(key), combos: combos_by_key[&key] })
            .collect();
        let id_by_key = keys.iter().enumerate().map(|(id, &key)| (key, id as u32)).collect();
        Classes { list, id_by_key }
    }

    pub fn len(&self) -> usize {
        self.list.len()
    }

    pub fn is_empty(&self) -> bool {
        self.list.is_empty()
    }

    /// The class with this id, or `None` past the end.
    pub fn get(&self, id: u32) -> Option<&HandClass> {
        self.list.get(id as usize)
    }

    pub fn iter(&self) -> impl Iterator<Item = &HandClass> {
        self.list.iter()
    }

    /// The id of the class `cards` belongs to. Rejects repeated cards.
    pub fn id_of(&self, cards: &[Card; 5]) -> Result<u32, DuplicateCard> {
        distinct_mask(cards)?;
        Ok(self.id_by_key[&canonical_key(cards)])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::{mask_of, parse_exact};
    use std::sync::OnceLock;

    fn classes() -> &'static Classes {
        static CLASSES: OnceLock<Classes> = OnceLock::new();
        CLASSES.get_or_init(Classes::build)
    }

    fn class(id: u32) -> &'static HandClass {
        classes().get(id).unwrap()
    }

    fn canon_str(hand: &str) -> String {
        let cards = canonicalize(&parse_exact(hand).unwrap()).unwrap();
        cards.iter().map(|c| c.to_string()).collect()
    }

    /// How many of the 24 relabelings leave `cards` unchanged as a set.
    fn stabilizer(cards: &[Card; 5]) -> u32 {
        let m = mask_of(cards);
        SUIT_PERMS.iter().filter(|p| mask_of(&relabel(cards, p)) == m).count() as u32
    }

    #[test]
    fn class_count_matches_burnside() {
        // Burnside's lemma: classes = average over the 24 relabelings of the
        // number of hands each one leaves unchanged. Independent of
        // `canonicalize`.
        let mut fixed_total = 0u64;
        for_each_five_card_hand(|hand| fixed_total += stabilizer(hand) as u64);
        assert_eq!(fixed_total % 24, 0);
        assert_eq!(fixed_total / 24, CLASS_COUNT as u64);
        assert_eq!(classes().len(), CLASS_COUNT);
    }

    #[test]
    fn combos_sum_to_every_raw_hand() {
        let total: u32 = classes().iter().map(HandClass::combos).sum();
        assert_eq!(total, RAW_HAND_COUNT);
    }

    /// Each class's combo count must equal its true orbit size, 24 divided by
    /// its stabilizer, computed here without canonicalizing anything. Together
    /// with `every_raw_hand_round_trips_to_its_class` this proves no class is
    /// split: if relabelings of one hand landed in two classes, each would
    /// hold fewer hands than its orbit size. Keep both tests.
    #[test]
    fn combos_match_each_class_symmetry() {
        for class in classes().iter() {
            assert_eq!(class.combos(), 24 / stabilizer(class.cards()), "{class}");
        }
    }

    /// Every raw hand lands in a class it really is a relabeling of, and each
    /// class is hit exactly its combo count of times. (The count check alone
    /// is circular, since `build` counted the same way; see
    /// `combos_match_each_class_symmetry` for the independent half.)
    #[test]
    fn every_raw_hand_round_trips_to_its_class() {
        let classes = classes();
        let mut seen = vec![0u32; classes.len()];
        for_each_five_card_hand(|hand| {
            let id = classes.id_of(hand).unwrap();
            let target = mask_of(class(id).cards());
            assert!(SUIT_PERMS.iter().any(|p| mask_of(&relabel(hand, p)) == target), "{hand:?}");
            seen[id as usize] += 1;
        });
        for (id, &n) in seen.iter().enumerate() {
            assert_eq!(n, class(id as u32).combos(), "class {id}");
        }
    }

    #[test]
    fn canonical_form_is_stable_and_ids_are_in_order() {
        let classes = classes();
        for (id, class) in classes.iter().enumerate() {
            assert_eq!(&canonicalize(class.cards()).unwrap(), class.cards(), "{class}");
            assert_eq!(classes.id_of(class.cards()), Ok(id as u32));
        }
        assert_eq!(class(0).to_string(), "AsAhAdAcKs");
        // Last in order: the lowest possible top card, then everything below it.
        assert_eq!(class(CLASS_COUNT as u32 - 1).to_string(), "3s2s2h2d2c");
        assert!(classes.get(CLASS_COUNT as u32).is_none());
    }

    #[test]
    fn canonical_strings() {
        assert_eq!(canon_str("AsAhKsQhJd"), "AsAhKsQhJd");
        assert_eq!(canon_str("AdAcKdQcJh"), "AsAhKsQhJd");
        assert_eq!(canon_str("JdQhKsAhAs"), "AsAhKsQhJd");
        // Double-suited, aces of the two suits: same class either way round.
        assert_eq!(canon_str("AhAdKhQd2c"), canon_str("AcAsKsQc2h"));
        // Monotone run.
        assert_eq!(canon_str("9c8c7c6c5c"), "9s8s7s6s5s");
    }

    #[test]
    fn combo_counts_for_known_shapes() {
        let combos = |hand: &str| {
            let id = classes().id_of(&parse_exact(hand).unwrap()).unwrap();
            class(id).combos()
        };
        assert_eq!(combos("AsAhAdAcKs"), 4); // the king's suit is the only choice
        assert_eq!(combos("AsKsQsJsTs"), 4); // monotone: pick the suit
        assert_eq!(combos("AsKhQdJcTs"), 24); // nothing to swap
        assert_eq!(combos("AsAhKsKhQd"), 12); // swapping spades and hearts keeps it
    }

    #[test]
    fn rejects_repeated_cards() {
        let a = parse_exact::<4>("AsKsQsJs").unwrap();
        let repeated = [a[0], a[0], a[1], a[2], a[3]];
        assert!(canonicalize(&repeated).is_err());
        assert!(classes().id_of(&repeated).is_err());
    }
}
