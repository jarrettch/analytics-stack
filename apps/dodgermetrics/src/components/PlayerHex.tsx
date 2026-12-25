interface PlayerHexProps {
  name: string;
  number: string | null;
  playerId: number;
  /** Without a photo, the hex shows the jersey number. */
  imageUrl: string | null;
  position: string;
  /** 1-99, or null when the player doesn't qualify. */
  percentile: number | null;
}

// Six points around a circle
const HEX_POINTS = "50,2 91.6,26 91.6,74 50,98 8.4,74 8.4,26";

// Savant's convention: red is good, blue is poor.
function ringColor(percentile: number | null) {
  if (percentile === null) return "#8a99a8";
  if (percentile >= 67) return "#c8102e";
  if (percentile >= 34) return "#8a99a8";
  return "#2f7fc1";
}

export const PlayerHex = ({
  name,
  number,
  playerId,
  imageUrl,
  position,
  percentile,
}: PlayerHexProps) => (
  <div className="group flex flex-col items-center text-center">
    <svg viewBox="0 0 100 100" className="size-28" aria-hidden="true">
      <defs>
        <clipPath id={`hexClip-${playerId}`}>
          <polygon points={HEX_POINTS} />
        </clipPath>
      </defs>
      <polygon points={HEX_POINTS} fill="#f1f5f9" />
      {imageUrl ? (
        <image
          href={imageUrl}
          x="0"
          y="0"
          height="100"
          width="100"
          clipPath={`url(#hexClip-${playerId})`}
          preserveAspectRatio="xMidYMin slice"
        />
      ) : (
        <text
          x="50"
          y="52"
          textAnchor="middle"
          dominantBaseline="central"
          className="font-display font-bold"
          fontSize="46"
          fill="#c8102e"
        >
          {number ?? "–"}
        </text>
      )}
      <polygon
        points={HEX_POINTS}
        fill="none"
        stroke={ringColor(percentile)}
        strokeWidth="3.5"
        strokeDasharray={percentile === null ? "4 4" : undefined}
      />
    </svg>
    <p className="mt-2 leading-tight font-semibold group-hover:underline">
      {name}
    </p>
    <p className="mt-1 text-sm text-muted">
      {imageUrl && number && (
        <span className="font-semibold text-number">{number} </span>
      )}
      {position}
    </p>
    {percentile !== null && (
      <p className="text-sm text-muted">
        xwOBA <span className="font-semibold text-ink">{percentile}</span>
      </p>
    )}
  </div>
);
