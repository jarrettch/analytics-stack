"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ArrowLeft, ListChecks } from "lucide-react";
import { NflPropsPanel, openingGame, type NflPropsListGame } from "@repo/ui";

const API = process.env.NEXT_PUBLIC_API_URL ?? "";

type GamesState = { kind: "loading" } | { kind: "error" } | { kind: "ready"; games: NflPropsListGame[] };

const dayOf = (game: NflPropsListGame) =>
  new Date(`${game.date}T12:00:00Z`).toLocaleDateString("en-US", {
    weekday: "long", month: "long", day: "numeric", timeZone: "UTC",
  });

function optionLabel(game: NflPropsListGame): string {
  const when = game.gameStatus === 3 ? "final" : game.gameStatus === 2 ? "live" : game.time;
  return `${game.matchupKey.replace("@", " @ ")}, ${when}${game.hasLines ? "" : game.gameStatus === 1 ? " (no lines yet)" : " (no lines)"}`;
}

export default function PropsPage() {
  const [state, setState] = useState<GamesState>({ kind: "loading" });
  const [gameId, setGameId] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch(`${API}/api/nfl/props/games`)
      .then(async (response) => {
        if (!response.ok) throw new Error(`Props game list returned ${response.status}`);
        const games = (await response.json()) as NflPropsListGame[];
        if (cancelled) return;
        // A shared link names its game. Last week's links fall back to the next game.
        const linked = new URLSearchParams(window.location.search).get("game");
        setGameId((games.find((game) => game.gameId === linked) ?? openingGame(games))?.gameId ?? null);
        setState({ kind: "ready", games });
      })
      .catch((error) => {
        console.error("Failed to load NFL props games:", error);
        if (!cancelled) setState({ kind: "error" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const choose = (id: string) => {
    setGameId(id);
    window.history.replaceState(null, "", `?game=${id}`);
  };
  const games = state.kind === "ready" ? state.games : [];
  const days = [...new Set(games.map(dayOf))];

  return (
    <main className="min-h-screen bg-background px-4 py-6 font-sans">
      <div className="mx-auto max-w-6xl">
        <header className="mb-4">
          <div className="flex flex-wrap items-center gap-3">
            <Link
              href="/"
              aria-label="Back to sports terminal"
              className="grid size-8 shrink-0 place-items-center rounded-md bg-secondary text-muted-foreground transition-colors hover:text-foreground"
            >
              <ArrowLeft className="size-4" />
            </Link>
            <ListChecks className="size-5 shrink-0 text-primary" />
            <h1 className="mr-auto font-sans text-lg font-bold text-foreground">NFL Props at a Glance</h1>
            {games.length > 0 && gameId && (
              <label className="flex items-center gap-2 text-sm text-muted-foreground max-sm:w-full">
                Game
                <select
                  value={gameId}
                  onChange={(event) => choose(event.target.value)}
                  className="h-10 min-w-0 rounded-md border border-border bg-secondary px-2 text-foreground max-sm:flex-1"
                >
                  {days.map((day) => (
                    <optgroup key={day} label={day}>
                      {games.filter((game) => dayOf(game) === day).map((game) => (
                        <option key={game.gameId} value={game.gameId}>{optionLabel(game)}</option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </label>
            )}
          </div>
          <div className="mt-3 h-px w-full bg-border" />
        </header>

        {state.kind === "loading" && (
          <div role="status" className="flex min-h-[60vh] flex-col items-center pt-20 text-sm text-muted-foreground">
            <div className="mb-2 size-4 animate-spin rounded-full border-2 border-primary border-t-transparent" />
            Loading games
          </div>
        )}
        {state.kind === "error" && (
          <p className="py-20 text-center text-sm text-muted-foreground">Couldn&apos;t load this week&apos;s games. Reload the page to try again.</p>
        )}
        {state.kind === "ready" && !gameId && (
          <p className="py-20 text-center text-sm text-muted-foreground">No NFL games this week.</p>
        )}
        {gameId && <NflPropsPanel gameId={gameId} apiBaseUrl={API} />}
      </div>
    </main>
  );
}
