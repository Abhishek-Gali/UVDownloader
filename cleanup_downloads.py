#!/usr/bin/env python3
"""
Cleanup script for incomplete video downloads
"""
import os
import re
import time
import fnmatch

# While downloading separate video+audio streams, yt-dlp writes one
# intermediate file per stream, named "<title> [<id>].f<format_id>.<ext>".
# A completed merge removes them, so any that survive are leftovers from
# an interrupted run and are not playable downloads.
#
# Matched by name rather than by glob: a pattern such as "*.f*.mp4" also
# matches an ordinary title containing dots, e.g. "my.favourite.mp4".
# Two or more digits keeps every format id YouTube actually serves
# (18, 140, 251, 313, ...) while leaving a title like "Track.f1.mp3" alone.
INTERMEDIATE_STREAM = re.compile(r"\.f\d{2,}\.[A-Za-z0-9]+$")

MEDIA_EXTENSIONS = ('.mp4', '.mp3', '.mkv', '.webm', '.m4a', '.mov')

CLEANUP_PATTERNS = (
    "*.part",
    "*.ytdl",
    "*.temp",
    "*.part-Frag*",
)


def _remove(file_path: str, removed: list) -> None:
    """Delete one file, recording its name or reporting the failure."""

    try:
        os.remove(file_path)
        removed.append(os.path.basename(file_path))
        print(f"🗑️  Removed: {os.path.basename(file_path)}")

    except OSError as error:
        print(f"❌ Failed to remove {file_path}: {error}")


def cleanup_incomplete_downloads(downloads_dir="downloads", min_age_seconds: float = 0.0):
    """
    Clean up incomplete downloads: partial files (.part, .ytdl, .temp)
    and orphaned per-stream intermediates left by an interrupted merge.

    Args:
        downloads_dir (str): Directory to clean
        min_age_seconds (float): Skip files modified more recently than this
            threshold so active downloads are never deleted mid-flight.

    Returns:
        Tuple[int, int]: (files removed, complete downloads remaining)
    """

    if not os.path.exists(downloads_dir):
        print(f"❌ Downloads directory '{downloads_dir}' not found")
        return 0, 0

    print(f"🧹 Cleaning up incomplete downloads in '{downloads_dir}'...")

    cleaned_files = []
    complete_count = 0
    now = time.time()

    for root, _dirs, files in os.walk(downloads_dir):
        for name in files:
            file_path = os.path.join(root, name)
            name_lower = name.lower()
            is_temp = (
                any(fnmatch.fnmatch(name_lower, pat.lower()) for pat in CLEANUP_PATTERNS)
                or bool(INTERMEDIATE_STREAM.search(name))
            )
            if is_temp:
                if min_age_seconds > 0:
                    try:
                        if (now - os.path.getmtime(file_path)) < min_age_seconds:
                            continue
                    except OSError:
                        continue
                _remove(file_path, cleaned_files)
            elif name_lower.endswith(MEDIA_EXTENSIONS):
                try:
                    if os.path.getsize(file_path) > 0:
                        complete_count += 1
                except OSError:
                    pass

    if cleaned_files:
        print(
            f"\n✅ Cleaned up {len(cleaned_files)} "
            f"{'files' if len(cleaned_files) != 1 else 'file'}"
        )

    else:
        print("✅ No incomplete files found")

    print(f"\n📁 Complete downloads remaining: {complete_count}")

    return len(cleaned_files), complete_count


if __name__ == "__main__":
    cleanup_incomplete_downloads()
