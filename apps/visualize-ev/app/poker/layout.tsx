import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "PLO5 Preflop Rankings | Visualize EV",
  description:
    "Every PLO5 starting hand ranked by simulated equity and nut frequency against random or top-X% opponents, 2 to 6 players. A study tool.",
};

export default function PokerLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return children;
}
