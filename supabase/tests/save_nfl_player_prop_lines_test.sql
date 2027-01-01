-- Run after 20270101020000_save_nfl_player_prop_lines.sql against a disposable
-- PostgreSQL database. All fixture observations are rolled back.
begin;

do $$
declare
    base jsonb := '{
        "collection_id": "lines-1", "captured_at": "2020-01-05T15:00:00Z",
        "game_date": "2020-01-05", "matchup_key": "MIN@CHI",
        "starts_at": "2020-01-05T18:00:00Z", "provider": "sharpapi",
        "provider_event_id": "lines-event", "selection_id": "jj-over-74",
        "bookmaker_id": "draftkings", "market_type": "player_receiving_yards",
        "market_shape": "line", "selection_name": "Justin Jefferson", "selection_raw": "Over",
        "side": "over", "line": 74.5, "american_odds": -115,
        "is_main_line": true, "is_alternate_line": false,
        "is_active": true, "is_stale_pregame_price": false,
        "provider_timestamp": "2020-01-05T15:00:00Z"
    }';
    bounce jsonb := base || '{"selection_name": "Jordan Addison", "selection_id": "ja-over-50", "line": 50.5, "american_odds": -114}';
    late jsonb := base || '{"selection_name": "T.J. Hockenson", "selection_id": "th-over-40", "line": 40.5, "american_odds": -110}';
    unusable jsonb := base || '{"selection_name": "Jalen Nailor", "line": 20.5}';
    fanduel jsonb := base || '{"selection_name": "Aaron Jones", "bookmaker_id": "fanduel", "selection_id": "aj-over"}';
    saved public.nfl_player_prop_lines;
begin
    -- Opens 74.5, closes 76.5 with only the over seen there.
    perform public.append_nfl_player_prop_odds(jsonb_build_array(
        base,
        base || '{"selection_id": "jj-under-74", "side": "under", "american_odds": -105}',
        base || '{"selection_id": "jj-over-76", "line": 76.5, "american_odds": 102, "provider_timestamp": "2020-01-05T17:30:00Z"}'
    ));
    -- 50.5, then 48.5, then back to 50.5 at the same price, which extends the first row.
    perform public.append_nfl_player_prop_odds(jsonb_build_array(
        bounce,
        bounce || '{"selection_id": "ja-under-50", "side": "under", "american_odds": -116}',
        bounce || '{"selection_id": "ja-over-48", "line": 48.5, "american_odds": -120, "provider_timestamp": "2020-01-05T17:00:00Z"}',
        bounce || '{"provider_timestamp": "2020-01-05T17:30:00Z"}'
    ));
    -- 40.5 early, then 41.5. A confirmation after kickoff says nothing about the close.
    perform public.append_nfl_player_prop_odds(jsonb_build_array(
        late,
        late || '{"selection_id": "th-over-41", "line": 41.5, "american_odds": 105, "provider_timestamp": "2020-01-05T17:30:00Z"}',
        late || '{"provider_timestamp": "2020-01-05T18:05:00Z"}'
    ));
    -- Touchdown scorers have no line; inactive, stale, alternate and post-kickoff prices aren't closes.
    perform public.append_nfl_player_prop_odds(jsonb_build_array(
        base || '{"selection_id": "jj-td", "market_type": "anytime_touchdown_scorer", "market_shape": "scorer", "side": null, "line": null, "american_odds": 120}',
        unusable || '{"selection_id": "jn-1", "is_active": false}',
        unusable || '{"selection_id": "jn-2", "is_stale_pregame_price": true}',
        unusable || '{"selection_id": "jn-3", "provider_timestamp": "2020-01-05T18:05:00Z"}',
        unusable || '{"selection_id": "jn-4", "is_main_line": false, "is_alternate_line": true}'
    ));
    -- FanDuel uses one selection_id for a player's over in every market.
    perform public.append_nfl_player_prop_odds(jsonb_build_array(
        fanduel || '{"market_type": "player_rushing_yards", "line": 60.5}',
        fanduel || '{"market_type": "player_rushing_attempts", "line": 15.5}'
    ));

    assert ops.save_nfl_player_prop_lines('2020-01-05') = 5, 'one row per player, market and book';
    assert ops.save_nfl_player_prop_lines('2020-01-05') = 5, 'rerunning a date adds nothing';
    assert (select count(*) from public.nfl_player_prop_lines where game_date = '2020-01-05') = 5;
    assert not exists (
        select from public.nfl_player_prop_lines
        where game_date = '2020-01-05'
          and (market_type = 'anytime_touchdown_scorer' or selection_name = 'Jalen Nailor')
    ), 'scorer markets and unusable prices are never saved';

    select * into strict saved from public.nfl_player_prop_lines
    where game_date = '2020-01-05' and selection_name = 'Justin Jefferson';
    assert (saved.open_line, saved.open_over_odds, saved.open_under_odds) = (74.5, -115, -105);
    assert (saved.close_line, saved.close_over_odds) = (76.5, 102);
    assert saved.close_under_odds is null and saved.close_under_seen_at is null,
        'a side never seen at the closing line stays null';
    assert (saved.close_seen_at, saved.close_over_seen_at)
        = ('2020-01-05T17:30:00Z'::timestamptz, '2020-01-05T17:30:00Z'::timestamptz);

    select * into strict saved from public.nfl_player_prop_lines
    where game_date = '2020-01-05' and selection_name = 'Jordan Addison';
    assert (saved.close_line, saved.close_over_odds, saved.close_under_odds) = (50.5, -114, -116),
        'a line that bounces back must win over the one in between';
    assert (saved.close_over_seen_at, saved.close_under_seen_at)
        = ('2020-01-05T17:30:00Z'::timestamptz, '2020-01-05T15:00:00Z'::timestamptz),
        'each side keeps its own last-seen time';

    select * into strict saved from public.nfl_player_prop_lines
    where game_date = '2020-01-05' and selection_name = 'T.J. Hockenson';
    assert saved.close_line = 41.5, 'a run confirmed after kickoff must not outrank the pregame close';

    -- A price that arrives after the first save is picked up by the next one.
    perform public.append_nfl_player_prop_odds(jsonb_build_array(
        late || '{"selection_id": "th-over-42", "line": 42.5, "provider_timestamp": "2020-01-05T17:45:00Z"}'
    ));
    perform ops.save_nfl_player_prop_lines('2020-01-05');
    select * into strict saved from public.nfl_player_prop_lines
    where game_date = '2020-01-05' and selection_name = 'T.J. Hockenson';
    assert (saved.open_line, saved.close_line) = (40.5, 42.5), 'rerunning a date updates its rows';

    assert (select array_agg(close_line order by close_line) from public.nfl_player_prop_lines
            where game_date = '2020-01-05' and bookmaker_id = 'fanduel') = array[15.5, 60.5],
        'markets sharing a FanDuel selection_id stay apart';

    assert not has_function_privilege('anon', 'ops.save_nfl_player_prop_lines(date)', 'execute');
    assert not has_table_privilege('anon', 'public.nfl_player_prop_lines', 'select');
    assert not has_table_privilege('authenticated', 'public.nfl_player_prop_lines', 'select');
end;
$$;

rollback;
