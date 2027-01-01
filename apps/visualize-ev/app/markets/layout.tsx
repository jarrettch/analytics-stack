import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Market Volume Treemap | Visualize EV",
  description:
    "Live prediction market sports volume treemap with per-game drill-down into spreads, totals, and props.",
};

export default function MarketsLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return children;
}
