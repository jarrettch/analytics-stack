-- Record when each side of a closing line was last seen, and stop a price
-- confirmed after tip from outranking the real pregame close.
-- See apps/api/specs/props_parquet_archive.md.
--
-- Rows saved before this migration get their new times from the Parquet
-- archive, because their raw rows are already trimmed.
begin;

alter table public.nba_player_prop_lines
    add column if not exists close_over_seen_at timestamptz,
    add column if not exists close_under_seen_at timestamptz;

comment on column public.nba_player_prop_lines.close_seen_at is
    'When either side was last confirmed at close_line before tip. Hours before starts_at means the true close was missed. Check both sides'' own times before using the two prices together.';
comment on column public.nba_player_prop_lines.close_over_seen_at is
    'When the over was last confirmed at close_line before tip. Null when it was never seen there.';
comment on column public.nba_player_prop_lines.close_under_seen_at is
    'When the under was last confirmed at close_line before tip. Null when it was never seen there.';

comment on column public.nba_player_prop_odds.provider_timestamp is
    'When this run was first seen. Observed close, per book: among rows first seen before starts_at where is_active, is_main_line, not is_stale_pregame_price, and combo_check is null or passed, the one last confirmed latest before starts_at. That is last_provider_timestamp, or provider_timestamp when the last confirmation is missing or not before tip. captured_at is collection time, not price time.';

-- Usable rows follow the observed-close rule on
-- nba_player_prop_odds.provider_timestamp. Both prices come from the open or
-- close line itself: about 1% of cells last saw over and under at different lines.
--
-- The open orders by when a run was first seen, the close by when it was last
-- confirmed. A line that moves away and comes back extends its original row,
-- so ordering the close by provider_timestamp would pick the line in between.
--
-- A run confirmed at or after tip has lost its last pregame confirmation, so
-- the only pregame time left is when it was first seen.
create or replace function ops.save_nba_player_prop_lines(target date)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    saved integer;
begin
    insert into public.nba_player_prop_lines (
        game_date, matchup_key, selection_name, market_type, bookmaker_id, starts_at,
        open_line, open_over_odds, open_under_odds, open_seen_at,
        close_line, close_over_odds, close_under_odds,
        close_seen_at, close_over_seen_at, close_under_seen_at
    )
    with usable as (
        select o.*, seen.last_seen,
               first_value(line) over (cell order by provider_timestamp, id) as open_line,
               first_value(line) over (cell order by seen.last_seen desc, id desc) as close_line
        from public.nba_player_prop_odds as o
        cross join lateral (
            select case when o.last_provider_timestamp < o.starts_at
                        then o.last_provider_timestamp
                        else o.provider_timestamp end as last_seen
        ) as seen
        where game_date = target
          and is_active
          and not is_stale_pregame_price
          and is_main_line
          and (combo_check is null or combo_check = 'passed')
          and provider_timestamp < starts_at
        window cell as (partition by matchup_key, selection_name, market_type, bookmaker_id)
    )
    select
        target, matchup_key, selection_name, market_type, bookmaker_id, max(starts_at),
        open_line,
        (array_agg(american_odds order by provider_timestamp, id)
            filter (where line = open_line and side = 'over'))[1],
        (array_agg(american_odds order by provider_timestamp, id)
            filter (where line = open_line and side = 'under'))[1],
        min(provider_timestamp),
        close_line,
        (array_agg(american_odds order by last_seen desc, id desc)
            filter (where line = close_line and side = 'over'))[1],
        (array_agg(american_odds order by last_seen desc, id desc)
            filter (where line = close_line and side = 'under'))[1],
        max(last_seen) filter (where line = close_line),
        max(last_seen) filter (where line = close_line and side = 'over'),
        max(last_seen) filter (where line = close_line and side = 'under')
    from usable
    group by matchup_key, selection_name, market_type, bookmaker_id, open_line, close_line
    on conflict (selection_name, market_type, game_date, matchup_key, bookmaker_id) do update set
        starts_at = excluded.starts_at,
        open_line = excluded.open_line,
        open_over_odds = excluded.open_over_odds,
        open_under_odds = excluded.open_under_odds,
        open_seen_at = excluded.open_seen_at,
        close_line = excluded.close_line,
        close_over_odds = excluded.close_over_odds,
        close_under_odds = excluded.close_under_odds,
        close_seen_at = excluded.close_seen_at,
        close_over_seen_at = excluded.close_over_seen_at,
        close_under_seen_at = excluded.close_under_seen_at;
    get diagnostics saved = row_count;
    return saved;
end;
$$;

commit;
