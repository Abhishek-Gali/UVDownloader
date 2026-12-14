"""
Interactive & Scripted Workflow CLI.

Supports searching or analyzing series URLs across registered SiteAdapters
(defaulting to `aniwatchtv_ro`), distinguishing Completed vs. Ongoing series,
prompting for automatic watching on ongoing series (`Download new episodes
automatically? [y/N]`), downloading via redirected `download.py`, and polling
active subscriptions.
"""

import argparse
import json
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_PACKAGE_DIR)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from workflow_engine.redirect import activate_workflow_redirection
from workflow_engine.workflows import (
    add_subscription_record,
    check_subscriptions_and_queue,
    collect_known_episode_numbers,
    resolve_adapter,
    run_batch_download_items,
    scan_existing_episodes,
    select_episodes_from_analysis,
    serialize_series_analysis,
)


def _default_downloads_dir() -> str:
    d = os.path.join(_REPO_ROOT, "downloads")
    os.makedirs(d, exist_ok=True)
    return d


def _download_items_batch(
    items: List[Tuple[str, str]],
    base_output_dir: str,
    audio_only: bool = False,
    max_resolution: Optional[int] = 1080,
    workers: int = 4,
    concurrent_fragments: Optional[int] = None,
    force_redownload: bool = False,
    audio_pref: str = "sub",
    browser_mode: str = "auto",
    embed_subtitles: bool = True,
    cancel_event: Optional[threading.Event] = None,
    show_speed: bool = False,
) -> List[Dict[str, Any]]:
    """Execute batch downloads via the shared `run_batch_download_items` orchestrator."""
    last_print = [0.0]

    def _on_speed(snap: Dict[str, float]) -> None:
        if not show_speed:
            return
        now = time.monotonic()
        if (now - last_print[0]) < 2.5:
            return
        mb_s = snap.get("mb_per_sec", 0.0)
        mbps = snap.get("mbps", 0.0)
        active = int(snap.get("active_workers", 0))
        if mb_s > 0:
            last_print[0] = now
            print(f"[Speed] Aggregate: {mb_s:.2f} MB/s ({mbps:.1f} Mbps) across {active} active stream(s)")

    return run_batch_download_items(
        items=items,
        target_dir=base_output_dir or _default_downloads_dir(),
        audio_only=audio_only,
        max_resolution=max_resolution,
        max_workers=workers,
        concurrent_fragments=concurrent_fragments,
        force_redownload=force_redownload,
        embed_subtitles=embed_subtitles,
        cancel_event=cancel_event,
        browser_mode=browser_mode,
        audio_pref=audio_pref,
        speed_callback=_on_speed if show_speed else None,
    )


def _print_analysis_summary(payload: Dict[str, Any]) -> None:
    """Render a concise human-readable analysis summary."""
    status_label = str(payload.get("status", "unknown")).upper()
    print("\n" + "=" * 64)
    print(f"Title:       {payload.get('title')}")
    print(f"Site:        {payload.get('site_id')} (ID: {payload.get('anime_id') or 'N/A'})")
    print(f"Status:      {status_label}")
    print(f"Episodes:    {payload.get('total_episodes', 0)}")
    sub_c = payload.get("sub_count")
    dub_c = payload.get("dub_count")
    if sub_c is not None or dub_c is not None:
        print(f"Audio:       SUB={sub_c if sub_c is not None else '?'} | DUB={dub_c if dub_c is not None else '?'}")
    if payload.get("genres"):
        print(f"Genres:      {', '.join(payload['genres'][:8])}")
    arcs = payload.get("related_arcs") or []
    if arcs:
        print(f"Related:     {len(arcs)} related season(s)/arc(s)")
    print("=" * 64)


