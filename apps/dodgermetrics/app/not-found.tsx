import Link from "next/link";

export default function NotFound() {
  return (
    <>
      <h1 className="font-display text-5xl font-bold text-dodger">
        Page not found
      </h1>
      <p className="mt-3 text-muted">
        If you were looking for a player, they may no longer be on the 40-man.
      </p>
      <Link
        href="/"
        className="mt-6 inline-block text-dodger underline underline-offset-4"
      >
        See the current roster
      </Link>
    </>
  );
}
