-- Save each NFL prop's opening and closing line, so the props page doesn't
-- search every raw row (about 8 seconds). Mirrors nba_player_prop_lines.
-- See apps/api/specs/props_page.md.
--
-- Backfills every finished date since 2026-09-20. Rerunning is safe: each date
-- is recomputed from the raw rows, which NFL never trims.
begin;

create table if not exists public.nfl_player_prop_lines (
    game_date           date        not null,
    matchup_key         text        not null,
    selection_name      text        not null,
    market_type         text        not null,
    bookmaker_id        text        not null,
    starts_at           timestamptz not null,

    open_line           numeric     not null,
    open_over_odds      integer,
    open_under_odds     integer,
    open_seen_at        timestamptz not null,

    close_line          numeric     not null,
    close_over_odds     integer,
    close_under_odds    integer,
    close_seen_at       timestamptz not null,
    close_over_seen_at  timestamptz,
    close_under_seen_at timestamptz,

    -- Game first, unlike NBA's: the props page looks lines up by game.
    primary key (game_date, matchup_key, bookmaker_id, selection_name, market_type)
);

alter table public.nfl_player_prop_lines enable row level security;
drop policy if exists "service role manages nfl player prop lines"
    on public.nfl_player_prop_lines;
create policy "service role manages nfl player prop lines"
    on public.nfl_player_prop_lines
    for all to service_role using (true) with check (true);
revoke all on table public.nfl_player_prop_lines from anon, authenticated;
grant select, insert, update, delete on table public.nfl_player_prop_lines to service_role;

comment on table public.nfl_player_prop_lines is
    'First and last usable pregame line per NFL game, player, market and book, built nightly from nfl_player_prop_odds. Over/under markets only, so no anytime touchdowns. Ungraded.';
comment on column public.nfl_player_prop_lines.open_seen_at is
    'provider_timestamp of the first usable row. The first line this archive captured, not necessarily the first the book posted.';
comment on column public.nfl_player_prop_lines.close_seen_at is
    'When either side was last confirmed at close_line before kickoff. Hours before starts_at means the true close was missed. Check both sides'' own times before using the two prices together.';
comment on column public.nfl_player_prop_lines.close_over_odds is
    'Latest over price at close_line. Null when the over was never seen at that line.';
comment on column public.nfl_player_prop_lines.close_under_odds is
    'Latest under price at close_line. Null when the under was never seen at that line.';
comment on column public.nfl_player_prop_lines.close_over_seen_at is
    'When the over was last confirmed at close_line before kickoff. Null when it was never seen there.';
comment on column public.nfl_player_prop_lines.close_under_seen_at is
    'When the under was last confirmed at close_line before kickoff. Null when it was never seen there.';

comment on column public.nfl_player_prop_odds.provider_timestamp is
    'When this run was first seen. Observed close, per book: among rows first seen before starts_at where is_active, is_main_line and not is_stale_pregame_price, the one last confirmed latest before starts_at. That is last_provider_timestamp, or provider_timestamp when the last confirmation is missing or not before kickoff. captured_at is collection time, not price time.';

-- Same rule as ops.save_nba_player_prop_lines; keep the two in step. The open
-- orders by when a run was first seen, the close by when it was last confirmed.
-- A line that moves away and comes back extends its original row, so ordering
-- the close by provider_timestamp would pick the line in between.
--
-- A run confirmed at or after kickoff has lost its last pregame confirmation,
-- so the only pregame time left is when it was first seen.
create or replace function ops.save_nfl_player_prop_lines(target date)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    saved integer;
begin
    insert into public.nfl_player_prop_lines (
        game_date, matchup_key, selection_name, market_type, bookmaker_id, starts_at,
        open_line, open_over_odds, open_under_odds, open_seen_at,
        close_line, close_over_odds, close_under_odds,
        close_seen_at, close_over_seen_at, close_under_seen_at
    )
    with usable as (
        select o.*, seen.last_seen,
               first_value(line) over (cell order by provider_timestamp, id) as open_line,
               first_value(line) over (cell order by seen.last_seen desc, id desc) as close_line
        from public.nfl_player_prop_odds as o
        cross join lateral (
            select case when o.last_provider_timestamp < o.starts_at
                        then o.last_provider_timestamp
                        else o.provider_timestamp end as last_seen
        ) as seen
        where game_date = target
          and market_shape = 'line'
          and is_active
          and not is_stale_pregame_price
          and is_main_line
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
revoke all on function ops.save_nfl_player_prop_lines(date) from public, anon, authenticated;

-- Today's games are left to the nightly job: some may not have kicked off.
do $$
declare
    day date;
begin
    for day in
        select distinct game_date from public.nfl_player_prop_odds
        where game_date < (now() at time zone 'America/New_York')::date
        order by game_date
    loop
        perform ops.save_nfl_player_prop_lines(day);
    end loop;
end;
$$;

-- 04:00 ET, after the last sweep (22:37) and the last kickoff. Fires at both
-- UTC offsets ET can have; the where clause keeps the 4am one. Saves the last
-- three days, so a missed night fills itself in.
select cron.schedule(
    'save-nfl-player-prop-lines',
    '0 8,9 * * *',
    $job$select ops.save_nfl_player_prop_lines((now() at time zone 'America/New_York')::date - back) from generate_series(1, 3) as back where ops.in_et_hours(now(), array[4])$job$
);

commit;
