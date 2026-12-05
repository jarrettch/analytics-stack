//! Opponent ranges: the top X% of hands by a ranking, dealt as real cards.
//!
//! A range is a list of hand classes. Sampling picks a class with probability
//! proportional to its combo count, then one of the 24 suit relabelings
//! uniformly. Each raw hand in a class is reached by the same number of
//! relabelings (the class's symmetry count), so the result is uniform over
//! every raw hand in the range. No canonicalizing happens while dealing.
//!
//! Card removal is handled by the caller, which rejects any deal where two
//! hands (or hero) share a card.
//!
//! [`Ranking`] reads the order ranges are cut from out of a pass-1 CSV.

use crate::canon::{CLASS_COUNT, Classes, RAW_HAND_COUNT, SUIT_PERMS, relabel};
use crate::card::Card;
use crate::sim::Rng;

/// Every hand class, best first, by one equity column of a pass-1 CSV.
pub struct Ranking {
    /// Class ids, best first; ties broken by id.
    pub order: Vec<u32>,
    /// `scores[i]` is the column's value for `order[i]`.
    pub scores: Vec<f64>,
}

impl Ranking {
    /// Reads `column` from a pass-1 CSV. The file must list every class
    /// exactly once, with each row's hand string matching its id and an
    /// equity in [0, 1]; anything else is an error, since a ranking that
    /// silently drops or repeats classes would build wrong ranges.
    pub fn from_csv(text: &str, column: &str, classes: &Classes) -> Result<Ranking, String> {
        let mut lines = text.lines();
        let header: Vec<&str> = lines.next().ok_or("ranking file is empty")?.split(',').collect();
        let find = |name: &str| header.iter().position(|&h| h == name).ok_or(format!("ranking file has no {name} column"));
        let (id_col, hand_col, score_col) = (find("id")?, find("hand")?, find(column)?);

        let mut score_by_id: Vec<Option<f64>> = vec![None; CLASS_COUNT];
        for (i, line) in lines.enumerate() {
            let row = i + 2;
            let fields: Vec<&str> = line.split(',').collect();
            let field = |col: usize| fields.get(col).copied().ok_or(format!("line {row}: too few fields"));
            let id: u32 = field(id_col)?.parse().map_err(|e| format!("line {row}: id: {e}"))?;
            let class = classes.get(id).ok_or(format!("line {row}: no class {id}"))?;
            if field(hand_col)? != class.to_string() {
                return Err(format!("line {row}: class {id} is {class}, file says {}", field(hand_col)?));
            }
            let score: f64 = field(score_col)?.parse().map_err(|e| format!("line {row}: {column}: {e}"))?;
            if !(0.0..=1.0).contains(&score) {
                return Err(format!("line {row}: {column} = {score}, outside [0, 1]"));
            }
            let slot = &mut score_by_id[id as usize];
            if slot.is_some() {
                return Err(format!("line {row}: class {id} listed twice"));
            }
            *slot = Some(score);
        }
        let mut rows = Vec::with_capacity(CLASS_COUNT);
        for (id, score) in score_by_id.into_iter().enumerate() {
            rows.push((id as u32, score.ok_or(format!("ranking file is missing class {id}"))?));
        }
        rows.sort_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(&b.0)));
        Ok(Ranking { order: rows.iter().map(|r| r.0).collect(), scores: rows.iter().map(|r| r.1).collect() })
    }

    /// The score of the last class in `range` when it was cut from this
    /// ranking: the cutoff that defines it.
    pub fn cutoff(&self, range: &Range) -> f64 {
        self.scores[range.len() - 1]
    }
}

pub struct Range {
    /// Canonical form of each class in the range.
    hands: Vec<[Card; 5]>,
    /// `cumulative[i]` = combos in classes 0..=i.
    cumulative: Vec<u32>,
}

impl Range {
    /// The best classes in `order` (class ids, best first) until they cover
    /// `fraction` of all 2,598,960 raw hands. The class that crosses the line
    /// is included, so the range covers at least `fraction`.
    ///
    /// Panics if `fraction` isn't in (0, 1], `order` is empty, or `order`
    /// names an id that `classes` doesn't have. Outside input should go
    /// through [`Ranking::from_csv`], which rules those out.
    pub fn top(classes: &Classes, order: &[u32], fraction: f64) -> Range {
        assert!(fraction > 0.0 && fraction <= 1.0, "fraction {fraction}");
        assert!(!order.is_empty(), "empty ranking");
        let target = (fraction * RAW_HAND_COUNT as f64).ceil() as u32;
        let (mut hands, mut cumulative, mut total) = (Vec::new(), Vec::new(), 0u32);
        for &id in order {
            if total >= target {
                break;
            }
            let class = classes.get(id).expect("class id in range");
            total += class.combos();
            hands.push(*class.cards());
            cumulative.push(total);
        }
        Range { hands, cumulative }
    }