def run_watch_loop(
    interval_seconds: float = 300.0,
    base_output_dir: Optional[str] = None,
    audio_only: bool = False,
    max_resolution: Optional[int] = 1080,
    workers: int = 2,
    browser_mode: str = "auto",
    stop_event: Optional[threading.Event] = None,
    max_cycles: Optional[int] = None,
) -> int:
    """Poll active subscriptions periodically until stopped or `max_cycles` reached."""
    ev = stop_event or threading.Event()
    out_dir = base_output_dir or _default_downloads_dir()
    cycles = 0

    def _queue_cb(sub: Dict[str, Any], new_items: List[Tuple[str, str]]) -> str:
        sub_out = sub.get("output_dir") or out_dir
        _download_items_batch(
            new_items,
            base_output_dir=sub_out,
            audio_only=audio_only,
            max_resolution=max_resolution,
            workers=workers,
            audio_pref=sub.get("audio_pref") or "sub",
            browser_mode=browser_mode,
            cancel_event=ev,
        )
        return f"cli-{int(time.time())}"

    while not ev.is_set():
        res = check_subscriptions_and_queue(queue_callback=_queue_cb)
        print(
            f"[Watcher] Checked {res.get('checked', 0)} subscription(s); "
            f"queued {res.get('new_episodes_found', 0)} new episode(s)."
        )
        cycles += 1
        if max_cycles is not None and cycles >= max_cycles:
            break
        if ev.wait(max(1.0, float(interval_seconds))):
            break
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aniwatch_workflow",
        description="Automated series workflow CLI with site adapters & ongoing auto-watch",
    )
    parser.add_argument("target", nargs="?", help="Series/episode URL or search keyword")
    parser.add_argument("--site", default=None, help="Explicit site adapter ID (e.g. aniwatchtv_ro)")
    parser.add_argument("--search", action="store_true", help="Search by keyword and display matches")
    parser.add_argument("--analyze", action="store_true", help="Analyze series and print summary without downloading")
    parser.add_argument("--pick", type=int, default=None, help="1-based index of search result to select")
    parser.add_argument(
        "--scope",
        choices=["all", "season", "range", "single", "none"],
        default="all",
        help="Episode download scope (default: all)",
    )
    parser.add_argument("--season", type=int, default=None, help="Target season number for --scope season")
    parser.add_argument("--range", dest="ep_range", default=None, help="Episode range (e.g. 1-5, 8) for --scope range")
    parser.add_argument("--audio", choices=["sub", "dub"], default="sub", help="Preferred audio track (default: sub)")
    parser.add_argument("--format", dest="fmt", choices=["mp4", "mp3"], default="mp4", help="Output format (default: mp4)")
    parser.add_argument("--resolution", type=int, default=1080, help="Max video height (default: 1080)")
    parser.add_argument("--output", default=None, help="Output base directory")
    parser.add_argument("--workers", type=int, default=4, help="Concurrent episode download workers (default: 4)")
    parser.add_argument(
        "--fragments",
        type=int,
        default=None,
        help="Concurrent HLS fragments per worker (default: auto-scaled up to 16)",
    )
    parser.add_argument(
        "--redownload",
        action="store_true",
        help="Re-download episodes even if matching files already exist in the output folder",
    )
    parser.add_argument(
        "--browser-mode",
        choices=["auto", "http_only", "headless", "visible"],
        default="auto",
        help="Stream extraction mode (default: auto)",
    )
    watch_group = parser.add_mutually_exclusive_group()
    watch_group.add_argument(
        "--auto-watch",
        dest="auto_watch",
        action="store_true",
        default=None,
        help="Automatically subscribe & watch for new episodes if series is ongoing",
    )
    watch_group.add_argument(
        "--no-auto-watch",
        dest="auto_watch",
        action="store_false",
        help="Download current episodes only without subscribing if series is ongoing",
    )
    parser.add_argument(
        "--check-subscriptions",
        action="store_true",
        help="Check all active ongoing subscriptions for new episodes now",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Stay running in foreground polling subscriptions on --interval",
    )
    parser.add_argument("--interval", type=float, default=300.0, help="Polling interval in seconds for --watch")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output structured JSON")
    return parser


def _safe_prompt(prompt_text: str, default: str = "") -> str:
    """Read interactive CLI input gracefully, returning `default` on EOF or interrupt."""
    try:
        return input(prompt_text).strip()
    except (EOFError, KeyboardInterrupt):
        return default


