"""Command line entry point."""

import argparse
from pathlib import Path

import cv2

from . import assets
from .detect import find_tables, normalize
from .video import Video


def _detect(args: argparse.Namespace) -> int:
    logo, close = assets.load_image("logo.png"), assets.load_image("close.png")
    out = Path(args.out).expanduser() if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    with Video(args.video) as video:
        info = video.info
        print(f"{info.path.name}: {info.width}x{info.height} @ {info.fps:g} fps, {info.duration:.1f}s")
        for t in args.at:
            frame = video.frame_at(t)
            tables = find_tables(frame, logo, close)
            print(f"t={t:g}s: {len(tables)} table(s)")
            annotated = frame.copy()
            for i, table in enumerate(tables):
                flags = []
                if table.clipped(frame.shape):
                    flags.append("clipped")
                if not table.passes_gate():
                    flags.append("BELOW RESOLUTION GATE")
                print(
                    f"  [{i}] x={table.x} y={table.y} {table.width}x{table.height} "
                    f"scale={table.scale:.3f} title-bar={table.c:.3f} logo={table.score:.2f}"
                    + (f"  ({', '.join(flags)})" if flags else "")
                )
                cx, cy, cw, ch = table.canvas
                cv2.rectangle(annotated, (table.x, table.y), (table.x + table.width, table.y + table.height), (0, 255, 255), 2)
                cv2.rectangle(annotated, (cx, cy), (cx + cw, cy + ch), (0, 255, 0), 1)
                if out:
                    cv2.imwrite(str(out / f"t{t:g}_table{i}.png"), normalize(frame, table))
            if out:
                cv2.imwrite(str(out / f"t{t:g}_frame.png"), annotated)
    return 0


def _scan(args: argparse.Namespace) -> int:
    from .title import read_title
    from .tracker import Tracker

    tracker = Tracker(assets.load_image("logo.png"), assets.load_image("close.png"), read_title)
    with Video(args.video) as video:
        info = video.info
        print(f"{info.path.name}: {info.width}x{info.height} @ {info.fps:g} fps, {info.duration:.1f}s")
        step = max(round(info.fps * args.every), 1)
        last = 0.0
        for ts, frame in video.frames(start=args.start, step=step):
            if args.end is not None and ts > args.end:
                break
            last = ts
            for event in tracker.update(ts, frame):
                _print_event(event)
        for event in tracker.finish(last):
            _print_event(event)
    print("tables:")
    for track in tracker.tracks:
        title = track.title
        what = (
            f"{title.name} {title.game} {'/'.join(f'{b:g}' for b in title.blinds)}"
            if title
            else f"unidentified ({track.title_text!r})"
        )
        if title and title.ante:
            what += f" ante {title.ante:g}"
        notes = []
        if title and not title.is_plo5:
            notes.append("skipped: not PLO5")
        if not track.table.passes_gate():
            notes.append("BELOW RESOLUTION GATE")
        print(
            f"  #{track.track_id} {what}  {track.first_seen:.0f}s-{track.closed_at:.0f}s  "
            f"scale {track.table.scale:.3f}" + (f"  ({', '.join(notes)})" if notes else "")
        )
    return 0


def _canvases(video: Video, times: list[float], plo5_only: bool = False):
    """(t, table index, normalized canvas) for every table at each time.

    plo5_only reads each title and drops windows that aren't a PLO5 table (the
    lobby, other games), at the cost of one OCR call per window.
    """
    from .title import read_title

    logo, close = assets.load_image("logo.png"), assets.load_image("close.png")
    for t in times:
        frame = video.frame_at(t)
        for i, table in enumerate(find_tables(frame, logo, close)):
            if not table.passes_gate():
                continue
            if plo5_only:
                _, info = read_title(frame, table)
                if not (info and info.is_plo5):
                    continue
            yield t, i, normalize(frame, table)


def _times(args: argparse.Namespace, duration: float) -> list[float]:
    if args.at:
        return args.at
    return [t * args.every for t in range(int(duration / args.every))]


