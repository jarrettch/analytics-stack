-- Overnight collectors (03:00 ET fetch-tomorrow-odds and 04:30 ET
-- settle-mlb-pitcher-ks) still failed Wake Render with 429 on 2026-12-20
-- while Render was asleep outside the 08:00-22:50 ET keepalive window, while
-- every run inside the warm window succeeded with zero 429s.
--
-- Expand render-keepalive to skip only ET hours 5 and 6 (05:00-06:50 ET, when
-- zero collectors run). That leaves Render asleep ~2 hours/day (~682 hours in
-- a 31-day month vs Render's 750 free instance-hours cap) and gives 7 wake
-- attempts (07:00-08:00 ET) before the 08:07 props tick.
--
-- UTC hour 10 is always inside ET hours 5..6 (06:00 EDT / 05:00 EST), so it
-- is omitted from the cron expression.
do $$
begin
    if not exists (select from vault.secrets where name = 'api_url') then
        raise exception 'vault secret api_url is missing; not scheduling render-keepalive';
    end if;

    perform cron.schedule(
        'render-keepalive',
        '*/10 0,1,2,3,4,5,6,7,8,9,11,12,13,14,15,16,17,18,19,20,21,22,23 * * *',
        $job$select ops.ping_render(array[0, 1, 2, 3, 4, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23])$job$
    );
end;
$$;
