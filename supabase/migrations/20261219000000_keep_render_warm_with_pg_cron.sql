-- Render's free web service sleeps after 15 minutes without inbound requests.
-- On 2026-12-18 and 12-19, seven collector workflows failed in `Wake Render`
-- with HTTP 429 or 503 during peak afternoon hours (20:00-23:40 UTC) before
-- reaching uvicorn. See apps/api/specs/espn_403s.md.
--
-- Ping /health every 10 minutes during the daytime collection window
-- (08:00-22:50 ET, 15 hours/day -> ~480 hours/month vs Render's 750 free
-- instance hours/month cap) so the service stays warm across every props and
-- odds tick instead of cold-starting under peak load.
--
-- Rerunning this migration is safe: scheduling by name replaces the job.
-- Apply in the Supabase SQL editor (or via `supabase db push`).
create or replace function ops.ping_render(et_hours integer[] default null)
returns bigint
language plpgsql
set search_path = ''
as $$
begin
    if not ops.in_et_hours(now(), et_hours) then
        return null;
    end if;

    -- 30s timeout absorbs a cold wake on the first ping of the day (08:00 ET);
    -- warm pings finish in ~50ms. Responses land in net._http_response.
    return net.http_get(
        url := 'https://analytics-stack.onrender.com/health',
        headers := jsonb_build_object(
            'User-Agent', 'analytics-stack-pg-cron'
        ),
        timeout_milliseconds := 30000
    );
end;
$$;

revoke all on function ops.ping_render(integer[]) from public, anon, authenticated;

-- 08:00 ET warms Render before the 08:07 props tick; 22:50 ET keeps it warm
-- through the final 22:37 props sweep. Overnight collectors (03:00, 04:30 ET)
-- run outside peak hours and still use their own Wake Render step.
select cron.schedule(
    'render-keepalive',
    '*/10 * * * *',
    $job$select ops.ping_render(array[8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22])$job$
);
