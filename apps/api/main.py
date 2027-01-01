import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from routers import (
    markets,
    mlb,
    mlb_pitcher_k_board,
    nba,
    nba_player_props,
    ncaaf,
    ncaab,
    nfl,
    nfl_player_props,
    nfl_props_page,
    nhl,
    tennis,
    ufc,
    usage,
    wnba,
)
from routers.utils import close_http_client, get_http_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    get_http_client()  # warm the pool so the first request doesn't pay connection cost
    yield
    await close_http_client()


app = FastAPI(title="Analytics Stack API", lifespan=lifespan)

# Use the Env Var suggestion from your notes
_allowed_origins_env = os.getenv("ALLOWED_ORIGINS")
_is_render = bool(os.getenv("RENDER"))
origins = (
    _allowed_origins_env
    or "http://localhost:3001,http://localhost:3002,http://localhost:3003,https://analytics-stack-visualize-nyyuclcon-jarrettchs-projects.vercel.app,https://www.visualize-ev.gg,https://analytics-stack-visualize-ev.vercel.app"
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    # Local dev only (never on Render, and disabled whenever ALLOWED_ORIGINS is set):
    # allow localhost and LAN IPs on any port so bumped Next.js ports and Network URLs work.
    allow_origin_regex=(
        None
        if (_allowed_origins_env or _is_render)
        else r"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+)(:\d+)?$"
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(nba.router)
app.include_router(nba_player_props.router)
app.include_router(mlb.router)
app.include_router(mlb_pitcher_k_board.router)
app.include_router(tennis.router)
app.include_router(nhl.router)
app.include_router(wnba.router)
app.include_router(nfl.router)
app.include_router(nfl_player_props.router)
app.include_router(nfl_props_page.router)
app.include_router(ncaaf.router)
app.include_router(ncaab.router)
app.include_router(ufc.router)
app.include_router(markets.router)
app.include_router(usage.router)


@app.get("/health")
def health_check():
    return {"status": "healthy"}
