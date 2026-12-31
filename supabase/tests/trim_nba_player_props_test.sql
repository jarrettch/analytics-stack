-- Run after 20261231000000_fix_nba_player_prop_closing_lines.sql against a disposable
-- PostgreSQL database. All fixture observations are rolled back.
begin;

do $$
declare
    base jsonb := '{
        "collection_id": "trim-1", "captured_at": "2020-01-01T17:00:00Z",
        "game_date": "2020-01-01", "matchup_key": "MIA@CHA",
        "starts_at": "2020-01-02T00:00:00Z", "provider": "sharpapi",
        "provider_event_id": "trim-event", "selection_id": "trim-over-18",
        "bookmaker_id": "draftkings", "market_type": "player_points",
        "selection_name": "Bam Adebayo", "selection_raw": "Over",
        "side": "over", "line": 18.5, "american_odds": -115,
        "is_main_line": true, "is_alternate_line": false,
        "is_active": true, "is_stale_pregame_price": false,
        "provider_timestamp": "2020-01-01T17:00:00Z"
    }';
    bounce jsonb := base || '{"selection_name": "Karlo Matkovic", "selection_id": "bounce-over-13", "line": 13.5, "american_odds": -114}';
    late jsonb := base || '{"selection_name": "Obi Toppin", "selection_id": "late-over-10", "line": 10.5, "american_odds": -110}';
    lowest bigint;
    highest bigint;
    saved public.nba_player_prop_lines;
begin
    -- Opens 18.5, closes 19.5 with only the over seen there; the under's last
    -- price is at 18.5. The final row is after tip and must not count.
    perform public.append_nba_player_prop_odds(jsonb_build_array(
        base,
        base || '{"selection_id": "trim-under-18", "side": "under", "american_odds": -105}',
        base || '{"selection_id": "trim-over-19", "line": 19.5, "american_odds": 102, "provider_timestamp": "2020-01-01T23:30:00Z"}',
        base || '{"selection_id": "trim-over-20", "line": 20.5, "american_odds": 120, "provider_timestamp": "2020-01-02T00:05:00Z"}'
    ));
    -- 13.5, then 12.5, then back to 13.5 at the same price. The return extends
    -- the first row, so 12.5 has the latest provider_timestamp but isn't the close.
    perform public.append_nba_player_prop_odds(jsonb_build_array(
        bounce,
        bounce || '{"selection_id": "bounce-under-13", "side": "under", "american_odds": -115}',
        bounce || '{"selection_id": "bounce-over-12", "line": 12.5, "american_odds": -120, "provider_timestamp": "2020-01-01T23:00:00Z"}',
        bounce || '{"provider_timestamp": "2020-01-01T23:30:00Z"}',
        bounce || '{"selection_id": "bounce-under-13", "side": "under", "american_odds": -115, "provider_timestamp": "2020-01-01T23:30:00Z"}'
    ));
    -- 10.5 early, then 11.5. A sweep after tip confirms 10.5 again, which says
    -- nothing about the pregame close. The under stops being seen at 23:00.
    perform public.append_nba_player_prop_odds(jsonb_build_array(
        late,
        late || '{"selection_id": "late-over-11", "line": 11.5, "american_odds": 105, "provider_timestamp": "2020-01-01T23:00:00Z"}',
        late || '{"selection_id": "late-under-11", "side": "under", "line": 11.5, "american_odds": -125, "provider_timestamp": "2020-01-01T23:00:00Z"}',
        late || '{"selection_id": "late-over-11", "line": 11.5, "american_odds": 105, "provider_timestamp": "2020-01-01T23:30:00Z"}',
        late || '{"provider_timestamp": "2020-01-02T00:05:00Z"}'
    ));
    select min(id), max(id) into lowest, highest
    from public.nba_player_prop_odds where game_date = '2020-01-01';

    begin
        perform ops.trim_nba_player_props_on('2020-01-01', 11, lowest, highest);
        assert false, 'a count that differs from the archive must be refused';
    exception when raise_exception then null;
    end;
    begin
        perform ops.trim_nba_player_props_on(
            (now() at time zone 'America/New_York')::date - 14, 0, null, null);
        assert false, 'the last 14 days must be refused';
    exception when raise_exception then
        assert sqlerrm like '%inside the 14 days%', sqlerrm;
    end;
    assert (select count(*) from public.nba_player_prop_odds where game_date = '2020-01-01') = 10,
        'a refused trim must delete nothing';

    assert ops.trim_nba_player_props_on('2020-01-01', 10, lowest, highest) = 10;
    assert not exists (select 1 from public.nba_player_prop_odds where game_date = '2020-01-01');

    select * into strict saved from public.nba_player_prop_lines
    where game_date = '2020-01-01' and selection_name = 'Bam Adebayo';
    assert (saved.open_line, saved.open_over_odds, saved.open_under_odds) = (18.5, -115, -105);
    assert (saved.close_line, saved.close_over_odds) = (19.5, 102);
    assert saved.close_under_odds is null, 'a side never seen at the closing line stays null';
    assert saved.close_seen_at = '2020-01-01T23:30:00Z';
    assert saved.close_over_seen_at = '2020-01-01T23:30:00Z' and saved.close_under_seen_at is null;

    select * into strict saved from public.nba_player_prop_lines
    where game_date = '2020-01-01' and selection_name = 'Karlo Matkovic';
    assert (saved.close_line, saved.close_over_odds, saved.close_under_odds) = (13.5, -114, -115),
        'a line that bounces back must win over the one in between';
    assert saved.close_seen_at = '2020-01-01T23:30:00Z';

    select * into strict saved from public.nba_player_prop_lines
    where game_date = '2020-01-01' and selection_name = 'Obi Toppin';
    assert (saved.close_line, saved.close_over_odds, saved.close_under_odds) = (11.5, 105, -125),
        'a run confirmed after tip must not outrank the pregame close';
    assert (saved.close_seen_at, saved.close_over_seen_at, saved.close_under_seen_at)
        = ('2020-01-01T23:30:00Z'::timestamptz, '2020-01-01T23:30:00Z'::timestamptz, '2020-01-01T23:00:00Z'::timestamptz),
        'each side keeps its own last-seen time';

    assert (select tgenabled from pg_trigger where tgname = 'nba_player_prop_odds_append_only') = 'O',
        'the append-only trigger must be back on';
end;
$$;

rollback;
