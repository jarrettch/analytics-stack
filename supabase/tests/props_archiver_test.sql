-- Run after 20270101000000_add_props_archiver_and_nightly_lines.sql, as the
-- role that applied it. Everything rolls back.
begin;

-- Creating a role doesn't include permission to act as it.
grant props_archiver to current_user with set true;

select public.append_nba_player_prop_odds('[{
    "collection_id": "archiver-1", "captured_at": "2020-01-01T17:00:00Z",
    "game_date": "2020-01-01", "matchup_key": "MIA@CHA",
    "starts_at": "2020-01-02T00:00:00Z", "provider": "sharpapi",
    "provider_event_id": "archiver-event", "selection_id": "archiver-over-18",
    "bookmaker_id": "draftkings", "market_type": "player_points",
    "selection_name": "Bam Adebayo", "selection_raw": "Over",
    "side": "over", "line": 18.5, "american_odds": -115,
    "is_main_line": true, "is_alternate_line": false,
    "is_active": true, "is_stale_pregame_price": false,
    "provider_timestamp": "2020-01-01T17:00:00Z"
}]');

do $$
declare
    attempt text;
begin
    assert not (select rolsuper or rolbypassrls or rolcreaterole or rolcreatedb
                from pg_roles where rolname = 'props_archiver'), 'an ordinary role';
    assert exists (
        select from cron.job where active and jobname = 'save-nba-player-prop-lines'
    ), 'the nightly lines job is installed and active';

    set local role props_archiver;
    assert (select count(*) from public.nba_player_prop_odds where game_date = '2020-01-01') = 1,
        'the archiver must see rows, not an empty table';

    foreach attempt in array array[
        'insert into public.nba_player_prop_odds default values',
        'update public.nba_player_prop_odds set line = 1',
        'delete from public.nba_player_prop_odds',
        'truncate public.nba_player_prop_odds',
        'select * from public.nba_player_prop_lines',
        'select * from public.nba_player_prop_latest',
        'select ops.save_nba_player_prop_lines(''2020-01-01'')'
    ] loop
        begin
            execute attempt;
            assert false, 'must be refused: ' || attempt;
        exception when insufficient_privilege then null;
        end;
    end loop;
    reset role;
end;
$$;

rollback;
