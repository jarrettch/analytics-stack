-- Run after the NFL props migrations through 20270101010000_match_prop_repeats_per_market.sql
-- against a disposable PostgreSQL database. All fixture observations are rolled back.
begin;

do $$
declare
    observation jsonb := '{
        "collection_id": "test-sweep", "captured_at": "2026-09-20T16:00:00Z",
        "game_date": "2026-09-20", "matchup_key": "MIN@CHI",
        "starts_at": "2026-09-20T17:00:00Z", "provider": "sharpapi",
        "provider_event_id": "book-event", "selection_id": "test-defense",
        "bookmaker_id": "draftkings", "market_type": "anytime_touchdown_scorer",
        "market_shape": "scorer", "selection_name": "MIN Vikings D/ST",
        "selection_raw": "MIN Vikings D/ST", "provider_player_name": "Anytime TD",
        "line": null, "side": null, "american_odds": 500,
        "is_main_line": true, "is_alternate_line": false, "is_active": true,
        "is_stale_pregame_price": false, "provider_timestamp": "2026-09-20T15:59:00Z"
    }'::jsonb;
    shared jsonb := observation || '{
        "selection_id": "test-shared", "bookmaker_id": "fanduel",
        "market_type": "player_receiving_yards", "market_shape": "line",
        "selection_name": "Justin Jefferson", "selection_raw": "Over",
        "provider_player_name": "Justin Jefferson", "side": "over", "line": 74.5
    }'::jsonb;
    next_game jsonb := '{
        "game_date": "2026-09-24", "matchup_key": "MIN@DET", "starts_at": "2026-09-25T00:15:00Z",
        "provider_event_id": "next-book-event"
    }'::jsonb;
    batch jsonb;
    inserted integer;
    rows_before bigint;
