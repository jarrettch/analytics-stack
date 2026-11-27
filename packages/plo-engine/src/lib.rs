//! PLO5 engine for the visualize-ev preflop trainer.
//! See `apps/api/specs/plo5_preflop_trainer.md`.

pub mod card;
pub mod eval;
pub mod plo;

pub use card::{Card, DuplicateCard, ParseCardError, distinct_mask, parse_cards, parse_exact};
pub use eval::{Category, HandRank, eval5};
pub use plo::{Board, Hole, best_hand};
