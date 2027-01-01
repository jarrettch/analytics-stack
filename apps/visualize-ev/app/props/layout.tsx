import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "NFL Props at a Glance | Visualize EV",
  description:
    "Every player's current NFL prop line next to the last 10 results, each week's closing line and what the opposing defense allows.",
};

export default function PropsLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return children;
}