begin
    inserted := public.append_nfl_player_prop_odds(jsonb_build_array(observation, observation));
    assert inserted = 1, 'scorer duplicates with null lines must insert once';
    assert public.append_nfl_player_prop_odds(jsonb_build_array(observation)) = 0,
        'replaying a workflow must be idempotent';
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        observation || '{"american_odds": 550}'::jsonb)) = 1,
        'a changed price in a replay must survive';
    -- Scorer rows have null line and side; the repeat check must still match.
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-next-sweep", "american_odds": 550,
                         "captured_at": "2026-09-20T16:30:00Z",
                         "provider_timestamp": "2026-09-20T16:29:00Z"}'::jsonb)) = 0,
        'an unchanged price in a new sweep must extend the run, not add a row';
    assert (select last_provider_timestamp = '2026-09-20T16:29:00Z'::timestamptz
            from public.nfl_player_prop_odds
            where selection_id = 'test-defense' and american_odds = 550),
        'the extended run must carry the latest confirmation time';
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-revert-sweep",
                         "captured_at": "2026-09-20T16:45:00Z",
                         "provider_timestamp": "2026-09-20T16:44:00Z"}'::jsonb)) = 1,
        'a price returning to an earlier value must start a new run';

    -- FanDuel uses one selection_id for a player's over in every market and game.
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        shared, shared || '{"market_type": "player_receptions", "line": 5.5}'::jsonb)) = 2;
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        shared || '{"collection_id": "test-shared-sweep", "captured_at": "2026-09-20T16:30:00Z",
                    "provider_timestamp": "2026-09-20T16:29:00Z"}'::jsonb,
        shared || '{"collection_id": "test-shared-sweep", "captured_at": "2026-09-20T16:30:00Z",
                    "provider_timestamp": "2026-09-20T16:29:00Z", "market_type": "player_receptions",
                    "line": 6.5}'::jsonb)) = 1,
        'with a shared selection_id, only the market that changed adds a row';
    assert (select last_provider_timestamp from public.nfl_player_prop_odds
            where selection_id = 'test-shared' and market_type = 'player_receiving_yards') = '2026-09-20T16:29:00Z',
        'the unchanged market extends its own run';
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        shared || '{"collection_id": "test-two-games", "captured_at": "2026-09-20T16:35:00Z",
                    "provider_timestamp": "2026-09-20T16:34:00Z"}'::jsonb,
        shared || next_game || '{"collection_id": "test-two-games", "captured_at": "2026-09-20T16:35:00Z",
                                 "provider_timestamp": "2026-09-20T16:34:05Z"}'::jsonb)) = 1;
    assert public.append_nfl_player_prop_odds(jsonb_build_array(
        shared || '{"collection_id": "test-two-games-next", "captured_at": "2026-09-20T16:40:00Z",
                    "provider_timestamp": "2026-09-20T16:39:00Z"}'::jsonb,
        shared || next_game || '{"collection_id": "test-two-games-next", "captured_at": "2026-09-20T16:40:00Z",
                                 "provider_timestamp": "2026-09-20T16:39:05Z"}'::jsonb)) = 0,
        'a selection_id shared by two games must extend both runs';

    select count(*) into rows_before from public.nfl_player_prop_odds;
    begin
        perform public.append_nfl_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "valid-before-invalid"}'::jsonb,
            observation || '{"selection_id": null}'::jsonb));
        raise exception 'expected required selection_id failure';
    exception when not_null_violation then null;
    end;
    assert (select count(*) from public.nfl_player_prop_odds) = rows_before,
        'a bad row must roll back all other rows in its batch';

    begin
        perform public.append_nfl_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "bad-shape", "side": "over"}'::jsonb));
        raise exception 'expected scorer shape check failure';
    exception when check_violation then null;
    end;
    begin
        perform public.append_nfl_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "bad-line", "market_shape": "line"}'::jsonb));
        raise exception 'expected line shape check failure';
    exception when check_violation then null;
    end;

    select jsonb_agg(observation || jsonb_build_object('selection_id', 'bulk-' || n))
    into batch from generate_series(1, 2300) as n;
    assert public.append_nfl_player_prop_odds(batch) = 2300,
        'large sweeps must return an exact scalar count';

    begin
        update public.nfl_player_prop_odds set american_odds = 600
        where collection_id = 'test-sweep';
        raise exception 'update unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nfl_player_prop_odds is append-only' then raise; end if;
    end;
    begin
        update public.nfl_player_prop_odds
        set last_provider_timestamp = '2026-09-20T16:00:00Z', last_captured_at = '2026-09-20T16:00:30Z'
        where collection_id = 'test-next-sweep' or (selection_id = 'test-defense' and american_odds = 550);
        raise exception 'moving a run''s last-seen time backwards unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nfl_player_prop_odds is append-only' then raise; end if;
    end;
    begin
        delete from public.nfl_player_prop_odds where collection_id = 'test-sweep';
        raise exception 'delete unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nfl_player_prop_odds is append-only' then raise; end if;
    end;
    begin
        truncate public.nfl_player_prop_odds;
        raise exception 'truncate unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nfl_player_prop_odds is append-only' then raise; end if;
    end;

    assert (select relrowsecurity from pg_class where oid = 'public.nfl_player_prop_odds'::regclass),
        'row level security must be enabled';
    assert not has_function_privilege('anon', 'public.append_nfl_player_prop_odds(jsonb)', 'execute'),
        'anonymous callers must not execute the insert function';
    assert not has_function_privilege('authenticated', 'public.append_nfl_player_prop_odds(jsonb)', 'execute'),
        'authenticated clients must not execute the insert function';
    assert has_function_privilege('service_role', 'public.append_nfl_player_prop_odds(jsonb)', 'execute'),
        'the service role must be able to append observations';
    assert (select relrowsecurity from pg_class where oid = 'public.nfl_player_prop_latest'::regclass),
        'row level security must be enabled on the latest-run table';
    assert not has_table_privilege('anon', 'public.nfl_player_prop_latest', 'select'),
        'anonymous callers must not read the latest-run table';
    assert has_function_privilege('service_role',
               'public.nfl_player_prop_state(public.nfl_player_prop_odds)', 'execute'),
        'the append runs as its caller, so service_role must execute the state function';
    assert has_table_privilege('service_role', 'public.nfl_player_prop_latest', 'select, insert, update, delete'),
        'the append runs as its caller, so service_role must read and write the latest-run table';
    assert not has_function_privilege('anon',
               'public.nfl_player_prop_state(public.nfl_player_prop_odds)', 'execute'),
        'anonymous callers must not execute the state function';
end;
$$;

rollback;
