-- Look for a repeated price per game and market, not just per selection id.
--
-- The repeat check assumed a selection_id names one game, market, line and side.
-- DraftKings' do. FanDuel uses one id for a player's over (or under) in every
-- market and every game, so his points, rebounds and assists rows kept replacing
-- each other as the "latest" one, and each sweep stored them all again. Of the
-- FanDuel rows for games on December 15-31, 2026, 68% of NFL and 29% of NBA were
-- repeats. No price was lost.
--
-- This changes schema and functions only. Run it between sweeps: one already
-- waiting when this commits would fail and save nothing. Old NFL repeats are
-- then removed one game date per transaction, from psql over the session
-- pooler, outside the props ticks (:07 and :37, 08:00-22:59 ET):
--   set statement_timeout = 0;
--   select format('select %L as date, ops.collapse_player_prop_repeats_on(''nfl'', %L)', d, d)
--   from (select distinct game_date as d from public.nfl_player_prop_odds
--         where game_date < current_date - 1 order by 1) as dates \gexec
--   vacuum full public.nfl_player_prop_odds;
-- Old NBA repeats stay. The trim refuses a date whose rows no longer match the
-- archive, and it removes them anyway.
begin;

set local lock_timeout = '10s';

------------------------------------------------------------------------------
-- NBA
------------------------------------------------------------------------------

-- Rebuilt from the odds table so the next sweep extends each market's newest
-- row instead of storing every live price once more.
truncate public.nba_player_prop_latest;
alter table public.nba_player_prop_latest
    drop constraint if exists nba_player_prop_latest_pkey,
    add column if not exists provider_event_id text not null,
    add column if not exists market_type text not null,
    add primary key (bookmaker_id, selection_id, provider_event_id, market_type);

insert into public.nba_player_prop_latest (bookmaker_id, selection_id, provider_event_id, market_type, row_id, starts_at)
select distinct on (bookmaker_id, selection_id, provider_event_id, market_type)
    bookmaker_id, selection_id, provider_event_id, market_type, id, starts_at
from public.nba_player_prop_odds
where game_date >= current_date - 2 and starts_at > now() - interval '1 day'
order by bookmaker_id, selection_id, provider_event_id, market_type, provider_timestamp desc, id desc;

create or replace function public.append_nba_player_prop_odds(observations jsonb)
returns integer
language plpgsql
security invoker
set search_path = public
as $$
declare
    obs public.nba_player_prop_odds;
    prev public.nba_player_prop_odds;
    prev_last timestamptz;
    new_id bigint;
    inserted integer := 0;
begin
    if jsonb_typeof(observations) is distinct from 'array' then
        raise exception 'observations must be an array';
    end if;
    if (select count(distinct item->>'collection_id')
        from jsonb_array_elements(observations) as item) > 1 then
        raise exception 'one collection per insert is required';
    end if;

    -- Two overlapping sweeps would otherwise both read the same latest run.
    perform pg_advisory_xact_lock(hashtext('public.append_nba_player_prop_odds'));

    -- Sweeps carry only pregame games, so anything that started a day before
    -- this batch's earliest game is finished. Relative to the batch, not now(),
    -- so a replay of old data still deduplicates.
    delete from public.nba_player_prop_latest
    where starts_at < (
        select min((item->>'starts_at')::timestamptz) from jsonb_array_elements(observations) as item
    ) - interval '1 day';

    for obs in
        select * from jsonb_populate_recordset(null::public.nba_player_prop_odds, observations)
        order by provider_timestamp, captured_at
    loop
        select o.* into prev
        from public.nba_player_prop_latest as l
        join public.nba_player_prop_odds as o on o.id = l.row_id
        where l.bookmaker_id = obs.bookmaker_id
          and l.selection_id = obs.selection_id
          and l.provider_event_id = obs.provider_event_id
          and l.market_type = obs.market_type;

        if found then
            prev_last := coalesce(prev.last_provider_timestamp, prev.provider_timestamp);
            -- Older than what's recorded: a replayed page, already stored.
            if obs.provider_timestamp < prev_last then
                continue;
            end if;
            if public.nba_player_prop_state(obs) = public.nba_player_prop_state(prev) then
                if obs.provider_timestamp > prev_last then
                    update public.nba_player_prop_odds
                    set last_provider_timestamp = obs.provider_timestamp,
                        last_captured_at = greatest(
                            coalesce(prev.last_captured_at, prev.captured_at), obs.captured_at)
                    where id = prev.id;
                end if;
                continue;
            end if;
        end if;

        insert into public.nba_player_prop_odds (
            collection_id, captured_at, game_date, matchup_key, starts_at,
            provider, provider_event_id, provider_event_uuid, market_id, selection_id,
            bookmaker_id, market_type, stat_category, combo_check, selection_name,
            selection_raw, provider_player_name, side, line, american_odds,
            decimal_odds, implied_probability, is_main_line, is_alternate_line,
            is_active, is_stale_pregame_price, provider_timestamp
        ) values (
            obs.collection_id, obs.captured_at, obs.game_date, obs.matchup_key, obs.starts_at,
            obs.provider, obs.provider_event_id, obs.provider_event_uuid,
            obs.market_id, obs.selection_id,
            obs.bookmaker_id, obs.market_type, obs.stat_category, obs.combo_check, obs.selection_name,
            obs.selection_raw, obs.provider_player_name, obs.side, obs.line, obs.american_odds,
            obs.decimal_odds, obs.implied_probability, obs.is_main_line, obs.is_alternate_line,
            obs.is_active, obs.is_stale_pregame_price, obs.provider_timestamp
        )
        returning id into new_id;

        insert into public.nba_player_prop_latest (bookmaker_id, selection_id, provider_event_id, market_type, row_id, starts_at)
        values (obs.bookmaker_id, obs.selection_id, obs.provider_event_id, obs.market_type, new_id, obs.starts_at)
        on conflict (bookmaker_id, selection_id, provider_event_id, market_type)
        do update set row_id = excluded.row_id, starts_at = excluded.starts_at;

        inserted := inserted + 1;
    end loop;

    return inserted;
