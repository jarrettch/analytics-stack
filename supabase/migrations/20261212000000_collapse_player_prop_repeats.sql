-- Store each props price once per run of unchanged state, not once per sweep.
--
-- The free plan caps the database at 500 MB and the project reached 748 MB
-- on 2026-12-11, 533 MB of it these two tables. SharpAPI stamps a new
-- provider_timestamp on every fetch, so no row was an exact duplicate, but
-- 22% of NBA rows and 46% of NFL rows repeated the previous row's state for
-- the same book and selection with only a later timestamp. A repeat now
-- extends the earlier row's last_provider_timestamp and last_captured_at
-- instead of adding a row. Price history is unchanged; only the repeated
-- confirmations between changes are dropped.
--
-- The close rule still holds as written: the latest provider_timestamp before
-- starts_at picks the run that was live at tip, at the same price. A run's
-- last_provider_timestamp says how late it was still confirmed; null means
-- it was seen once.
--
-- Also dropped, by size and use (pg_stat_user_indexes, 2026-12-11):
--   *_collection_price_key  122 MB  only deduplicated retries, which the
--                                   repeat check now covers
--   *_selection_idx          40 MB  0 scans
--
-- This file only changes schema and functions; it rewrites no history, so it
-- takes seconds. The first attempt collapsed history here, in one statement
-- over ~800k rows, and starved the free instance until it stopped accepting
-- connections (2026-12-12; it rolled back on restart). History is collapsed
-- afterwards, one game date per transaction, by
-- ops.collapse_player_prop_repeats(), defined at the end. Run from psql over
-- the session pooler, outside the props ticks (:07 and :37, 08:00-22:59 ET):
--   set statement_timeout = 0;
--   call ops.collapse_player_prop_repeats();
--   vacuum full public.nfl_player_prop_odds;
--   vacuum full public.nba_player_prop_odds;
-- The call is resumable: ops.player_prop_collapse_progress records each
-- finished date, so a rerun after an interruption picks up where it stopped.
-- Deleted rows only become reusable space; VACUUM FULL rewrites each table so
-- the reported database size drops. It locks the table while it runs.
begin;

set local statement_timeout = '2min';

-- A row's state is everything but when and in which sweep it was seen. jsonb
-- compares numbers numerically, so the append treats 1.87 and 1.870 as equal.

------------------------------------------------------------------------------
-- NBA
------------------------------------------------------------------------------

alter table public.nba_player_prop_odds
    drop constraint if exists nba_player_prop_odds_collection_price_key;
drop index if exists public.nba_player_prop_odds_selection_idx;

alter table public.nba_player_prop_odds
    add column if not exists last_captured_at timestamptz,
    add column if not exists last_provider_timestamp timestamptz;

create or replace function public.nba_player_prop_state(o public.nba_player_prop_odds)
returns jsonb
language sql
stable
set search_path = ''
as $$
    select to_jsonb(o) - array[
        'id', 'collection_id', 'captured_at', 'provider_timestamp', 'created_at',
        'last_captured_at', 'last_provider_timestamp'
    ];
$$;
revoke all on function public.nba_player_prop_state(public.nba_player_prop_odds)
    from public, anon, authenticated;
-- append_nba_player_prop_odds is security invoker and the API calls it as
-- service_role, so grant what it touches rather than lean on Supabase's
-- default privileges.
grant execute on function public.nba_player_prop_state(public.nba_player_prop_odds) to service_role;

-- Append-only except for extending a run's last-seen times forward.
create or replace function public.reject_nba_player_prop_odds_mutation()
returns trigger language plpgsql as $$
begin
    if tg_op = 'UPDATE'
       and (to_jsonb(new) - array['last_captured_at', 'last_provider_timestamp'])
           = (to_jsonb(old) - array['last_captured_at', 'last_provider_timestamp'])
       and new.last_provider_timestamp is not null
       and new.last_provider_timestamp >= coalesce(old.last_provider_timestamp, old.provider_timestamp)
       and new.last_captured_at is not null
       and new.last_captured_at >= coalesce(old.last_captured_at, old.captured_at)
    then
        return new;
    end if;
    raise exception 'nba_player_prop_odds is append-only';
end;
$$;

