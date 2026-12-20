-- Render's free web service sleeps after 15 minutes without inbound requests.
-- On 2026-12-18 and 12-19, seven collector workflows failed in `Wake Render`
-- with HTTP 429 or 503 during peak afternoon hours (20:00-23:40 UTC) before
-- reaching uvicorn. See apps/api/specs/espn_403s.md.
--
-- Manual step, once per project, never committed (matches secrets.API_URL in
-- GitHub Actions):
--   select vault.create_secret('https://analytics-stack.onrender.com', 'api_url');
--
-- Ping /health every 10 minutes during the daytime collection window
-- (08:00-22:50 ET, ~15 hours/day -> ~485 hours/month vs Render's 750 free
-- instance hours/month cap) so the service stays warm across every props and
-- odds tick instead of cold-starting under peak load.
--
-- Rerunning this migration is safe: scheduling by name replaces each job.
-- Apply in the Supabase SQL editor (or via `supabase db push`).
create or replace function ops.ping_render(et_hours integer[] default null)
returns bigint
language plpgsql
set search_path = ''
as $$
declare
    api_url text;
begin
    if not ops.in_et_hours(now(), et_hours) then
        return null;
    end if;

    select decrypted_secret into api_url
    from vault.decrypted_secrets
    where name = 'api_url';
    if api_url is null then
        raise exception 'vault secret api_url is missing';
    end if;

    -- 30s timeout absorbs a cold wake on the first ping of the day (08:00 ET);
    -- warm pings finish in ~50ms. Responses land in net._http_response (which
    -- pg_net prunes automatically after 6 hours).
    return net.http_get(
        url := rtrim(api_url, '/') || '/health',
        headers := jsonb_build_object(
            'User-Agent', 'analytics-stack-pg-cron'
        ),
        timeout_milliseconds := 30000
    );
end;
$$;

revoke all on function ops.ping_render(integer[]) from public, anon, authenticated;

do $$
begin
    if not exists (select from vault.secrets where name = 'api_url') then
        raise exception 'vault secret api_url is missing; not scheduling render-keepalive';
    end if;

    -- 08:00 ET warms Render before the 08:07 props tick; 22:50 ET keeps it warm
    -- through the final 22:37 props sweep. UTC hours 12..23 and 0..3 cover
    -- 08:00-22:50 ET across both EST (UTC-5) and EDT (UTC-4) without firing
    -- overnight no-op rows into cron.job_run_details.
    perform cron.schedule(
        'render-keepalive',
        '*/10 0,1,2,3,12,13,14,15,16,17,18,19,20,21,22,23 * * *',
        $job$select ops.ping_render(array[8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22])$job$
    );

    -- Prune cron.job_run_details daily (09:00 UTC = 4am/5am ET) so frequent
    -- keepalive rows don't grow unbounded against the free-plan storage cap.
    perform cron.schedule(
        'prune-cron-job-run-details',
        '0 9 * * *',
        $job$delete from cron.job_run_details where end_time < now() - interval '7 days'$job$
    );
end;
$$;