end;
$$;

comment on table public.nba_player_prop_odds is
    'NBA props price history from intraday sweeps and the pregame close window, one row per run of unchanged state per book, selection, game and market. A sweep is not a complete snapshot of both books: either book can be missing from the feed near tip. collection_id and captured_at are the sweep that first saw the run. Resolve observations by provider_timestamp; do not assume one row per selection per collection.';

------------------------------------------------------------------------------
-- NFL
------------------------------------------------------------------------------

truncate public.nfl_player_prop_latest;
alter table public.nfl_player_prop_latest
    drop constraint if exists nfl_player_prop_latest_pkey,
    add column if not exists provider_event_id text not null,
    add column if not exists market_type text not null,
    add primary key (bookmaker_id, selection_id, provider_event_id, market_type);

insert into public.nfl_player_prop_latest (bookmaker_id, selection_id, provider_event_id, market_type, row_id, starts_at)
select distinct on (bookmaker_id, selection_id, provider_event_id, market_type)
    bookmaker_id, selection_id, provider_event_id, market_type, id, starts_at
from public.nfl_player_prop_odds
where game_date >= current_date - 2 and starts_at > now() - interval '1 day'
order by bookmaker_id, selection_id, provider_event_id, market_type, provider_timestamp desc, id desc;

create or replace function public.append_nfl_player_prop_odds(observations jsonb)
returns integer
language plpgsql
security invoker
set search_path = public
as $$
declare
    obs public.nfl_player_prop_odds;
    prev public.nfl_player_prop_odds;
    prev_last timestamptz;
    new_id bigint;
    inserted integer := 0;
begin
    if jsonb_typeof(observations) is distinct from 'array' then
        raise exception 'observations must be an array';
    end if;
    if (select count(distinct item->>'collection_id')
        from jsonb_array_elements(observations) as item) > 1 then
        raise exception 'one collection per insert is required';
    end if;

    perform pg_advisory_xact_lock(hashtext('public.append_nfl_player_prop_odds'));

    -- Sweeps carry only pregame games, so anything that started a day before
    -- this batch's earliest game is finished. Relative to the batch, not now(),
    -- so a replay of old data still deduplicates.
    delete from public.nfl_player_prop_latest
    where starts_at < (
        select min((item->>'starts_at')::timestamptz) from jsonb_array_elements(observations) as item
    ) - interval '1 day';

    for obs in
        select * from jsonb_populate_recordset(null::public.nfl_player_prop_odds, observations)
        order by provider_timestamp, captured_at
    loop
        select o.* into prev
        from public.nfl_player_prop_latest as l
        join public.nfl_player_prop_odds as o on o.id = l.row_id
        where l.bookmaker_id = obs.bookmaker_id
          and l.selection_id = obs.selection_id
          and l.provider_event_id = obs.provider_event_id
          and l.market_type = obs.market_type;

        if found then
            prev_last := coalesce(prev.last_provider_timestamp, prev.provider_timestamp);
            if obs.provider_timestamp < prev_last then
                continue;
            end if;
            if public.nfl_player_prop_state(obs) = public.nfl_player_prop_state(prev) then
                if obs.provider_timestamp > prev_last then
                    update public.nfl_player_prop_odds
                    set last_provider_timestamp = obs.provider_timestamp,
                        last_captured_at = greatest(
                            coalesce(prev.last_captured_at, prev.captured_at), obs.captured_at)
                    where id = prev.id;
                end if;
                continue;
            end if;
        end if;

        insert into public.nfl_player_prop_odds (
            collection_id, captured_at, game_date, matchup_key, starts_at,
            provider, provider_event_id, provider_event_uuid, market_id, selection_id,
            bookmaker_id, market_type, stat_category, market_shape, selection_name,
            selection_raw, provider_player_name, side, line, american_odds,
            decimal_odds, implied_probability, is_main_line, is_alternate_line,
            is_active, is_stale_pregame_price, provider_timestamp
        ) values (
            obs.collection_id, obs.captured_at, obs.game_date, obs.matchup_key, obs.starts_at,
            obs.provider, obs.provider_event_id, obs.provider_event_uuid,
            obs.market_id, obs.selection_id,
            obs.bookmaker_id, obs.market_type, obs.stat_category, obs.market_shape, obs.selection_name,
            obs.selection_raw, obs.provider_player_name, obs.side, obs.line, obs.american_odds,
            obs.decimal_odds, obs.implied_probability, obs.is_main_line, obs.is_alternate_line,
            obs.is_active, obs.is_stale_pregame_price, obs.provider_timestamp
        )
        returning id into new_id;

        insert into public.nfl_player_prop_latest (bookmaker_id, selection_id, provider_event_id, market_type, row_id, starts_at)
        values (obs.bookmaker_id, obs.selection_id, obs.provider_event_id, obs.market_type, new_id, obs.starts_at)
        on conflict (bookmaker_id, selection_id, provider_event_id, market_type)
        do update set row_id = excluded.row_id, starts_at = excluded.starts_at;

        inserted := inserted + 1;
    end loop;

    return inserted;