-- The newest run per book and selection, so the append doesn't need an index
-- over the whole archive to find it. Each append prunes finished games.
create table if not exists public.nba_player_prop_latest (
    bookmaker_id text        not null,
    selection_id text        not null,
    row_id       bigint      not null,
    starts_at    timestamptz,
    primary key (bookmaker_id, selection_id)
);
alter table public.nba_player_prop_latest enable row level security;
drop policy if exists "service role manages nba player prop latest"
    on public.nba_player_prop_latest;
create policy "service role manages nba player prop latest"
    on public.nba_player_prop_latest
    for all to service_role using (true) with check (true);
revoke all on table public.nba_player_prop_latest from anon, authenticated;
grant select, insert, update, delete on table public.nba_player_prop_latest to service_role;

insert into public.nba_player_prop_latest (bookmaker_id, selection_id, row_id, starts_at)
select distinct on (bookmaker_id, selection_id) bookmaker_id, selection_id, id, starts_at
from public.nba_player_prop_odds
where game_date >= current_date - 2 and starts_at > now() - interval '1 day'
order by bookmaker_id, selection_id, provider_timestamp desc, id desc
on conflict do nothing;

-- Returns rows inserted, i.e. new runs. A repeat or a replayed observation
-- returns nothing and shows up in the API's rows_deduplicated.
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
        where l.bookmaker_id = obs.bookmaker_id and l.selection_id = obs.selection_id;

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

        insert into public.nba_player_prop_latest (bookmaker_id, selection_id, row_id, starts_at)
        values (obs.bookmaker_id, obs.selection_id, new_id, obs.starts_at)
        on conflict (bookmaker_id, selection_id)
        do update set row_id = excluded.row_id, starts_at = excluded.starts_at;

        inserted := inserted + 1;
    end loop;

    return inserted;
end;
$$;
revoke all on function public.append_nba_player_prop_odds(jsonb) from public, anon, authenticated;
grant execute on function public.append_nba_player_prop_odds(jsonb) to service_role;

-- A run counts when it was live at any point in the 90 minutes before tip:
-- first seen before tip, last confirmed inside the window.
create or replace function public.nba_player_prop_close_coverage(target date)
returns table (
    matchup_key    text,
    bookmaker_id   text,
    market_type    text,
    usable_rows    integer,
    usable_players integer,
    unchecked_rows integer,
    failed_rows    integer
)
language sql
stable
security invoker
set search_path = ''
as $$
    select
        o.matchup_key,
        o.bookmaker_id,
        o.market_type,
        (count(*) filter (where o.combo_check is null or o.combo_check = 'passed'))::integer,
        (count(distinct o.selection_name) filter (where o.combo_check is null or o.combo_check = 'passed'))::integer,
        (count(*) filter (where o.combo_check = 'unchecked'))::integer,
        (count(*) filter (where o.combo_check = 'failed'))::integer
    from public.nba_player_prop_odds as o
    where o.game_date = target
      and o.is_active
      and not o.is_stale_pregame_price
      and coalesce(o.last_provider_timestamp, o.provider_timestamp) >= o.starts_at - interval '90 minutes'
      and o.provider_timestamp < o.starts_at
    group by o.matchup_key, o.bookmaker_id, o.market_type
$$;
revoke all on function public.nba_player_prop_close_coverage(date) from public, anon, authenticated;
grant execute on function public.nba_player_prop_close_coverage(date) to service_role;

comment on table public.nba_player_prop_odds is
    'NBA props price history from intraday sweeps and the pregame close window, one row per run of unchanged state per book and selection. A sweep is not a complete snapshot of both books: either book can be missing from the feed near tip. collection_id and captured_at are the sweep that first saw the run. Resolve observations by provider_timestamp; do not assume one row per selection per collection.';
comment on column public.nba_player_prop_odds.provider_timestamp is
    'When this run was first seen. Observed close, per book: latest provider_timestamp before starts_at where is_active, not is_stale_pregame_price, and combo_check is null or passed. captured_at is collection time, not price time.';
comment on column public.nba_player_prop_odds.last_provider_timestamp is
    'Latest provider_timestamp at which this run''s state was still confirmed. Null when it was seen once; read coalesce(last_provider_timestamp, provider_timestamp).';
comment on column public.nba_player_prop_odds.last_captured_at is
    'captured_at of the latest sweep that confirmed this run. Null when it was seen once.';

------------------------------------------------------------------------------
-- NFL
------------------------------------------------------------------------------

