import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { getRoster, type SeasonStats } from "../../../src/lib/mlb";

export const revalidate = 21600;

interface PlayerPageProps {
  params: Promise<{ id: string }>;
}

const HITTING = [
  ["G", "gamesPlayed"],
  ["PA", "plateAppearances"],
  ["AVG", "avg"],
  ["OBP", "obp"],
  ["SLG", "slg"],
  ["OPS", "ops"],
  ["H", "hits"],
  ["2B", "doubles"],
  ["3B", "triples"],
  ["HR", "homeRuns"],
  ["R", "runs"],
  ["RBI", "rbi"],
  ["BB", "baseOnBalls"],
  ["SO", "strikeOuts"],
  ["SB", "stolenBases"],
] as const;

const PITCHING = [
  ["G", "gamesPlayed"],
  ["GS", "gamesStarted"],
  ["IP", "inningsPitched"],
  ["ERA", "era"],
  ["WHIP", "whip"],
  ["W", "wins"],
  ["L", "losses"],
  ["SV", "saves"],
  ["HLD", "holds"],
  ["SO", "strikeOuts"],
  ["BB", "baseOnBalls"],
  ["HR", "homeRuns"],
  ["K/9", "strikeoutsPer9Inn"],
  ["BB/9", "walksPer9Inn"],
] as const;

async function findPlayer(params: PlayerPageProps["params"]) {
  const { id } = await params;
  const { players, ...seasons } = await getRoster();
  return { ...seasons, player: players.find((p) => String(p.id) === id) };
}

export async function generateStaticParams() {
  const { players } = await getRoster();
  return players.map((player) => ({ id: String(player.id) }));
}

export async function generateMetadata({
  params,
}: PlayerPageProps): Promise<Metadata> {
  const { player } = await findPlayer(params);
  return { title: player?.name ?? "Player not found" };
}

export default async function PlayerPage({ params }: PlayerPageProps) {
  const { season, percentileSeason, player } = await findPlayer(params);
  if (!player) notFound();

  const facts = [
    player.position,
    player.bats && player.throws
      ? `Bats ${player.bats.toLowerCase()}, throws ${player.throws.toLowerCase()}`
      : null,
    player.height && player.weight
      ? `${player.height}, ${player.weight} lb`
      : null,
    player.age ? `Age ${player.age}` : null,
  ].filter(Boolean);

  return (
    <>
      <Link href="/" className="text-dodger underline underline-offset-4">
        Back to roster
      </Link>

      <div className="mt-6 flex flex-wrap items-end gap-x-8 gap-y-5 border-b border-line pb-8">
        {player.headshot && (
          // MLB's CDN already sizes this, so next/image would only add cost.
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={player.headshot}
            alt=""
            width={144}
            height={216}
            className="h-44 w-auto"
          />
        )}
        <div>
          <h1 className="font-display text-5xl leading-none font-bold text-dodger sm:text-6xl">
            {player.name}
            {player.number && (
              <span className="ml-4 text-number">{player.number}</span>
            )}
          </h1>
          <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-1 text-muted">
            {facts.map((fact) => (
              <li key={fact}>{fact}</li>
            ))}
          </ul>
        </div>
      </div>

      {player.hitting && (
        <StatSection
          title={`${season} hitting`}
          stats={player.hitting}
          percentileSeason={percentileSeason}
          percentile={player.hittingPercentile}
          columns={HITTING}
        />
      )}
      {player.pitching && (
        <StatSection
          title={`${season} pitching`}
          stats={player.pitching}
          percentileSeason={percentileSeason}
          percentile={player.pitchingPercentile}
          columns={PITCHING}
        />
      )}
      {!player.hitting && !player.pitching && (
        <p className="mt-10 text-muted">
          {player.name} didn&apos;t play in the majors in {season}.
        </p>
      )}
    </>
  );
}

function StatSection({
  title,
  stats,
  percentile,
  percentileSeason,
  columns,
}: {
  title: string;
  stats: SeasonStats;
  percentile: number | null;
  percentileSeason: number;
  columns: readonly (readonly [string, string])[];
}) {
  const elsewhere = stats.teams.some((team) => team !== "Los Angeles Dodgers");

  return (
    <section className="mt-10">
      <h2 className="font-display text-3xl font-semibold">{title}</h2>
      <p className="mt-1 text-muted">
        {elsewhere &&
          `With the ${new Intl.ListFormat("en").format(stats.teams)}. `}
        {percentile === null
          ? `Not enough playing time for a ${percentileSeason} xwOBA percentile.`
          : `${percentileSeason} xwOBA percentile: ${percentile}.`}
      </p>
      <dl className="mt-5 grid grid-cols-[repeat(auto-fill,minmax(84px,1fr))] gap-x-4 gap-y-6">
        {columns.map(([label, key]) => (
          <div key={key}>
            <dt className="text-sm text-muted">{label}</dt>
            <dd className="font-display text-3xl font-semibold tabular-nums">
              {stats.line[key] ?? "-"}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
