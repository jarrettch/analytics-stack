-- Run after the NBA props migrations through 20270101010000_match_prop_repeats_per_market.sql
-- against a disposable PostgreSQL database. All fixture observations are rolled back.
begin;

do $$
declare
    observation jsonb := '{
        "collection_id": "test-sweep", "captured_at": "2026-10-24T15:33:00Z",
        "game_date": "2026-10-24", "matchup_key": "MIA@CHA",
        "starts_at": "2026-10-24T22:00:00Z", "provider": "sharpapi",
        "provider_event_id": "nba_heat_hornets_2026-10-24_b3",
        "selection_id": "test-points-over", "bookmaker_id": "draftkings",
        "market_type": "player_points", "stat_category": "points",
        "selection_name": "Bam Adebayo", "selection_raw": "Over",
        "provider_player_name": "Bam Adebayo", "side": "over", "line": 18.5,
        "american_odds": -115, "is_main_line": true, "is_alternate_line": false,
        "is_active": true, "is_stale_pregame_price": false,
        "provider_timestamp": "2026-10-24T15:32:50Z"
    }'::jsonb;
    combo jsonb := observation || '{
        "selection_id": "test-pra-over",
        "market_type": "player_points_+_rebounds_+_assists",
        "stat_category": "points_rebounds_assists", "line": 31.5,
        "combo_check": "passed"
    }'::jsonb;
    next_game jsonb := '{
        "game_date": "2026-10-25", "matchup_key": "MIA@ORL", "starts_at": "2026-10-25T22:00:00Z",
        "provider_event_id": "nba_heat_magic_2026-10-25_b3"
    }'::jsonb;
    batch jsonb;
    rows_before bigint;
