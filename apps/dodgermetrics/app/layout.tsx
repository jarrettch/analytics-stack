import type { Metadata } from "next";
import { Barlow_Condensed } from "next/font/google";
import localFont from "next/font/local";
import Link from "next/link";
import "./globals.css";

const geistSans = localFont({
  src: "./fonts/GeistVF.woff",
  variable: "--font-geist-sans",
});
const barlow = Barlow_Condensed({
  subsets: ["latin"],
  weight: ["600", "700"],
  variable: "--font-barlow",
});

export const metadata: Metadata = {
  metadataBase: new URL("https://dodgermetricsv2.vercel.app"),
  title: { default: "Dodgermetrics", template: "%s | Dodgermetrics" },
  description: "Dodgers player stats and Statcast numbers, updated daily.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${geistSans.variable} ${barlow.variable}`}>
      <body className="flex min-h-screen flex-col">
        <header className="bg-dodger text-white">
          <div className="mx-auto max-w-6xl px-5 py-4">
            <Link href="/" className="font-display text-3xl font-bold">
              Dodgermetrics
            </Link>
          </div>
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-5 py-10">
          {children}
        </main>
        <footer className="border-t border-line">
          <p className="mx-auto max-w-6xl px-5 py-6 text-sm text-muted">
            Data from the MLB Stats API and Baseball Savant. An independent fan
            site, not affiliated with the Los Angeles Dodgers or MLB.
          </p>
        </footer>
      </body>
    </html>
  );
}