alter table public.nfl_player_prop_odds
    drop constraint if exists nfl_player_prop_odds_collection_price_key;
drop index if exists public.nfl_player_prop_odds_selection_idx;

alter table public.nfl_player_prop_odds
    add column if not exists last_captured_at timestamptz,
    add column if not exists last_provider_timestamp timestamptz;

create or replace function public.nfl_player_prop_state(o public.nfl_player_prop_odds)
returns jsonb
language sql
stable
set search_path = ''
as $$
    select to_jsonb(o) - array[
        'id', 'collection_id', 'captured_at', 'provider_timestamp', 'created_at',
        'last_captured_at', 'last_provider_timestamp'
    ];
$$;
revoke all on function public.nfl_player_prop_state(public.nfl_player_prop_odds)
    from public, anon, authenticated;
-- append_nfl_player_prop_odds is security invoker and the API calls it as
-- service_role, so grant what it touches rather than lean on Supabase's
-- default privileges.
grant execute on function public.nfl_player_prop_state(public.nfl_player_prop_odds) to service_role;

create or replace function public.reject_nfl_player_prop_odds_mutation()
returns trigger language plpgsql as $$
begin
    if tg_op = 'UPDATE'
       and (to_jsonb(new) - array['last_captured_at', 'last_provider_timestamp'])
           = (to_jsonb(old) - array['last_captured_at', 'last_provider_timestamp'])
       and new.last_provider_timestamp is not null
       and new.last_provider_timestamp >= coalesce(old.last_provider_timestamp, old.provider_timestamp)
       and new.last_captured_at is not null
       and new.last_captured_at >= coalesce(old.last_captured_at, old.captured_at)
    then
        return new;
    end if;
    raise exception 'nfl_player_prop_odds is append-only';
end;
$$;

create table if not exists public.nfl_player_prop_latest (
    bookmaker_id text        not null,
    selection_id text        not null,
    row_id       bigint      not null,
    starts_at    timestamptz,
    primary key (bookmaker_id, selection_id)
);
alter table public.nfl_player_prop_latest enable row level security;
drop policy if exists "service role manages nfl player prop latest"
    on public.nfl_player_prop_latest;
create policy "service role manages nfl player prop latest"
    on public.nfl_player_prop_latest
    for all to service_role using (true) with check (true);
revoke all on table public.nfl_player_prop_latest from anon, authenticated;
grant select, insert, update, delete on table public.nfl_player_prop_latest to service_role;

insert into public.nfl_player_prop_latest (bookmaker_id, selection_id, row_id, starts_at)
select distinct on (bookmaker_id, selection_id) bookmaker_id, selection_id, id, starts_at
from public.nfl_player_prop_odds
where game_date >= current_date - 2 and starts_at > now() - interval '1 day'
order by bookmaker_id, selection_id, provider_timestamp desc, id desc
on conflict do nothing;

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
        where l.bookmaker_id = obs.bookmaker_id and l.selection_id = obs.selection_id;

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

        insert into public.nfl_player_prop_latest (bookmaker_id, selection_id, row_id, starts_at)
        values (obs.bookmaker_id, obs.selection_id, new_id, obs.starts_at)
        on conflict (bookmaker_id, selection_id)
        do update set row_id = excluded.row_id, starts_at = excluded.starts_at;

        inserted := inserted + 1;
    end loop;

    return inserted;
end;
$$;
revoke all on function public.append_nfl_player_prop_odds(jsonb) from public, anon, authenticated;
grant execute on function public.append_nfl_player_prop_odds(jsonb) to service_role;

comment on table public.nfl_player_prop_odds is
    'NFL props price history, one row per run of unchanged state per book and selection. Each successful attempt traverses all five markets and both books. Rejected selected-game or unidentified rows fail the attempt; invalid known non-selected games are skipped, so incidental league-wide coverage may be partial. collection_id and captured_at are the sweep that first saw the run. Resolve observations by provider_timestamp; do not assume one row per selection per collection.';
comment on column public.nfl_player_prop_odds.provider_timestamp is
    'When this run was first seen. Observed close: latest provider_timestamp before starts_at where is_active and not is_stale_pregame_price. captured_at is collection time, not price time.';
comment on column public.nfl_player_prop_odds.last_provider_timestamp is
    'Latest provider_timestamp at which this run''s state was still confirmed. Null when it was seen once; read coalesce(last_provider_timestamp, provider_timestamp).';
