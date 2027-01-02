//! Monte Carlo equity against random opponents (pass 1), plus how often hero
//! makes the nuts.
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

use crate::card::{Card, DuplicateCard, distinct_mask, mask_of};
use crate::eval::HandRank;
use crate::nuts::nut_rank;
use crate::plo::{Board, Hole};
use crate::range::Range;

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

    /// The stream for one hand class in one run (pass 1). Same as
    /// `for_scenario(run_seed, class_id, 0)`.
    pub fn for_class(run_seed: u64, class_id: u32) -> Rng {
        Rng::for_scenario(run_seed, class_id, 0)
    }

    /// The stream for one hand class in one scenario of a run. Scenario 0 is
    /// pass 1; each pass-2 range column gets its own nonzero number, so its
    /// deals don't depend on which other columns ran.
    pub fn for_scenario(run_seed: u64, class_id: u32, scenario: u32) -> Rng {
        let mut x = (scenario as u64) << 32 | class_id as u64;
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
///
/// `nut_hits` counts the deals where hero's hand equals the board's nuts
/// ([`nut_rank`]). The boards are uniform over the 47 cards hero doesn't
/// hold, because random opponents remove cards evenly, so this is the spec's
/// `nut_freq` for the hand.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct VsRandom {
    pub tallies: [Tally; SIZE_COUNT],
    pub nut_hits: u32,
}

impl VsRandom {
    /// Share of deals where hero made the nuts. NaN with no trials.
    pub fn nut_freq(&self) -> f64 {
        self.nut_hits as f64 / self.tallies[0].trials as f64
    }

    /// The tally for `players` at showdown, or `None` outside 2..=6.
    pub fn at(&self, players: usize) -> Option<&Tally> {
        tally_at(&self.tallies, players)
    }
}

/// The tally for `players` in a per-size array, or `None` outside 2..=6.
fn tally_at(tallies: &[Tally; SIZE_COUNT], players: usize) -> Option<&Tally> {
    tallies.get(players.checked_sub(2)?)
}

/// Hero's share of the pot at showdown: 0 if any opponent's hand beats
/// hero's, otherwise split evenly with every opponent holding the same hand.
/// Stops at the first opponent who beats hero, so a lazy iterator skips the
/// remaining evaluations.
pub fn showdown_share(hero: HandRank, opponents: impl IntoIterator<Item = HandRank>) -> f64 {
    let mut ties = 0u32;
    for opp in opponents {
        if opp > hero {
            return 0.0;
        }
        ties += (opp == hero) as u32;
    }
    1.0 / (ties + 1) as f64
}

/// Hero's payout at each table size, given hero's hand and the opponents'
/// hands in deal order. Index i is the table with i + 2 players, which
/// faces the first i + 1 opponents.
pub fn payouts(hero: HandRank, opponents: &[HandRank; SIZE_COUNT]) -> [f64; SIZE_COUNT] {
    std::array::from_fn(|i| showdown_share(hero, opponents[..=i].iter().copied()))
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
        let board_cards = hand_at(SIZE_COUNT * 5);
        let board = Board::new(&board_cards);
        let hero_rank = board.best(&hero_hole);
        if hero_rank == nut_rank(&board_cards) {
            result.nut_hits += 1;
        }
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

/// Pass 2 result for one hand against one range: a tally per table size,
/// plus how many deals were tried at each size (accepted or not).
///
/// Unlike pass 1, each size has its own deals, so these tallies are
/// independent of each other.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct VsRange {
    pub tallies: [Tally; SIZE_COUNT],
    pub attempts: [u64; SIZE_COUNT],
}

impl VsRange {
    /// The tally for `players` at showdown, or `None` outside 2..=6.
    pub fn at(&self, players: usize) -> Option<&Tally> {
        tally_at(&self.tallies, players)
    }
}

/// How pass 2 deals opponents their range hands.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Dealing {
    /// Draw every opponent's hand from the range; if any card collides with
    /// hero's or another opponent's, throw the whole deal out. Every
    /// compatible combination of hands gets equal weight, which is what a
    /// real deal filtered by everyone's range gives. Exact, but the share of
    /// deals that survive collapses as players are added (under 0.1% at
    /// 6-way even for r90), so it's only usable at small tables.
    Exact,
    /// Deal opponents one at a time, each redrawing only its own hand until
    /// it fits the cards already out. Always fast, and exact against random
    /// hands, but it ignores how later opponents' hands constrain earlier
    /// ones. Measured against `Exact` at 4-way: within ±0.7 points for r30,
    /// up to +2.2 points for r5. See the spec's pass-2 section.
    Sequential,
}