def _resolve_output_dir(args: argparse.Namespace) -> str:
    """Return `--output` if provided, otherwise prompt interactively (or use default)."""
    if args.output:
        os.makedirs(args.output, exist_ok=True)
        return args.output
    default_dir = _default_downloads_dir()
    if args.as_json or not sys.stdin.isatty():
        return default_dir
    chosen = _safe_prompt(f"Download folder [default: {default_dir}]: ", default="").strip().strip('"').strip("'")
    if not chosen:
        return default_dir
    resolved = os.path.abspath(os.path.expanduser(chosen))
    os.makedirs(resolved, exist_ok=True)
    return resolved


def main(argv: Optional[List[str]] = None) -> int:
    activate_workflow_redirection()
    parser = build_parser()
    args = parser.parse_args(argv)

    out_dir = _resolve_output_dir(args)
    audio_only = args.fmt == "mp3"

    if args.check_subscriptions:
        def _cb(sub: Dict[str, Any], new_items: List[Tuple[str, str]]) -> str:
            _download_items_batch(
                new_items,
                base_output_dir=sub.get("output_dir") or out_dir,
                audio_only=audio_only,
                max_resolution=args.resolution,
                workers=args.workers,
                audio_pref=sub.get("audio_pref") or args.audio,
                browser_mode=args.browser_mode,
            )
            return "cli-sub-check"

        summary = check_subscriptions_and_queue(queue_callback=_cb)
        if args.as_json:
            print(json.dumps(summary, indent=2, default=str))
        else:
            print(
                f"Checked {summary['checked']} subscription(s); "
                f"found & processed {summary['new_episodes_found']} new episode(s)."
            )
        if args.watch:
            return run_watch_loop(
                interval_seconds=args.interval,
                base_output_dir=out_dir,
                audio_only=audio_only,
                max_resolution=args.resolution,
                workers=args.workers,
                browser_mode=args.browser_mode,
            )
        return 0

    target = (args.target or "").strip()
    if not target:
        target = _safe_prompt("Enter series URL or search keyword: ")
    if not target:
        print("Error: No target URL or keyword provided.", file=sys.stderr)
        return 1

    adapter = resolve_adapter(target=target, site_id=args.site)
    if adapter is None:
        print(f"Error: No site adapter available for '{target}'.", file=sys.stderr)
        return 1

    is_url = target.lower().startswith(("http://", "https://"))

    if args.search:
        try:
            results = adapter.search(target) or []
        except Exception as exc:
            print(f"Error: Search failed for '{target}': {exc}", file=sys.stderr)
            return 1
        if args.as_json:
            print(json.dumps({"site_id": adapter.site_id, "query": target, "results": results}, indent=2, default=str))
        else:
            if not results:
                print(f"No search results found for '{target}'.")
            for idx, item in enumerate(results, 1):
                print(f"[{idx}] {item.get('title') or item.get('name')} -> {item.get('url')}")
        return 0

    analyze_target = target
    if not is_url:
        try:
            results = adapter.search(target) or []
        except Exception as exc:
            print(f"Error: Search failed for '{target}': {exc}", file=sys.stderr)
            return 1
        if results:
            if args.pick is not None:
                pick_idx = max(1, min(len(results), args.pick)) - 1
            elif len(results) > 1 and not args.as_json and sys.stdin and sys.stdin.isatty():
                print(f"\nSearch results for '{target}':")
                for idx, item in enumerate(results[:15], 1):
                    print(f"  [{idx}] {item.get('title') or item.get('name')} ({item.get('url')})")
                raw_pick = _safe_prompt("Select series number [1]: ")
                pick_idx = (int(raw_pick) - 1) if raw_pick.isdigit() and 1 <= int(raw_pick) <= len(results) else 0
            else:
                pick_idx = 0
            analyze_target = results[pick_idx].get("url") or target

    try:
        analysis = adapter.analyze_series(analyze_target)
    except Exception as exc:
        print(f"Error: Could not analyze series for '{analyze_target}': {exc}", file=sys.stderr)
        return 1
    if analysis is None:
        print(f"Error: Could not analyze series for '{analyze_target}'.", file=sys.stderr)
        return 1

    payload = serialize_series_analysis(analysis)
    if not args.as_json:
        _print_analysis_summary(payload)

    if args.analyze:
        if args.as_json:
            print(json.dumps(payload, indent=2, default=str))
        return 0

    episode_numbers = None
    eff_scope = args.scope
    if args.ep_range:
        from workflow_engine.series_detector import parse_range_string
        max_ep = max((ep["number"] for ep in payload["episodes"]), default=100)
        episode_numbers = parse_range_string(args.ep_range, min_bound=1, max_bound=max_ep)
        if not episode_numbers:
            print(f"Error: Invalid episode range '{args.ep_range}'.", file=sys.stderr)
            return 1
        eff_scope = "range"

    download_items = select_episodes_from_analysis(
        analysis=analysis,
        scope=eff_scope,
        season_number=args.season,
        episode_numbers=episode_numbers,
        series_folder=analysis.title,
    )

    pending_items, skipped_existing = scan_existing_episodes(
        download_items,
        out_dir,
        audio_only=audio_only,
        force_redownload=args.redownload,
    )
    if skipped_existing and not args.as_json:
        skipped_nums = [str(r["episode"]) for r in skipped_existing if r.get("episode") is not None]
        print(
            f"Found {len(skipped_existing)}/{len(download_items)} episode(s) already downloaded in '{out_dir}' "
            f"(skipping {', '.join(skipped_nums[:15])}{'...' if len(skipped_nums) > 15 else ''})."
        )

    subscription = None
    auto_watch = args.auto_watch

    if analysis.is_ongoing:
        if auto_watch is None:
            if args.as_json:
                auto_watch = False
            else:
                ans = _safe_prompt("Download new episodes automatically? [y/N]: ", default="n").lower()
                auto_watch = ans in ("y", "yes")
        if not args.as_json:
            ep_word = "missing" if skipped_existing else "current"
            print(
                f"Ongoing series workflow: downloading {len(pending_items)} {ep_word} episode(s)"
                + (" + enabling auto-watch." if auto_watch else " (one-time download).")
            )
    else:
        auto_watch = False
        if not args.as_json:
            print(f"Completed series workflow: downloading {len(pending_items)} episode(s) directly.")

    if pending_items:
        dl_results = _download_items_batch(
            pending_items,
            base_output_dir=out_dir,
            audio_only=audio_only,
            max_resolution=args.resolution,
            workers=args.workers,
            concurrent_fragments=args.fragments,
            force_redownload=True,
            audio_pref=args.audio,
            browser_mode=args.browser_mode,
            show_speed=not args.as_json,
        )
        dl_results = list(skipped_existing) + list(dl_results)
    else:
        dl_results = list(skipped_existing)

    if analysis.is_ongoing and auto_watch:
        known_nums = collect_known_episode_numbers(analysis)
        subscription = add_subscription_record(
            site_id=analysis.site_id,
            anime_id=str(analysis.anime_id or analysis.title),
            title=analysis.title,
            series_url=analysis.url,
            known_episodes=known_nums,
            status=analysis.status,
            audio_pref=args.audio,
            output_dir=out_dir,
            auto_download=True,
            poster_url=getattr(analysis, "poster_url", None),
        )
        if not args.as_json:
            print(f"Auto-watch subscription registered (ID: {subscription.get('id') or subscription.get('sub_id')}).")

    success_count = sum(1 for r in dl_results if r.get("success"))
    result_doc = {
        "success": True,
        "title": analysis.title,
        "status": analysis.status,
        "is_ongoing": analysis.is_ongoing,
        "is_completed": analysis.is_completed,
        "queued_episodes": len(pending_items),
        "skipped_existing": len(skipped_existing),
        "downloaded_success": success_count,
        "auto_watch_enabled": bool(auto_watch),
        "subscription": subscription,
        "results": dl_results,
    }
    if args.as_json:
        print(json.dumps(result_doc, indent=2, default=str))
    else:
        print(f"Completed {success_count}/{len(download_items)} episode download(s).")

    if args.watch and analysis.is_ongoing and auto_watch:
        return run_watch_loop(
            interval_seconds=args.interval,
            base_output_dir=out_dir,
            audio_only=audio_only,
            max_resolution=args.resolution,
            workers=args.workers,
            browser_mode=args.browser_mode,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
