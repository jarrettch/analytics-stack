//! PLO5 engine for the visualize-ev preflop trainer.
//! See `apps/api/specs/plo5_preflop_trainer.md`.

pub mod canon;
pub mod card;
pub mod eval;
pub mod exact;
pub mod features;
pub mod meta;
pub mod nuts;
pub mod plo;
pub mod range;
pub mod sim;

pub use canon::{CLASS_COUNT, Classes, HandClass, RAW_HAND_COUNT, canonicalize};
pub use card::{
    Card, DuplicateCard, ParseCardError, distinct_mask, mask_of, parse_cards, parse_exact,
};
pub use eval::{Category, HandRank, eval5};
pub use exact::{EquityError, Exact, exact_equity};
pub use features::Features;
pub use nuts::nut_rank;
pub use plo::{Board, Hole, best_hand};

#[cfg(test)]
pub(crate) mod test_util {
    use crate::canon::{CLASS_COUNT, Classes};
    use std::sync::OnceLock;

    /// Shared by every test module: building takes about half a second.
    pub(crate) fn classes() -> &'static Classes {
        static CLASSES: OnceLock<Classes> = OnceLock::new();
        CLASSES.get_or_init(Classes::build)
    }

    /// Every class id in id order (aces first): a stand-in ranking for tests.
    pub(crate) fn id_order() -> Vec<u32> {
        (0..CLASS_COUNT as u32).collect()
    }
}