/// Settings for one pass-2 range column.
#[derive(Clone, Copy, Debug)]
pub struct RangeRun {
    /// Accepted deals wanted at each table size.
    pub trials: u32,
    /// Give up on a size after this many tries. Only matters when hero's
    /// cards leave the range almost nothing to deal (hero holding the aces a
    /// tight range needs); the tally's count then records how many landed.
    pub max_attempts: u64,
    /// Largest table simulated; bigger sizes are left empty (0 trials).
    pub max_players: usize,
    pub dealing: Dealing,
}

/// In `Sequential` dealing, give up on a deal when one opponent's hand can't
/// be fitted in this many draws.
const MAX_DRAWS_PER_OPPONENT: u32 = 10_000;

/// Monte Carlo equity of `hero` against opponents who all hold hands from
/// `range`, at each table size from 2 to `run.max_players`. Rejects repeated
/// hero cards. The board is dealt from the cards left after the opponents'.
///
/// **Why each size gets its own deals.** Pass 1 reuses one deal for every
/// size because random opponents remove cards evenly. Range opponents don't:
/// a tight range holds extra aces, so a board dealt around five such hands
/// has fewer aces than a heads-up board should. Sharing it would bias the
/// small-table columns.
pub fn vs_range(hero: &[Card; 5], range: &Range, run: &RangeRun, rng: &mut Rng) -> Result<VsRange, DuplicateCard> {
    let hero_mask = distinct_mask(hero)?;
    let hero_hole = Hole::new(hero);
    let mut result = VsRange::default();
    let mut opponents = [[Card::from_index(0); 5]; SIZE_COUNT];
    let sizes = run.max_players.clamp(1, MAX_PLAYERS) - 1;
    for (size, (tally, attempts)) in result.tallies.iter_mut().zip(&mut result.attempts).take(sizes).enumerate() {
        let opponents = &mut opponents[..size + 1];
        while tally.trials < run.trials && *attempts < run.max_attempts {
            *attempts += 1;
            let Some(mut dead) = deal_opponents(opponents, range, hero_mask, run.dealing, rng) else {
                continue;
            };
            let mut board = [Card::from_index(0); 5];
            for card in &mut board {
                *card = loop {
                    let c = Card::from_index(rng.below(52) as u8);
                    if dead & c.bit() == 0 {
                        break c;
                    }
                };
                dead |= card.bit();
            }
            let board = Board::new(&board);
            let hero_rank = board.best(&hero_hole);
            tally.add(showdown_share(hero_rank, opponents.iter().map(|hand| board.best(&Hole::new(hand)))));
        }
    }
    Ok(result)
}

/// Fills `opponents` from `range` around the `dead` cards. Returns the new
/// dead mask, or `None` if the deal is thrown out.
fn deal_opponents(
    opponents: &mut [[Card; 5]],
    range: &Range,
    mut dead: u64,
    dealing: Dealing,
    rng: &mut Rng,
) -> Option<u64> {
    for hand in opponents.iter_mut() {
        let mut draws = 0;
        loop {
            *hand = range.sample(rng);
            let mask = mask_of(hand);
            if mask & dead == 0 {
                dead |= mask;
                break;
            }
            draws += 1;
            if dealing == Dealing::Exact || draws >= MAX_DRAWS_PER_OPPONENT {
                return None;
            }
        }
    }
    Some(dead)
}

/// Hero's equity in a hand reviewed after the fact, when some opponents'
/// cards weren't shown: the known hands, plus `ranged` opponents dealt from
/// `range`, on a partial board.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Spot {
    /// One tally per known hand, in the order given (hero first, by convention).
    pub known: Vec<Tally>,
    /// The ranged opponents' combined share.
    pub ranged: Tally,
    /// Deals tried, including ones thrown out because a range hand couldn't fit.
    pub attempts: u64,
}

/// Most ranged opponents in one spot: the table sizes pass 2 was checked at.
pub const MAX_RANGED: usize = MAX_PLAYERS - 1;

