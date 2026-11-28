//! Monte Carlo equity against random opponents (pass 1).
//!
//! Each trial deals five random opponent hands and a five-card board from
//! the 47 cards hero doesn't hold. One deal serves every table size: k-way
//! equity uses the first k−1 opponents. That is 6 showdown evaluations per
//! trial instead of 2+3+4+5+6 = 20. The five columns are correlated with each
//! other, which doesn't bias any of them.
//!
//! A trial pays hero 1 for an outright win, 1/n for an n-way split of the
//! best hand, 0 for a loss. Equity is the mean payout. Standard error is
//! measured from the payouts' sum of squares, not assumed from √(p(1−p)/n),
//! because split payouts make that formula only an upper bound.
//!
//! Reproducible: each hand's random stream is seeded from (run seed, class
//! id), so results don't depend on thread count or scheduling.

use crate::card::{Card, DuplicateCard, distinct_mask};
use crate::eval::HandRank;
use crate::plo::{Board, Hole};

/// Largest table simulated. Six-max.
pub const MAX_PLAYERS: usize = 6;

/// Number of table sizes simulated, 2..=MAX_PLAYERS. Also the number of
/// opponents dealt per trial.
pub const SIZE_COUNT: usize = MAX_PLAYERS - 1;

/// Table sizes simulated, in column order: 2, 3, 4, 5, 6 players.
pub const TABLE_SIZES: [usize; SIZE_COUNT] = {
    let mut sizes = [0; SIZE_COUNT];
    let mut i = 0;
    while i < SIZE_COUNT {
        sizes[i] = i + 2;
        i += 1;
    }
    sizes
};

const CARDS_PER_TRIAL: usize = SIZE_COUNT * 5 + 5;

/// xoshiro256** seeded through splitmix64. Small, fast, and fully specified,
/// so a seed means the same thing on every machine and Rust version.
#[derive(Clone, Debug)]
pub struct Rng([u64; 4]);

fn splitmix64(x: &mut u64) -> u64 {
    *x = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *x;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

impl Rng {
    pub fn new(seed: u64) -> Rng {
        let mut x = seed;
        Rng([splitmix64(&mut x), splitmix64(&mut x), splitmix64(&mut x), splitmix64(&mut x)])
    }

    /// The stream for one hand class in one run.
    pub fn for_class(run_seed: u64, class_id: u32) -> Rng {
        let mut x = class_id as u64;
        Rng::new(run_seed ^ splitmix64(&mut x))
    }

    pub fn next_u64(&mut self) -> u64 {
        let s = &mut self.0;
        let result = s[1].wrapping_mul(5).rotate_left(7).wrapping_mul(9);
        let t = s[1] << 17;
        s[2] ^= s[0];
        s[3] ^= s[1];
        s[1] ^= s[2];
        s[0] ^= s[3];
        s[2] ^= t;
        s[3] = s[3].rotate_left(45);
        result
    }

    /// Uniform in 0..n (multiply-shift; bias below 2⁻⁵⁸ for n ≤ 52).
    pub fn below(&mut self, n: usize) -> usize {
        ((self.next_u64() as u128 * n as u128) >> 64) as usize
    }

    /// Moves a uniform random choice of `n` cards to the front of `cards`
    /// (partial Fisher-Yates). `cards` needn't be reset between calls:
    /// shuffling the front of any arrangement still picks a uniform subset.
    pub fn deal(&mut self, cards: &mut [Card], n: usize) {
        for i in 0..n {
            let j = i + self.below(cards.len() - i);
            cards.swap(i, j);
        }
    }
}

/// Running payout totals for one hand at one table size.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Tally {
    pub trials: u32,
    pub sum: f64,
    pub sum_sq: f64,
}

impl Tally {
    pub fn add(&mut self, payout: f64) {
        self.trials += 1;
        self.sum += payout;
        self.sum_sq += payout * payout;
    }

    /// Combines two independent tallies of the same quantity.
    pub fn merge(&mut self, other: &Tally) {
        self.trials += other.trials;
        self.sum += other.sum;
        self.sum_sq += other.sum_sq;
    }

    pub fn equity(&self) -> f64 {
        self.sum / self.trials as f64
    }

    /// Standard error of `equity`, from the sample variance of payouts.
    pub fn std_error(&self) -> f64 {
        let n = self.trials as f64;
        if n < 2.0 {
            return f64::NAN;
        }
        let mean = self.sum / n;
        let variance = ((self.sum_sq - n * mean * mean) / (n - 1.0)).max(0.0);
        (variance / n).sqrt()
    }
}

