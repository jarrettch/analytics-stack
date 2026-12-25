# Dodgermetrics

A stats site for Dodgers fans, built with Next.js. Roster and season stats come
from the MLB Stats API, and percentiles from Baseball Savant. Pages refresh
every 6 hours. No environment variables are needed.

From the repository root:

```sh
pnpm install --frozen-lockfile
pnpm --filter dodgermetrics dev    # http://localhost:3000
pnpm --filter dodgermetrics test
```

The plan is in [apps/api/specs/dodgermetrics.md](../api/specs/dodgermetrics.md).