begin
    assert public.append_nba_player_prop_odds(jsonb_build_array(observation, observation)) = 1,
        'duplicate observations in one sweep must insert once';
    assert public.append_nba_player_prop_odds(jsonb_build_array(observation)) = 0,
        'replaying a workflow must be idempotent';
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"american_odds": -120}'::jsonb)) = 1,
        'a changed price in a replay must survive';
    -- The selection's latest run is now -120. A later sweep confirming it
    -- extends that run instead of adding a row.
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-next-sweep", "american_odds": -120,
                         "captured_at": "2026-10-24T16:03:00Z",
                         "provider_timestamp": "2026-10-24T16:02:50Z"}'::jsonb)) = 0,
        'an unchanged price in a new sweep must extend the run, not add a row';
    assert (select (last_provider_timestamp, last_captured_at)
                   = ('2026-10-24T16:02:50Z'::timestamptz, '2026-10-24T16:03:00Z'::timestamptz)
            from public.nba_player_prop_odds
            where selection_id = 'test-points-over' and american_odds = -120),
        'the extended run must carry the latest confirmation times';
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-late-replay", "american_odds": -130}'::jsonb)) = 0,
        'an observation older than the recorded run is a replay and must be skipped';
    -- Back to -115 later: a new run, so -115 → -120 → -115 keeps all three.
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-revert-sweep",
                         "captured_at": "2026-10-24T16:33:00Z",
                         "provider_timestamp": "2026-10-24T16:32:50Z"}'::jsonb)) = 1,
        'a price returning to an earlier value must start a new run';
    assert (select count(*) from public.nba_player_prop_odds where selection_id = 'test-points-over') = 3,
        'each change is one row';
    -- Any state change starts a run, not just price: here the stale flag.
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-stale-sweep", "is_stale_pregame_price": true,
                         "captured_at": "2026-10-24T17:03:00Z",
                         "provider_timestamp": "2026-10-24T17:02:50Z"}'::jsonb)) = 1,
        'a provider state change at the same price must start a new run';

    -- FanDuel uses one selection_id for a player's over in every market and game.
    -- Each market keeps its own latest run, so neither hides the other's repeat.
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"selection_id": "test-shared", "bookmaker_id": "fanduel"}'::jsonb,
        observation || '{"selection_id": "test-shared", "bookmaker_id": "fanduel",
                         "market_type": "player_rebounds", "stat_category": "rebounds", "line": 9.5}'::jsonb)) = 2;
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"collection_id": "test-shared-sweep", "selection_id": "test-shared", "bookmaker_id": "fanduel",
                         "captured_at": "2026-10-24T16:03:00Z", "provider_timestamp": "2026-10-24T16:02:50Z"}'::jsonb,
        observation || '{"collection_id": "test-shared-sweep", "selection_id": "test-shared", "bookmaker_id": "fanduel",
                         "market_type": "player_rebounds", "stat_category": "rebounds", "line": 9.5, "american_odds": -125,
                         "captured_at": "2026-10-24T16:03:00Z", "provider_timestamp": "2026-10-24T16:02:50Z"}'::jsonb)) = 1,
        'with a shared selection_id, only the market that changed adds a row';
    assert (select last_provider_timestamp from public.nba_player_prop_odds
            where selection_id = 'test-shared' and market_type = 'player_points') = '2026-10-24T16:02:50Z',
        'the unchanged market extends its own run';
    -- Tomorrow's game, already listed: neither game hides the other's repeat.
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || next_game || '{"selection_id": "test-shared", "bookmaker_id": "fanduel",
                         "collection_id": "test-two-games", "captured_at": "2026-10-24T16:33:00Z",
                         "provider_timestamp": "2026-10-24T16:32:50Z"}'::jsonb)) = 1;
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        observation || '{"selection_id": "test-shared", "bookmaker_id": "fanduel",
                         "collection_id": "test-two-games-next", "captured_at": "2026-10-24T17:03:00Z",
                         "provider_timestamp": "2026-10-24T17:02:50Z"}'::jsonb,
        observation || next_game || '{"selection_id": "test-shared", "bookmaker_id": "fanduel",
                         "collection_id": "test-two-games-next", "captured_at": "2026-10-24T17:03:00Z",
                         "provider_timestamp": "2026-10-24T17:02:55Z"}'::jsonb)) = 0,
        'a selection_id shared by two games must extend both runs';

    -- combo_check: required and constrained on combos, forbidden on singles.
    assert public.append_nba_player_prop_odds(jsonb_build_array(
        combo,
        combo || '{"selection_id": "test-pra-failed", "combo_check": "failed"}'::jsonb,
        combo || '{"selection_id": "test-pra-unchecked", "combo_check": "unchecked"}'::jsonb)) = 3,
        'combo rows store passed, failed and unchecked outcomes';
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            combo || '{"selection_id": "combo-no-check", "combo_check": null}'::jsonb));
        raise exception 'expected combo without combo_check to fail';
    exception when check_violation then null;
    end;
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            combo || '{"selection_id": "combo-bad-check", "combo_check": "maybe"}'::jsonb));
        raise exception 'expected an unknown combo_check value to fail';
    exception when check_violation then null;
    end;
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "single-with-check", "combo_check": "passed"}'::jsonb));
        raise exception 'expected combo_check on a single-stat market to fail';
    exception when check_violation then null;
    end;

    -- Shape: every row is a line with a side, in a known market and book.
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "no-line", "line": null}'::jsonb));
        raise exception 'expected a null line to fail';
    exception when not_null_violation then null;
    end;
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "bad-side", "side": "home"}'::jsonb));
        raise exception 'expected a non over/under side to fail';
    exception when check_violation then null;
    end;
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "bad-market", "market_type": "first_basket"}'::jsonb));
        raise exception 'expected an unlisted market to fail';
    exception when check_violation then null;
    end;
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "bad-book", "bookmaker_id": "betmgm"}'::jsonb));
        raise exception 'expected an unlisted book to fail';
    exception when check_violation then null;
    end;

    select count(*) into rows_before from public.nba_player_prop_odds;
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation || '{"selection_id": "valid-before-invalid"}'::jsonb,
            observation || '{"selection_id": null}'::jsonb));
        raise exception 'expected required selection_id failure';
    exception when not_null_violation then null;
    end;
    assert (select count(*) from public.nba_player_prop_odds) = rows_before,
        'a bad row must roll back all other rows in its batch';
    begin
        perform public.append_nba_player_prop_odds(jsonb_build_array(
            observation, observation || '{"collection_id": "other-sweep"}'::jsonb));
        raise exception 'expected mixed collections to fail';
    exception when raise_exception then
        if sqlerrm <> 'one collection per insert is required' then raise; end if;
    end;

    select jsonb_agg(observation || jsonb_build_object('selection_id', 'bulk-' || n))
    into batch from generate_series(1, 2300) as n;
    assert public.append_nba_player_prop_odds(batch) = 2300,
        'large sweeps must return an exact scalar count';

    begin
        update public.nba_player_prop_odds set american_odds = 100
        where collection_id = 'test-sweep';
        raise exception 'update unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nba_player_prop_odds is append-only' then raise; end if;
    end;
    update public.nba_player_prop_odds
    set last_provider_timestamp = '2026-10-24T18:00:00Z', last_captured_at = '2026-10-24T18:00:10Z'
    where collection_id = 'test-stale-sweep';
    begin
        update public.nba_player_prop_odds
        set last_provider_timestamp = '2026-10-24T17:30:00Z', last_captured_at = '2026-10-24T17:30:10Z'
        where collection_id = 'test-stale-sweep';
        raise exception 'moving a run''s last-seen time backwards unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nba_player_prop_odds is append-only' then raise; end if;
    end;
    begin
        update public.nba_player_prop_odds
        set american_odds = 100, last_provider_timestamp = '2026-10-24T19:00:00Z',
            last_captured_at = '2026-10-24T19:00:10Z'
        where collection_id = 'test-stale-sweep';
        raise exception 'changing a price alongside last-seen times unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nba_player_prop_odds is append-only' then raise; end if;
    end;
    begin
        delete from public.nba_player_prop_odds where collection_id = 'test-sweep';
        raise exception 'delete unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nba_player_prop_odds is append-only' then raise; end if;
    end;
    begin
        truncate public.nba_player_prop_odds;
        raise exception 'truncate unexpectedly succeeded';
    exception when raise_exception then
        if sqlerrm <> 'nba_player_prop_odds is append-only' then raise; end if;
    end;

    assert (select relrowsecurity from pg_class where oid = 'public.nba_player_prop_odds'::regclass),
        'row level security must be enabled';
    assert not has_function_privilege('anon', 'public.append_nba_player_prop_odds(jsonb)', 'execute'),
        'anonymous callers must not execute the insert function';
    assert not has_function_privilege('authenticated', 'public.append_nba_player_prop_odds(jsonb)', 'execute'),
        'authenticated clients must not execute the insert function';
    assert has_function_privilege('service_role', 'public.append_nba_player_prop_odds(jsonb)', 'execute'),
        'the service role must be able to append observations';
    assert (select relrowsecurity from pg_class where oid = 'public.nba_player_prop_latest'::regclass),
        'row level security must be enabled on the latest-run table';
    assert not has_table_privilege('anon', 'public.nba_player_prop_latest', 'select'),
        'anonymous callers must not read the latest-run table';
    assert has_function_privilege('service_role',
               'public.nba_player_prop_state(public.nba_player_prop_odds)', 'execute'),
        'the append runs as its caller, so service_role must execute the state function';
    assert has_table_privilege('service_role', 'public.nba_player_prop_latest', 'select, insert, update, delete'),
        'the append runs as its caller, so service_role must read and write the latest-run table';
    assert not has_function_privilege('anon',
               'public.nba_player_prop_state(public.nba_player_prop_odds)', 'execute'),
        'anonymous callers must not execute the state function';
end;
$$;

rollback;