comment on column public.nfl_player_prop_odds.last_captured_at is
    'captured_at of the latest sweep that confirmed this run. Null when it was seen once.';

------------------------------------------------------------------------------
-- Collapsing history, one game date per transaction
------------------------------------------------------------------------------

-- 20261023000000 creates ops with pg_cron; don't depend on that here.
create schema if not exists ops;
revoke all on schema ops from public, anon, authenticated;

create table if not exists ops.player_prop_collapse_progress (
    league       text        not null check (league in ('nba', 'nfl')),
    game_date    date        not null,
    rows_deleted integer     not null,
    finished_at  timestamptz not null default now(),
    primary key (league, game_date)
);
revoke all on table ops.player_prop_collapse_progress from public, anon, authenticated;

-- One league and date: keep each run's first row, carry the run's latest
-- times onto it, delete the rest. Same ordering and state as the append. A
-- hash keeps the sort small; jsonb text keeps numeric scale, so a hash can
-- only miss a repeat (1.87 vs 1.870), never merge two states.
create or replace function ops.collapse_player_prop_repeats_on(league text, target date)
returns integer
language plpgsql
set search_path = ''
as $$
declare
    odds text := format('public.%I', league || '_player_prop_odds');
    deleted integer;
begin
    if league not in ('nba', 'nfl') then
        raise exception 'unknown league %', league;
    end if;

    execute format($q$
        create temp table prop_runs on commit drop as
        with hashed as (
            select id, bookmaker_id, selection_id, provider_timestamp, captured_at,
                   md5(public.%1$I(o)::text) as state
            from %2$s as o
            where game_date = %3$L
        ), marked as (
            select id, bookmaker_id, selection_id, provider_timestamp, captured_at,
                   state is distinct from lag(state) over w as opens_run
            from hashed
            window w as (partition by bookmaker_id, selection_id order by provider_timestamp, id)
        ), numbered as (
            select *, count(*) filter (where opens_run) over w as run_no
            from marked
            window w as (partition by bookmaker_id, selection_id order by provider_timestamp, id)
        ), runs as (
            select id,
                   first_value(id) over r as keep_id,
                   max(provider_timestamp) over g as last_provider_timestamp,
                   max(captured_at) over g as last_captured_at,
                   count(*) over g as run_rows
            from numbered
            window g as (partition by bookmaker_id, selection_id, run_no),
                   r as (partition by bookmaker_id, selection_id, run_no order by provider_timestamp, id)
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
revoke all on function ops.collapse_player_prop_repeats_on(text, date) from public, anon, authenticated;

-- Every finished date not yet done, oldest first, NFL then NBA, committing
-- after each. Today and yesterday are left alone: their games may still be
-- collecting.
-- No SET clause: a procedure with one can't commit. Every name is qualified.
create or replace procedure ops.collapse_player_prop_repeats(pause_seconds numeric default 0.5)
language plpgsql
as $$
declare
    jobs jsonb;
    job jsonb;
    deleted integer;
begin
    -- Listed up front: a loop over a live query holds a cursor on the table,
    -- and the per-date ALTER TABLE then fails as "in use by active queries".
    select coalesce(jsonb_agg(to_jsonb(d) order by d.league desc, d.game_date), '[]')
    into jobs
    from (
        select 'nfl' as league, game_date from public.nfl_player_prop_odds
        where game_date < current_date - 1 group by game_date
        union all
        select 'nba', game_date from public.nba_player_prop_odds
        where game_date < current_date - 1 group by game_date
    ) as d
    where not exists (
        select 1 from ops.player_prop_collapse_progress as p
        where p.league = d.league and p.game_date = d.game_date
    );

    for job in select value from jsonb_array_elements(jobs) loop
        deleted := ops.collapse_player_prop_repeats_on(job->>'league', (job->>'game_date')::date);
        insert into ops.player_prop_collapse_progress (league, game_date, rows_deleted)
        values (job->>'league', (job->>'game_date')::date, deleted);
        commit;
        raise notice '% %: % rows collapsed', job->>'league', job->>'game_date', deleted;
        perform pg_sleep(pause_seconds);
    end loop;
end;
$$;
revoke all on procedure ops.collapse_player_prop_repeats(numeric) from public, anon, authenticated;

commit;
