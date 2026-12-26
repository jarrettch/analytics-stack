import Link from "next/link";
import { PlayerHex } from "../src/components/PlayerHex";
import { getRoster, groupPlayers } from "../src/lib/mlb";

export const revalidate = 21600;

export default async function Page() {
  const { percentileSeason, players } = await getRoster();

  return (
    <>
      <Link
        href="/stories/royce-lewis"
        className="mb-12 block max-w-2xl border-l-4 border-number pl-5"
      >
        <span className="text-sm text-muted">Player deep dive</span>
        <span className="mt-1 block font-display text-3xl font-semibold text-dodger underline-offset-4 hover:underline">
          Royce Lewis already found his 2023 bat speed. Now he has to hit a
          slider.
        </span>
      </Link>

      <h1 className="font-display text-5xl font-bold text-dodger">
        40-man roster
      </h1>
      <p className="mt-3 max-w-2xl text-muted">
        The number under each name is the player&apos;s {percentileSeason} xwOBA
        percentile across MLB, where 99 is best for hitters and pitchers alike.
        A dashed outline means they didn&apos;t play enough to qualify.
      </p>

      {groupPlayers(players).map((group) => (
        <section key={group.title} className="mt-12">
          <h2 className="border-b border-line pb-2 font-display text-2xl font-semibold">
            {group.title}
          </h2>
          <ul className="mt-5 grid grid-cols-[repeat(auto-fill,minmax(130px,1fr))] gap-x-2 gap-y-7">
            {group.players.map((player) => (
              <li key={player.id}>
                <Link href={`/player/${player.id}`} className="block">
                  <PlayerHex
                    playerId={player.id}
                    name={player.name}
                    number={player.number}
                    position={player.position}
                    imageUrl={player.headshot}
                    percentile={
                      player.hittingPercentile ?? player.pitchingPercentile
                    }
                  />
                </Link>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
