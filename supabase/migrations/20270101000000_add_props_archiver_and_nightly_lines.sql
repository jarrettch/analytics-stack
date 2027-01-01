-- The Postgres side of the nightly NBA props export: a read-only login for the
-- Lambda, and a job that saves yesterday's opening and closing lines.
-- See apps/api/specs/props_archive_automation.md.
--
-- Manual step, once per project, never committed: set the role's password from
-- psql, which sends only a hash. Until then nobody can log in as it.
--   \password props_archiver
--
-- Rerunning this migration is safe and keeps the password.
begin;

do $$
begin
    if not exists (select from pg_catalog.pg_roles where rolname = 'props_archiver') then
        create role props_archiver login;
    end if;
end;
$$;

comment on role props_archiver is
    'Nightly props export to S3. Reads nba_player_prop_odds. Like every login it can also reach pg_net''s tables, so keep its password as private as the GitHub dispatch token.';

grant usage on schema public to props_archiver;
-- Without the policy, row-level security would return zero rows, not an error.
grant select on table public.nba_player_prop_odds to props_archiver;
drop policy if exists "props archiver reads nba player prop odds"
    on public.nba_player_prop_odds;
create policy "props archiver reads nba player prop odds"
    on public.nba_player_prop_odds
    for select to props_archiver using (true);

-- 04:00 ET, after the last sweep (22:37) and before the export (04:30). Fires
-- at both UTC offsets ET can have; the where clause keeps the 4am one. The trim
-- saves the same lines again before deleting, so a missed night loses nothing.
select cron.schedule(
    'save-nba-player-prop-lines',
    '0 8,9 * * *',
    $job$select ops.save_nba_player_prop_lines((now() at time zone 'America/New_York')::date - 1) where ops.in_et_hours(now(), array[4])$job$
);

commit;
