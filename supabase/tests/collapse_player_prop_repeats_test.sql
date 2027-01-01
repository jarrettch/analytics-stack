-- Run after 20270101010000_match_prop_repeats_per_market.sql against a
-- disposable PostgreSQL database. All fixture observations are rolled back.
begin;

-- One FanDuel id, two markets, three sweeps. Receiving yards never changes and
-- was confirmed again after its third row; receptions moves on the third.
insert into public.nfl_player_prop_odds (
    collection_id, captured_at, game_date, matchup_key, starts_at, provider, provider_event_id,
    selection_id, bookmaker_id, market_type, market_shape, selection_name, selection_raw,
    side, line, american_odds, is_main_line, is_alternate_line, is_active, is_stale_pregame_price,
    provider_timestamp, last_provider_timestamp, last_captured_at
)
select 'sweep-' || n, at, '2020-01-05', 'MIN@CHI', '2020-01-05T18:00:00Z', 'sharpapi', 'collapse-event',
    'collapse-shared', 'fanduel', market, 'line', 'Justin Jefferson', 'Over',
    'over', 5.5, case when market = 'player_receptions' and n = 3 then -130 else -110 end,
    true, false, true, false,
    at, case when n = 3 then at + interval '30 minutes' end, case when n = 3 then at + interval '31 minutes' end
from (select n, '2020-01-05T14:00:00Z'::timestamptz + n * interval '30 minutes' as at from generate_series(1, 3) as n) as sweeps,
    unnest(array['player_receiving_yards', 'player_receptions']) as market;

do $$
declare
    attempt text;
begin
    assert ops.collapse_player_prop_repeats_on('nfl', '2020-01-05') = 3;
    assert (select array_agg((market_type, american_odds, provider_timestamp, last_provider_timestamp, last_captured_at)::text
                             order by market_type, provider_timestamp)
            from public.nfl_player_prop_odds where game_date = '2020-01-05')
        = array[
            ('player_receiving_yards'::text, -110, '2020-01-05T14:30:00Z'::timestamptz, '2020-01-05T16:00:00Z'::timestamptz, '2020-01-05T16:01:00Z'::timestamptz)::text,
            ('player_receptions'::text, -110, '2020-01-05T14:30:00Z'::timestamptz, '2020-01-05T15:00:00Z'::timestamptz, '2020-01-05T15:00:00Z'::timestamptz)::text,
            ('player_receptions'::text, -130, '2020-01-05T15:30:00Z'::timestamptz, '2020-01-05T16:00:00Z'::timestamptz, '2020-01-05T16:01:00Z'::timestamptz)::text
        ], 'each market keeps one row per price, with the latest time any deleted row was confirmed';
    assert ops.collapse_player_prop_repeats_on('nfl', '2020-01-05') = 0, 'a second run finds nothing';
    foreach attempt in array array['''nba'', ''2020-01-05''', '''nfl'', current_date - 1', '''nfl'', null'] loop
        begin
            execute format('select ops.collapse_player_prop_repeats_on(%s)', attempt);
            assert false, 'must be refused: ' || attempt;
        exception when raise_exception then null;
        end;
    end loop;
    assert (select tgenabled from pg_trigger where tgname = 'nfl_player_prop_odds_append_only') = 'O';
end;
$$;

rollback;