def _seatmap(args: argparse.Namespace) -> int:
    from . import seatmap

    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    with Video(args.video) as video:
        for t, i, canvas in _canvases(video, _times(args, video.info.duration)):
            seat_map = seatmap.load(args.map) if args.map else seatmap.detect_map(canvas)
            print(f"t={t:g}s table {i}: {seat_map.name if seat_map else 'size unknown'}")
            if seat_map:
                cv2.imwrite(str(out / f"t{t:g}_table{i}_{seat_map.name}.png"), seatmap.draw(canvas, seat_map))
    return 0


def _cards(args: argparse.Namespace) -> int:
    from . import cards
    from .seatmap import BOARD_RANKS, HERO_RANKS

    templates = cards.load_templates()
    out = Path(args.out).expanduser() if args.out else None
    if out:
        out.mkdir(parents=True, exist_ok=True)

    def show(reads: list) -> str:
        return " ".join(
            "--" if r is None else (r.card or r.rank + "?") + ("~" if r.dimmed else "") + ("" if r.confident else "!")
            for r in reads
        )

    with Video(args.video) as video:
        for t, i, canvas in _canvases(video, _times(args, video.info.duration)):
            board, hero = cards.read_board(canvas, templates), cards.read_hero(canvas, templates)
            print(f"t={t:g}s table {i}: board {show(board)} | hero {show(hero)}")
            if out:
                for (x, y, w, h), r in zip(BOARD_RANKS + HERO_RANKS, board + hero, strict=True):
                    colour = (0, 255, 0) if r and r.confident else (0, 0, 255)
                    cv2.rectangle(canvas, (x, y), (x + w - 1, y + h - 1), colour, 1)
                    if r:
                        label = f"{r.card or r.rank + '?'} {r.score:.2f}"
                        cv2.putText(canvas, label, (x, y - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.35, colour, 1)
                cv2.imwrite(str(out / f"t{t:g}_table{i}_cards.png"), canvas)
    print("-- no card, ~ dimmed, ! unsure (low margin or unknown suit)")
    return 0


def _reads(args: argparse.Namespace) -> int:
    import time

    from . import reads

    path = Path(args.out).expanduser() if args.out else reads.cache_dir() / f"{Path(args.video).stem}.jsonl"
    began = time.time()
    n = reads.write(reads.build(args.video, every=args.every_frame, start=args.start, end=args.end), path)
    print(f"{n} rows -> {path} ({time.time() - began:.0f}s)")
    return 0


def _hands(args: argparse.Namespace) -> int:
    from . import corrections, equity, hands, queue, reads

    cache = Path(args.cache).expanduser()
    if not cache.exists():
        cache = reads.cache_dir() / f"{Path(args.cache).stem}.jsonl"
    rows = reads.load(cache)
    video = next((r["video"] for r in rows if r.get("event") == "meta"), cache.stem)
    answers = queue.load(queue.path_for(reads.cache_dir().parent, cache.stem))
    rows, unmatched = queue.apply(rows, answers)
    if answers:
        print(f"answered reads: {len(answers) - len(unmatched)} of {len(answers)} applied")
    for k in unmatched:
        print(f"  answered read {k} matches no cached read (kept in the answers file)")
    found = hands.build(rows)
    path = Path(args.out).expanduser() if args.out else reads.cache_dir().parent / "hands" / cache.name
    binary = None if args.no_equity else equity.find_engine()
    ranking = equity.find_ranking()
    overlay = corrections.load(corrections.path_for(reads.cache_dir().parent, cache.stem))
    orphans: list[str] = []
    run = equity.engine(binary, reads.cache_dir() / "equity.jsonl", ranking) if binary else None

    def annotate(rows: list[dict]) -> None:
        orphans.extend(corrections.apply(rows, overlay))
        if run:
            equity.annotate(rows, run, ranking and equity.ranking_name(ranking))

    rows = hands.write(found, video, path, annotate)
    if overlay:
        print(f"corrections: {len(overlay) - len(orphans)} of {len(overlay)} applied")
    for k in orphans:
        print(f"  correction {k} matches no hand (kept in the corrections file)")
    for row in rows:
        for what in row.get("review", {}).get("skipped", []):
            print(f"  correction {row['review']['key']} not applied: {what}")
    for h in found:
        if args.all or h.problems:
            print(hands.summary(h))
    whole = [h for h in found if not h.incomplete]
    clean = sum(not h.problems for h in whole)
    if binary:
        line = equity.ev_line(rows)
        print(
            f"all-in EV: {line['all_in_pots']} all-in pots; over {line['hands']} hands with a known result, "
            f"hero net {line['hero_net']:+.2f}, all-in EV {line['hero_ev_net']:+.2f}"
        )
        if not ranking:
            print("no equity against a range: set PLO_RANKING to the trainer's pass1.csv")
    elif not args.no_equity:
        print("no equity: build plo-engine's equity command (cargo build --release --bin equity) or set PLO_ENGINE")
    print(f"{len(found)} hands, {len(found) - len(whole)} partly off screen; {clean} of the other {len(whole)} reconcile -> {path}")
    return 0


def _find_video(name: str, given: str | None) -> Path | None:
    import os

    if given:
        path = Path(given).expanduser()
        return path if path.is_file() else None
    dirs = os.environ.get("PLO_REVIEW_VIDEO_DIRS", "~/Poker/Sessions:~/Movies").split(":")
    return next((p for d in dirs if d and name and (p := Path(d).expanduser() / name).is_file()), None)


def _queue(args: argparse.Namespace) -> int:
    import json

    from . import queue, reads

    review = reads.cache_dir().parent
    stem = Path(args.recording).stem
    cache, hands_file = reads.cache_dir() / f"{stem}.jsonl", review / "hands" / f"{stem}.jsonl"
    if not cache.exists() or not hands_file.exists():
        print(f"no cache or hands for {stem}: run plo-review reads and hands first")
        return 1
    rows = reads.load(cache)
    hand_rows = [json.loads(line) for line in hands_file.read_text().splitlines() if line.strip()]
    answers = queue.load(queue.path_for(review, stem))
    name = next((r["video"] for r in rows if r.get("event") == "meta"), "")
    video = _find_video(name, args.video)
    if not video:
        print(f"recording not found: {args.video or name or stem}; listing the queue without crops")
    out = review / "queue" / stem
    q = queue.build(video, rows, hand_rows, answers, out)
    open_items = [i for i in q["items"] if i["answer"] is None]
    hands_in = {i["hand"] for i in open_items if i["hand"]}
    print(f"{len(q['items'])} reads in the queue, {len(open_items)} unanswered, in {len(hands_in)} flagged hands -> {out}")
    for i in open_items[: args.show]:
        read = "nothing read" if i["read"] is None else f"read {i['read']} ({i['agreement']:.0%} agreement)"
        print(f"  {i['key']}  {read}  in {i['hand']}")
    return 0


def _clips(args: argparse.Namespace) -> int:
    import json

    from . import clips, reads

    review = reads.cache_dir().parent
    stem = Path(args.recording).stem
    hands_file = review / "hands" / f"{stem}.jsonl"
    if not hands_file.exists():
        print(f"no hands for {stem}: run plo-review hands first")
        return 1
    rows = [json.loads(line) for line in hands_file.read_text().splitlines() if line.strip()]
    name = rows[0]["video_file"] if rows else ""
    video = _find_video(name, args.video)
    if not video:
        print(f"recording not found: {args.video or name or stem} (pass --video PATH, or set PLO_REVIEW_VIDEO_DIRS)")
        return 1
    out = review / "clips" / stem
    index = clips.make(video, rows, out, every=args.all, top=args.top)
    size = sum(c["bytes"] for c in index["clips"])
    print(
        f"{index['hands_clipped']} of {len(rows)} hands in {len(index['clips'])} clips, "
        f"{size / 1e6:.0f} MB of the recording's {index['source_bytes'] / 1e9:.1f} GB -> {out}"
    )
    if any((review / "expected").glob(f"{stem}*")):
        print("keep this recording: it has expected results, which the tests re-read from it")
    else:
        print("the recording isn't deleted; do that yourself once the clips are checked")
    return 0


def _calibrate(args: argparse.Namespace) -> int:
    import json

    from .calibrate import measure

    with Video(args.video) as video:
        canvases = [c for _, _, c in _canvases(video, _times(args, video.info.duration), plo5_only=True)]
    print(f"{len(canvases)} table canvases")
    if not canvases:
        print("no PLO5 table above the resolution gate at those times")
        return 1
    try:
        draft = measure(
            canvases, assets.load_image("button.png"), assets.load_image("betchip.png"), assets.load_image("backs.png")
        )
    except ValueError as e:
        print(e)
        return 1
    for name, found in draft.pop("clusters").items():
        print(f"{name} (x, y, frames, spread px):")
        for c in found:
            print(f"  {c}")
    print('{\n  "seats": [')
    print(",\n".join(f"    {json.dumps(seat)}" for seat in draft["seats"]))
    print("  ]\n}")
    return 0


def _print_event(event) -> None:
    t = event.track
    where = f"at ({t.table.x},{t.table.y}) scale {t.table.scale:.3f}"
    label = t.name or "?"
    print(f"  {event.ts:8.1f}s  #{t.track_id} {event.kind:<10} {label:<10} {where}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="plo-review")
    sub = parser.add_subparsers(dest="command", required=True)
    detect = sub.add_parser("detect", help="find tables in frames of a recording")
    detect.add_argument("video")
    detect.add_argument("--at", type=float, nargs="+", default=[0.0], help="timestamps in seconds")
    detect.add_argument("--out", help="write annotated frames and normalized tables here (outside the repo)")
    detect.set_defaults(func=_detect)
    scan = sub.add_parser("scan", help="follow tables through a recording and list them")
    scan.add_argument("video")
    scan.add_argument("--every", type=float, default=1.0, help="seconds between sampled frames")
    scan.add_argument("--start", type=float, default=0.0)
    scan.add_argument("--end", type=float)
    scan.set_defaults(func=_scan)
    rd = sub.add_parser("reads", help="decode a recording once and write the frame-reads cache (outside the repo)")
    rd.add_argument("video")
    rd.add_argument("--every-frame", type=int, default=1, help="decode every n-th frame (2 for a 30 fps recording)")
    rd.add_argument("--start", type=float, default=0.0)
    rd.add_argument("--end", type=float)
    rd.add_argument("--out", help="default: <assets>/../cache/<video name>.jsonl")
    rd.set_defaults(func=_reads)
    hd = sub.add_parser("hands", help="rebuild hand histories from a recording's frame-reads cache")
    hd.add_argument("cache", help="the cache file, or the recording's name")
    hd.add_argument("--all", action="store_true", help="print every hand, not only those that don't add up")
    hd.add_argument("--out", help="default: <assets>/../hands/<video name>.jsonl")
    hd.add_argument("--no-equity", action="store_true", help="skip the equity pass (plo-engine)")
    hd.set_defaults(func=_hands)
    qu = sub.add_parser("queue", help="list the dropped reads in flagged hands, with a crop of each, for answering by eye")
    qu.add_argument("recording", help="the recording's name, as its cache is named")
    qu.add_argument("--video", help="the recording, when it isn't in PLO_REVIEW_VIDEO_DIRS")
    qu.add_argument("--show", type=int, default=20, help="how many unanswered reads to print (default 20)")
    qu.set_defaults(func=_queue)
    cl = sub.add_parser("clips", help="cut the hands worth keeping out of a recording, for review without it")
    cl.add_argument("recording", help="the recording's name, as its hands file is named")
    cl.add_argument("--all", action="store_true", help="every hand, not only flagged, all-in, big-pot and noted ones")
    cl.add_argument("--top", type=int, default=10, help="how many of the biggest pots (default 10)")
    cl.add_argument("--video", help="the recording, when it isn't in PLO_REVIEW_VIDEO_DIRS")
    cl.set_defaults(func=_clips)
    for name, func, text in (
        ("seatmap", _seatmap, "draw the seat map on normalized tables, to check it against footage"),
        ("calibrate", _calibrate, "measure seat-map anchors from footage of one table size; prints a draft map"),
        ("cards", _cards, "read board and hero cards on normalized tables; prints reads, --out draws them"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("video")
        p.add_argument("--at", type=float, nargs="+", help="timestamps in seconds (default: every --every s)")
        p.add_argument("--every", type=float, default=30.0)
        if name == "cards":
            p.add_argument("--out", help="write overlays here (outside the repo)")
        if name == "seatmap":
            p.add_argument("--out", required=True, help="write overlays here (outside the repo)")
            p.add_argument("--map", choices=["6max", "8max"], help="default: detect from the avatars")
        p.set_defaults(func=func)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