/// Monte Carlo equity of `known` hands against `ranged` opponents holding
/// hands from `range`, on `board` (0, 3, 4 or 5 cards) with `dead` cards out.
/// Opponents are dealt one at a time around every card already out
/// ([`Dealing::Sequential`]), then the board is completed. Stops after
/// `trials` deals or `20 * trials` attempts.
pub fn vs_range_spot(
    known: &[[Card; 5]],
    board: &[Card],
    dead: &[Card],
    range: &Range,
    ranged: usize,
    trials: u32,
    rng: &mut Rng,
) -> Result<Spot, crate::exact::EquityError> {
    use crate::exact::EquityError;
    if known.is_empty() {
        return Err(EquityError::HandCount(0));
    }
    if known.len() + ranged > crate::exact::MAX_HANDS {
        return Err(EquityError::HandCount(known.len() + ranged));
    }
    if ranged == 0 || ranged > MAX_RANGED {
        return Err(EquityError::RangedCount(ranged));
    }
    if !matches!(board.len(), 0 | 3 | 4 | 5) {
        return Err(EquityError::BoardSize(board.len()));
    }
    let all: Vec<Card> = known.iter().flatten().chain(board).chain(dead).copied().collect();
    let out = distinct_mask(&all).map_err(EquityError::Duplicate)?;
    // Short of this, the loop completing the board would never find a card.
    if 52 - all.len() < 5 * ranged + (5 - board.len()) {
        return Err(EquityError::DeckShort);
    }
    let holes: Vec<Hole> = known.iter().map(Hole::new).collect();
    let mut spot = Spot { known: vec![Tally::default(); known.len()], ..Spot::default() };
    let mut opponents = vec![[Card::from_index(0); 5]; ranged];
    let mut cards = [Card::from_index(0); 5];
    cards[..board.len()].copy_from_slice(board);
    while spot.ranged.trials < trials && spot.attempts < 20 * trials as u64 {
        spot.attempts += 1;
        let Some(mut taken) = deal_opponents(&mut opponents, range, out, Dealing::Sequential, rng) else {
            continue;
        };
        for card in &mut cards[board.len()..] {
            *card = loop {
                let c = Card::from_index(rng.below(52) as u8);
                if taken & c.bit() == 0 {
                    break c;
                }
            };
            taken |= card.bit();
        }
        let made = Board::new(&cards);
        let mine: Vec<HandRank> = holes.iter().map(|h| made.best(h)).collect();
        let theirs: Vec<HandRank> = opponents.iter().map(|h| made.best(&Hole::new(h))).collect();
        let best = mine.iter().chain(&theirs).copied().max().expect("at least one hand");
        let winners = mine.iter().chain(&theirs).filter(|&&r| r == best).count() as f64;
        for (tally, &rank) in spot.known.iter_mut().zip(&mine) {
            tally.add(if rank == best { 1.0 / winners } else { 0.0 });
        }
        spot.ranged.add(theirs.iter().filter(|&&r| r == best).count() as f64 / winners);
    }
    Ok(spot)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::card::parse_exact;
    use crate::eval::eval5;
    use crate::test_util::{classes, id_order};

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

    fn run(trials: u32, max_attempts: u64, max_players: usize, dealing: Dealing) -> RangeRun {
        RangeRun { trials, max_attempts, max_players, dealing }
    }

    /// Both dealings are exact against random hands, so against the full
    /// range each must agree with pass 1.
    #[test]
    fn full_range_matches_vs_random() {
        let order = id_order();
        let full = Range::top(classes(), &order, 1.0);
        let hero = parse_exact("AsAhKsKhQd").unwrap();
        let random = vs_random(&hero, 20_000, &mut Rng::new(1)).unwrap();
        for dealing in [Dealing::Exact, Dealing::Sequential] {
            let ranged = vs_range(&hero, &full, &run(20_000, u64::MAX, 6, dealing), &mut Rng::new(2)).unwrap();
            for players in TABLE_SIZES {
                let (a, b) = (random.at(players).unwrap(), ranged.at(players).unwrap());
                let se = (a.std_error().powi(2) + b.std_error().powi(2)).sqrt();
                assert!((a.equity() - b.equity()).abs() < 4.0 * se, "{dealing:?} {players}-way: {} vs {}", a.equity(), b.equity());
                assert_eq!(b.trials, 20_000);
            }
        }
    }

    #[test]
    fn sizes_past_max_players_stay_empty() {
        let order = id_order();
        let full = Range::top(classes(), &order, 1.0);
        let hero = parse_exact("AsAhKsKhQd").unwrap();
        let r = vs_range(&hero, &full, &run(100, u64::MAX, 3, Dealing::Exact), &mut Rng::new(1)).unwrap();
        assert_eq!(r.tallies.map(|t| t.trials), [100, 100, 0, 0, 0]);
    }

    /// Tighter opponents mean less equity for the same hand.
    #[test]
    fn tighter_range_lowers_equity() {
        // Classes by id as a stand-in ranking. The top 10% by id is nearly
        // all aces-pairs, so only 2- and 3-way deals fit; the cap ends the rest.
        let order = id_order();
        let tight = Range::top(classes(), &order, 0.10);
        let hero = parse_exact("JsTh9s8h7d").unwrap();
        let random = vs_random(&hero, 4_000, &mut Rng::new(1)).unwrap();
        let ranged = vs_range(&hero, &tight, &run(4_000, 400_000, 3, Dealing::Exact), &mut Rng::new(2)).unwrap();
        for players in [2, 3] {
            let (a, b) = (random.at(players).unwrap(), ranged.at(players).unwrap());
            assert!(b.equity() < a.equity(), "{players}-way: {} vs {}", b.equity(), a.equity());
        }
    }

    #[test]
    fn attempt_cap_stops_impossible_deals() {
        // A range of only quad-ace hands; hero holds an ace, so no deal fits.
        let order = id_order();
        let aces = Range::top(classes(), &order[..1], 1.0); // AsAhAdAcKs's class
        let hero = parse_exact("Ac2d3h4s5c").unwrap();
        let r = vs_range(&hero, &aces, &run(100, 1_000, 6, Dealing::Exact), &mut Rng::new(1)).unwrap();
        assert!(r.tallies.iter().all(|t| t.trials == 0));
        assert!(r.attempts.iter().all(|&a| a == 1_000));
    }

    #[test]
    fn nut_freq_ranks_hands_sensibly() {
        let run = |hand| vs_random(&parse_exact(hand).unwrap(), 4_000, &mut Rng::new(5)).unwrap();
        let (premium, trash) = (run("AsAhKsKhQd"), run("8s7h3d2c2s"));
        assert!(premium.nut_hits <= premium.tallies[0].trials);
        // Double-suited aces hold the nut flush far more often than trash
        // holds anything nutted.
        assert!(premium.nut_freq() > 2.0 * trash.nut_freq(), "{} {}", premium.nut_freq(), trash.nut_freq());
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

    #[test]
    fn a_spot_adds_up_to_the_whole_pot() {
        let range = Range::top(classes(), &id_order(), 0.5);
        let hero = parse_exact("AhKh7c6d2s").unwrap();
        let board = crate::card::parse_cards("9s4h2h5s").unwrap();
        let spot = vs_range_spot(&[hero], &board, &[], &range, 2, 20_000, &mut Rng::new(3)).unwrap();
        assert_eq!(spot.ranged.trials, 20_000);
        let total = spot.known[0].equity() + spot.ranged.equity();
        assert!((total - 1.0).abs() < 1e-9, "{total}");
    }

    #[test]
    fn a_spot_against_every_hand_matches_an_exact_count_on_the_river() {
        // r100 deals every raw hand equally, so one opponent on a full board can
        // be checked against all C(42, 5) = 850,668 hands they could hold.
        let range = Range::top(classes(), &id_order(), 1.0);
        let hero = parse_exact("AhKh7c6d2s").unwrap();
        let board: [Card; 5] = parse_exact("9s4h2h5sKd").unwrap();
        let spot = vs_range_spot(&[hero], &board, &[], &range, 1, 100_000, &mut Rng::new(5)).unwrap();

        let made = Board::new(&board);
        let mine = made.best(&Hole::new(&hero));
        let used = mask_of(&hero) | mask_of(&board);
        let rest: Vec<Card> = (0..52).map(Card::from_index).filter(|c| used & c.bit() == 0).collect();
        let (mut won, mut hands) = (0.0, 0u32);
        let n = rest.len();
        for a in 0..n {
            for b in a + 1..n {
                for c in b + 1..n {
                    for d in c + 1..n {
                        for e in d + 1..n {
                            let theirs = made.best(&Hole::new(&[rest[a], rest[b], rest[c], rest[d], rest[e]]));
                            won += if mine > theirs { 1.0 } else if mine == theirs { 0.5 } else { 0.0 };
                            hands += 1;
                        }
                    }
                }
            }
        }
        assert_eq!(hands, 850_668);
        let exact = won / hands as f64;
        let got = spot.known[0];
        assert!((got.equity() - exact).abs() < 4.0 * got.std_error(), "{} vs exact {exact}", got.equity());
    }

    #[test]
    fn a_spot_refuses_what_it_cant_deal() {
        use crate::exact::EquityError;
        let range = Range::top(classes(), &id_order(), 0.5);
        let hero = parse_exact("AhKh7c6d2s").unwrap();
        let mut rng = Rng::new(1);
        assert_eq!(vs_range_spot(&[hero], &[], &[], &range, 0, 10, &mut rng), Err(EquityError::RangedCount(0)));
        assert_eq!(vs_range_spot(&[hero], &[], &[], &range, 6, 10, &mut rng), Err(EquityError::RangedCount(6)));
        assert_eq!(
            vs_range_spot(&[hero, hero], &[], &[], &range, 1, 10, &mut rng),
            Err(EquityError::Duplicate(crate::card::DuplicateCard(hero[0])))
        );
        // 5 opponents and a board need 30 cards; 20 dead ones leave 27.
        let all = Range::top(classes(), &id_order(), 1.0);
        let dead = crate::card::parse_cards("AsAdAcKsKdKcQsQhQdQcJsJhJdJcTsThTdTc9s9h").unwrap();
        assert_eq!(vs_range_spot(&[hero], &[], &dead, &all, 5, 10, &mut rng), Err(EquityError::DeckShort));
    }
}