    /// Raw hands in the range.
    pub fn combos(&self) -> u32 {
        self.cumulative.last().copied().unwrap_or(0)
    }

    /// Classes in the range.
    pub fn len(&self) -> usize {
        self.hands.len()
    }

    pub fn is_empty(&self) -> bool {
        self.hands.is_empty()
    }

    /// A uniform random raw hand from the range.
    pub fn sample(&self, rng: &mut Rng) -> [Card; 5] {
        let u = rng.below(self.combos() as usize) as u32;
        let i = self.cumulative.partition_point(|&c| c <= u);
        relabel(&self.hands[i], &SUIT_PERMS[rng.below(24)])
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::canon::CLASS_COUNT;
    use crate::test_util::{classes, id_order};
    use std::collections::HashMap;

    /// A pass-1-shaped CSV with a made-up score per class.
    fn ranking_csv(edit: impl Fn(u32, &mut String)) -> String {
        let mut csv = String::from("id,hand,combos,eq_4w_r100\n");
        for (id, class) in classes().iter().enumerate() {
            let mut row = format!("{id},{class},{},{:.6}", class.combos(), (id % 1000) as f64 / 1000.0);
            edit(id as u32, &mut row);
            csv.push_str(&row);
            csv.push('\n');
        }
        csv
    }

    #[test]
    fn ranking_reads_a_valid_file_best_first() {
        let r = Ranking::from_csv(&ranking_csv(|_, _| {}), "eq_4w_r100", classes()).unwrap();
        assert_eq!(r.order.len(), CLASS_COUNT);
        assert!(r.scores.windows(2).all(|w| w[0] >= w[1]));
        // Score 0.999 first; among equal scores, lower id first.
        assert_eq!(&r.order[..2], &[999, 1999]);
        let top = Range::top(classes(), &r.order, 0.05);
        assert_eq!(r.cutoff(&top), r.scores[top.len() - 1]);
    }

    #[test]
    fn ranking_rejects_bad_files() {
        let bad = |edit: &dyn Fn(u32, &mut String)| Ranking::from_csv(&ranking_csv(edit), "eq_4w_r100", classes()).is_err();
        // Every row claims id 0.
        assert!(bad(&|_, row| *row = "0,AsAhAdAcKs,4,0.5".to_string()));
        // An id past the last class.
        assert!(bad(&|id, row| if id == 7 { *row = format!("{CLASS_COUNT},AsAhAdAcKs,4,0.5") }));
        // Hand string doesn't match the id.
        assert!(bad(&|id, row| if id == 7 { *row = row.replacen(&classes().get(7).unwrap().to_string(), "AsAhAdAcKs", 1) }));
        // Equity not a finite probability.
        assert!(bad(&|id, row| if id == 7 { *row = format!("7,{},0,NaN", classes().get(7).unwrap()) }));
        assert!(bad(&|id, row| if id == 7 { *row = format!("7,{},0,1.5", classes().get(7).unwrap()) }));
        // A class left out.
        assert!(bad(&|id, row| if id == 7 { row.clear() }));
        // Wrong column name.
        assert!(Ranking::from_csv(&ranking_csv(|_, _| {}), "eq_9w_r100", classes()).is_err());
    }

    #[test]
    fn full_range_covers_every_hand() {
        let r = Range::top(classes(), &id_order(), 1.0);
        assert_eq!(r.len(), CLASS_COUNT);
        assert_eq!(r.combos(), RAW_HAND_COUNT);
    }

    #[test]
    fn top_fraction_stops_at_the_first_class_past_the_line() {
        let r = Range::top(classes(), &id_order(), 0.05);
        let target = (0.05 * RAW_HAND_COUNT as f64).ceil() as u32;
        assert!(r.combos() >= target);
        assert!(r.cumulative[r.len() - 2] < target);
    }

    /// Every raw hand in a small range turns up about equally often: picking
    /// classes by combos and suits uniformly is uniform over raw hands.
    #[test]
    fn samples_are_uniform_over_raw_hands() {
        // The first 40 classes in id order: aces-heavy, a mix of symmetries.
        let order = id_order();
        let r = Range::top(classes(), &order[..40], 1.0);
        let combos = r.combos() as usize;
        let mut rng = Rng::new(3);
        let mut counts: HashMap<u64, u32> = HashMap::new();
        let draws = combos * 200;
        for _ in 0..draws {
            let hand = r.sample(&mut rng);
            let id = classes().id_of(&hand).unwrap();
            assert!(id < 40, "sampled outside the range: {hand:?}");
            *counts.entry(crate::card::mask_of(&hand)).or_default() += 1;
        }
        assert_eq!(counts.len(), combos, "every raw hand reachable");
        // 200 expected each; 5 standard deviations is about ±71.
        assert!(counts.values().all(|&n| (130..270).contains(&n)), "{:?}", counts.values().min());
    }
}