/// Pass 1 result for one hand: a tally per table size, in `TABLE_SIZES` order.
///
/// All sizes come from the same deals, so the tallies are correlated with
/// each other. Each is a valid estimate on its own, but the standard error of
/// a difference or blend *across* sizes needs their covariance; don't combine
/// the per-size errors as if they were independent.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct VsRandom {
    pub tallies: [Tally; SIZE_COUNT],
}

impl VsRandom {
    /// The tally for `players` at showdown, or `None` outside 2..=6.
    pub fn at(&self, players: usize) -> Option<&Tally> {
        self.tallies.get(players.checked_sub(2)?)
    }
}

/// Hero's payout at each table size, given hero's hand and the opponents'
/// hands in deal order. Index i is the table with i + 2 players, which
/// faces the first i + 1 opponents.
pub fn payouts(hero: HandRank, opponents: &[HandRank; SIZE_COUNT]) -> [f64; SIZE_COUNT] {
    let mut out = [0.0; SIZE_COUNT];
    let mut ties = 0u32; // opponents so far holding exactly hero's hand
    let mut beaten = false;
    for (i, &opp) in opponents.iter().enumerate() {
        if opp > hero {
            beaten = true;
        } else if opp == hero {
            ties += 1;
        }
        out[i] = if beaten { 0.0 } else { 1.0 / (ties + 1) as f64 };
    }
    out
}

