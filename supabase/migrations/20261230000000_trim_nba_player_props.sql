-- Keep two weeks of raw NBA props in Postgres, plus every game's opening and
-- closing line. Older raw rows live in the Parquet archive written by
-- scripts/archive_player_props.py. See apps/api/specs/props_parquet_archive.md.
--
-- This file only creates a table and functions; it deletes nothing. The trim
-- runs afterwards, from psql over the session pooler, outside the props ticks
-- (08:00-22:59 ET), and only once the archive has a second, private copy:
--   \set manifest `cat apps/api/data/props-archive/league=nba/manifest.json`
--   set statement_timeout = 0;
--   call ops.trim_nba_player_props(:'manifest'::jsonb);
--   vacuum full public.nba_player_prop_odds;
-- It commits per game date, so an interrupted call can simply be rerun.
begin;

create table if not exists public.nba_player_prop_lines (
    game_date        date        not null,
    matchup_key      text        not null,
    selection_name   text        not null,
    market_type      text        not null,
    bookmaker_id     text        not null,
    starts_at        timestamptz not null,

    open_line        numeric     not null,
    open_over_odds   integer,
    open_under_odds  integer,
    open_seen_at     timestamptz not null,

    close_line       numeric     not null,
    close_over_odds  integer,
    close_under_odds integer,
    close_seen_at    timestamptz not null,

    primary key (selection_name, market_type, game_date, matchup_key, bookmaker_id)
);

alter table public.nba_player_prop_lines enable row level security;
drop policy if exists "service role manages nba player prop lines"
    on public.nba_player_prop_lines;
create policy "service role manages nba player prop lines"
    on public.nba_player_prop_lines
    for all to service_role using (true) with check (true);
revoke all on table public.nba_player_prop_lines from anon, authenticated;
grant select, insert, update, delete on table public.nba_player_prop_lines to service_role;

comment on table public.nba_player_prop_lines is
    'First and last usable pregame line per NBA game, player, market and book, built from nba_player_prop_odds before its rows are trimmed. Ungraded.';
comment on column public.nba_player_prop_lines.open_seen_at is
    'provider_timestamp of the first usable row. The first line this archive captured, not necessarily the first the book posted.';
comment on column public.nba_player_prop_lines.close_seen_at is
    'When the closing line was last confirmed before tip. Hours before starts_at means the true close was missed.';
comment on column public.nba_player_prop_lines.close_over_odds is
    'Latest over price at close_line. Null when the over was never seen at that line.';

-- The old wording picked the close by first-seen time, which is wrong once a
-- run can be extended.
comment on column public.nba_player_prop_odds.provider_timestamp is
    'When this run was first seen. Observed close, per book: among rows first seen before starts_at where is_active, not is_stale_pregame_price, and combo_check is null or passed, the one with the latest coalesce(last_provider_timestamp, provider_timestamp). captured_at is collection time, not price time.';

create schema if not exists ops;
revoke all on schema ops from public, anon, authenticated;

-- Usable rows follow the observed-close rule on
-- nba_player_prop_odds.provider_timestamp. Both prices come from the open or
-- close line itself: about 1% of cells last saw over and under at different lines.
--
-- The open orders by when a run was first seen, the close by when it was last
-- confirmed. A line that moves away and comes back extends its original row,
-- so ordering the close by provider_timestamp would pick the line in between.
create or replace function ops.save_nba_player_prop_lines(target date)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    saved integer;
begin
    insert into public.nba_player_prop_lines
    with usable as (
        select o.*, seen.last_seen,
               first_value(line) over (cell order by provider_timestamp, id) as open_line,
               first_value(line) over (cell order by seen.last_seen desc, id desc) as close_line
        from public.nba_player_prop_odds as o
        cross join lateral (
            select coalesce(o.last_provider_timestamp, o.provider_timestamp) as last_seen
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
        -- A sweep already in flight at tip can confirm a run after it.
        least(
            max(last_seen) filter (where line = close_line),
            max(starts_at)
        )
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
        close_seen_at = excluded.close_seen_at;
    get diagnostics saved = row_count;
    return saved;
end;
$$;
revoke all on function ops.save_nba_player_prop_lines(date) from public, anon, authenticated;

-- One date, all or nothing. Raises unless the live rows match the archive's
-- count and id range.
create or replace function ops.trim_nba_player_props_on(
    target date, archived_rows bigint, archived_min_id bigint, archived_max_id bigint
)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    live record;
    saved integer;
    deleted integer;
begin
    if target is null or target >= (now() at time zone 'America/New_York')::date - 14 then
        raise exception '% is inside the 14 days kept in Postgres', target;
    end if;

    -- Also blocks writers until commit, so the count below can't go stale.
    -- Transactional: if anything fails, the trigger comes back on.
    alter table public.nba_player_prop_odds disable trigger nba_player_prop_odds_append_only;

    select count(*) as n, min(id) as min_id, max(id) as max_id into live
    from public.nba_player_prop_odds where game_date = target;
    if (live.n, live.min_id, live.max_id)
       is distinct from (archived_rows, archived_min_id, archived_max_id) then
        raise exception '%: Postgres has % rows (ids %-%), the archive has % (ids %-%)',
            target, live.n, live.min_id, live.max_id, archived_rows, archived_min_id, archived_max_id;
    end if;

    saved := ops.save_nba_player_prop_lines(target);
    if saved = 0 then
        raise exception '%: no opening/closing lines found in % rows', target, live.n;
    end if;

    delete from public.nba_player_prop_odds where game_date = target;
    get diagnostics deleted = row_count;

    alter table public.nba_player_prop_odds enable trigger nba_player_prop_odds_append_only;
    raise notice '%: % rows trimmed, % lines saved', target, deleted, saved;
    return deleted;
end;
$$;
revoke all on function ops.trim_nba_player_props_on(date, bigint, bigint, bigint)
    from public, anon, authenticated;

-- Every archived date older than 14 days that still has rows, oldest first.
-- No SET clause: a procedure with one can't commit. Every name is qualified.
create or replace procedure ops.trim_nba_player_props(manifest jsonb, pause_seconds numeric default 0.5)
language plpgsql
as $$
declare
    entry record;
begin
    for entry in
        select key::date as game_date, value from jsonb_each(manifest)
        where key::date < (now() at time zone 'America/New_York')::date - 14
        order by key
    loop
        if exists (select 1 from public.nba_player_prop_odds where game_date = entry.game_date) then
            perform ops.trim_nba_player_props_on(
                entry.game_date,
                (entry.value->>'rows')::bigint,
                (entry.value->>'min_id')::bigint,
                (entry.value->>'max_id')::bigint
            );
            commit;
            perform pg_sleep(pause_seconds);
        end if;
    end loop;
end;
$$;
revoke all on procedure ops.trim_nba_player_props(jsonb, numeric) from public, anon, authenticated;

commit;