end;
$$;

comment on table public.nfl_player_prop_odds is
    'NFL props price history, one row per run of unchanged state per book, selection, game and market. Each successful attempt traverses every requested market and both books. Rejected selected-game or unidentified rows fail the attempt; invalid known non-selected games are skipped, so incidental league-wide coverage may be partial. collection_id and captured_at are the sweep that first saw the run. Resolve observations by provider_timestamp; do not assume one row per selection per collection.';

------------------------------------------------------------------------------
-- Collapsing history
------------------------------------------------------------------------------

-- Besides the game and market, this fixes the last-seen times: a deleted row can
-- have been confirmed after it was first seen, and that time has to be kept.
create or replace function ops.collapse_player_prop_repeats_on(league text, target date)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    odds text := format('public.%I', league || '_player_prop_odds');
    deleted integer;
begin
    if league is distinct from 'nfl' then
        raise exception 'only nfl can be collapsed: nba dates are archived, and their rows must keep matching the archive';
    end if;
    -- Recent games may still be collecting, and a sweep could write mid-collapse.
    if target is null or target >= current_date - 1 then
        raise exception '% may still be collecting', target;
    end if;

    execute format($q$
        create temp table prop_runs on commit drop as
        with hashed as (
            select id, bookmaker_id, selection_id, provider_event_id, market_type, provider_timestamp,
                   coalesce(last_provider_timestamp, provider_timestamp) as last_seen,
                   coalesce(last_captured_at, captured_at) as last_captured,
                   md5(public.%1$I(o)::text) as state
            from %2$s as o
            where game_date = %3$L
        ), marked as (
            select id, bookmaker_id, selection_id, provider_event_id, market_type, provider_timestamp,
                   last_seen, last_captured,
                   state is distinct from lag(state) over w as opens_run
            from hashed
            window w as (partition by bookmaker_id, selection_id, provider_event_id, market_type order by provider_timestamp, id)
        ), numbered as (
            select *, count(*) filter (where opens_run) over w as run_no
            from marked
            window w as (partition by bookmaker_id, selection_id, provider_event_id, market_type order by provider_timestamp, id)
        ), runs as (
            select id,
                   first_value(id) over r as keep_id,
                   max(last_seen) over g as last_provider_timestamp,
                   max(last_captured) over g as last_captured_at,
                   count(*) over g as run_rows
            from numbered
            window g as (partition by bookmaker_id, selection_id, provider_event_id, market_type, run_no),
                   r as (partition by bookmaker_id, selection_id, provider_event_id, market_type, run_no order by provider_timestamp, id)
        )
        select * from runs where run_rows > 1
    $q$, league || '_player_prop_state', odds, target);

    -- Transactional: if anything below fails, the trigger comes back on.
    execute format('alter table %s disable trigger %I', odds, league || '_player_prop_odds_append_only');

    execute format($q$
        update %s as o
        set last_provider_timestamp = greatest(r.last_provider_timestamp, o.last_provider_timestamp),
            last_captured_at = greatest(r.last_captured_at, o.last_captured_at)
        from pg_temp.prop_runs as r
        where o.id = r.id and r.id = r.keep_id
    $q$, odds);

    execute format($q$
        delete from %s as o
        using pg_temp.prop_runs as r
        where o.id = r.id and r.id <> r.keep_id
    $q$, odds);
    get diagnostics deleted = row_count;

    execute format('alter table %s enable trigger %I', odds, league || '_player_prop_odds_append_only');

    -- A latest-run pointer to a deleted row would only make the next
    -- observation start a new run, but don't leave any behind.
    execute format($q$
        delete from public.%I as l
        where not exists (select 1 from %s as o where o.id = l.row_id)
    $q$, league || '_player_prop_latest', odds);

    drop table pg_temp.prop_runs;
    return deleted;
end;
$$;

-- It ran over both leagues.
drop procedure if exists ops.collapse_player_prop_repeats(numeric);

commit;