/// Monte Carlo equity of `hero` against random opponents at every table
/// size, `trials` deals, from `rng`. Rejects repeated hero cards.
pub fn vs_random(hero: &[Card; 5], trials: u32, rng: &mut Rng) -> Result<VsRandom, DuplicateCard> {
    let hero_mask = distinct_mask(hero)?;
    let mut deck = [Card::from_index(0); 47];
    let mut n = 0;
    for i in 0..52 {
        let card = Card::from_index(i);
        if hero_mask & card.bit() == 0 {
            deck[n] = card;
            n += 1;
        }
    }
    debug_assert_eq!(n, 47);

    let hero_hole = Hole::new(hero);
    let mut result = VsRandom::default();
    for _ in 0..trials {
        rng.deal(&mut deck, CARDS_PER_TRIAL);
        let hand_at = |at: usize| -> [Card; 5] { deck[at..at + 5].try_into().unwrap() };
        let board = Board::new(&hand_at(SIZE_COUNT * 5));
        let hero_rank = board.best(&hero_hole);
        let mut opp_ranks = [HandRank::WORST; SIZE_COUNT];
        for (k, rank) in opp_ranks.iter_mut().enumerate() {
            *rank = board.best(&Hole::new(&hand_at(k * 5)));
        }
        for (tally, payout) in result.tallies.iter_mut().zip(payouts(hero_rank, &opp_ranks)) {
            tally.add(payout);
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::parse_exact;
    use crate::eval::eval5;

    fn rank(cards: &str) -> HandRank {
        eval5(&parse_exact(cards).unwrap()).unwrap()
    }

    #[test]
    fn payouts_handle_wins_splits_and_losses() {
        let (low, mid, high) = (rank("7c5d4h3s2c"), rank("AcAdKhQsJc"), rank("AsKsQsJsTs"));
        // Hero mid: beats opponent 1, ties opponent 2, ties 3, loses to 4.
        assert_eq!(payouts(mid, &[low, mid, mid, high, low]), [1.0, 0.5, 1.0 / 3.0, 0.0, 0.0]);
        // Hero best: wins at every size.
        assert_eq!(payouts(high, &[low, mid, low, mid, low]), [1.0; 5]);
        // Beaten by the first opponent: loses at every size.
        assert_eq!(payouts(low, &[mid, low, low, low, low]), [0.0; 5]);
    }

    #[test]
    fn tally_equity_and_error() {
        let mut t = Tally::default();
        for p in [1.0, 0.0, 0.5, 0.5] {
            t.add(p);
        }
        assert_eq!(t.equity(), 0.5);
        // Sample variance of [1, 0, .5, .5] is 1/6; SE = sqrt(1/6 / 4).
        assert!((t.std_error() - (1.0f64 / 24.0).sqrt()).abs() < 1e-12);
    }

    #[test]
    fn rng_is_reproducible_and_bounded() {
        let mut a = Rng::for_class(7, 42);
        let mut b = Rng::for_class(7, 42);
        let mut c = Rng::for_class(7, 43);
        let xs: Vec<u64> = (0..8).map(|_| a.next_u64()).collect();
        assert_eq!(xs, (0..8).map(|_| b.next_u64()).collect::<Vec<_>>());
        assert_ne!(xs, (0..8).map(|_| c.next_u64()).collect::<Vec<_>>());
        let mut counts = [0u32; 47];
        for _ in 0..47_000 {
            counts[a.below(47)] += 1;
        }
        assert!(counts.iter().all(|&n| (800..1200).contains(&n)), "{counts:?}");
    }

    // From an independent Python implementation of splitmix64 + xoshiro256**.
    const PINNED_SEED_1: [u64; 4] =
        [0xb3f2_af6d_0fc7_10c5, 0x853b_5596_4736_4cea, 0x92f8_9756_082a_4514, 0x642e_1c7b_c266_a3a7];
    const PINNED_SEED_1_CLASS_12345: u64 = 0x7434_351d_0636_8c07;

    /// Pinned outputs. The seed is part of the dataset's provenance, so the
    /// stream it produces must never change silently. If this fails, the
    /// generator changed: bump the dataset version, then update the values.
    #[test]
    fn rng_stream_is_pinned() {
        let mut rng = Rng::new(1);
        let first: Vec<u64> = (0..4).map(|_| rng.next_u64()).collect();
        assert_eq!(first, PINNED_SEED_1);
        let mut rng = Rng::for_class(1, 12_345);
        assert_eq!(rng.next_u64(), PINNED_SEED_1_CLASS_12345);
    }

    #[test]
    fn rejects_repeated_hero_cards() {
        let a = parse_exact::<4>("AsKsQsJs").unwrap();
        assert!(vs_random(&[a[0], a[0], a[1], a[2], a[3]], 10, &mut Rng::new(1)).is_err());
    }

    #[test]
    fn at_covers_two_to_six_only() {
        let r = VsRandom::default();
        assert!(r.at(1).is_none() && r.at(7).is_none());
        assert!(TABLE_SIZES.iter().all(|&k| r.at(k).is_some()));
        assert_eq!(TABLE_SIZES, [2, 3, 4, 5, 6]);
    }

    #[test]
    fn same_seed_same_result() {
        let hero = parse_exact("AsAhKsKhQd").unwrap();
        let run = |seed| vs_random(&hero, 2_000, &mut Rng::for_class(seed, 0)).unwrap();
        assert_eq!(run(1), run(1));
        assert_ne!(run(1), run(2));
    }

    /// A uniformly random hero is an average player: equity 1/k at a k-way
    /// table. Checks the dealing and payout logic end to end.
    #[test]
    fn random_hero_averages_one_over_players() {
        let mut rng = Rng::new(99);
        let mut totals = [Tally::default(); SIZE_COUNT];
        let mut deck: Vec<Card> = (0..52).map(Card::from_index).collect();
        for _ in 0..4_000 {
            rng.deal(&mut deck, 5);
            let hero: [Card; 5] = deck[..5].try_into().unwrap();
            let r = vs_random(&hero, 100, &mut rng).unwrap();
            for (total, t) in totals.iter_mut().zip(&r.tallies) {
                total.merge(t);
            }
        }
        for (players, t) in TABLE_SIZES.iter().zip(&totals) {
            let expected = 1.0 / *players as f64;
            // 400k trials; per-trial payout variance <= 1/4, so SE <= 0.0008.
            // Hand-to-hand clustering inflates it a little; allow 0.004.
            assert!(
                (t.equity() - expected).abs() < 0.004,
                "{players}-way: {} vs {expected}",
                t.equity()
            );
        }
    }

    #[test]
    fn premium_beats_trash_at_every_size() {
        let run = |hand| vs_random(&parse_exact(hand).unwrap(), 4_000, &mut Rng::new(5)).unwrap();
        let (premium, trash) = (run("AsAhKsKhQd"), run("8s7h3d2c2s"));
        for players in TABLE_SIZES {
            let (p, t) = (premium.at(players).unwrap(), trash.at(players).unwrap());
            let (pe, te) = (p.equity(), t.equity());
            assert!(pe > 1.0 / players as f64 && te < 1.0 / players as f64, "{players}-way: {pe} {te}");
            assert!(pe - te > 4.0 * p.std_error(), "{players}-way: {pe} {te}");
        }
    }
}
