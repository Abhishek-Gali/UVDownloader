"""
Cross-site thread-safe SQLite subscription watcher for ongoing series.

Stores ``known_episodes``, ``site_id``, ``anime_id``, ``status``,
``audio_pref``, ``output_dir``, and ``auto_download``, deduplicates newly
released episodes, and dispatches update checks through ``SiteRegistry``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from sites.base import EpisodeInfo, SiteAdapter, SiteRegistry

ENV_WATCHER_DB_VAR = "UVD_WATCHER_DB"
LEGACY_ENV_WATCHER_DB_VAR = "ANIWATCHTV_WATCHER_DB"

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS subscriptions (
    sub_id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL,
    anime_id TEXT NOT NULL,
    series_url TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ongoing',
    known_episodes TEXT NOT NULL DEFAULT '[]',
    audio_pref TEXT NOT NULL DEFAULT 'sub',
    output_dir TEXT NOT NULL DEFAULT '',
    auto_download INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1,
    check_interval_minutes INTEGER NOT NULL DEFAULT 30,
    poster_url TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_checked_at TEXT,
    last_new_episode_at TEXT,
    UNIQUE(site_id, anime_id)
)
"""


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _default_db_path() -> str:
    """Resolve default SQLite database path for subscription tracking."""
    for env_key in (ENV_WATCHER_DB_VAR, LEGACY_ENV_WATCHER_DB_VAR):
        env_path = os.environ.get(env_key, "").strip()
        if env_path:
            return env_path
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    return os.path.join(repo_root, "downloads", ".subscriptions.sqlite3")


def _normalize_episode_numbers(episodes: Optional[Iterable[int]]) -> List[int]:
    """Return sorted unique integer episode numbers."""
    if not episodes:
        return []
    nums = set()
    for val in episodes:
        try:
            nums.add(int(val))
        except (TypeError, ValueError):
            continue
    return sorted(nums)


class SubscriptionWatcher:
    """Thread-safe SQLite-backed store and update checker for series subscriptions."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or _default_db_path()
        self._lock = threading.RLock()
        self._sub_locks: Dict[str, threading.RLock] = {}
        self._is_memory = self.db_path == ":memory:"
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._initialized = False

    def _get_sub_lock(self, sub_id: str) -> threading.RLock:
        """Return a per-subscription reentrant lock to serialize concurrent update checks."""
        with self._lock:
            lock = self._sub_locks.get(sub_id)
            if lock is None:
                lock = threading.RLock()
                self._sub_locks[sub_id] = lock
            return lock

    def _connect(self) -> sqlite3.Connection:
        """Open a SQLite connection (reusing persistent connection only for ``:memory:``)."""
        if self._is_memory:
            if self._mem_conn is None:
                self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
                self._mem_conn.row_factory = sqlite3.Row
            return self._mem_conn
        parent = os.path.dirname(os.path.abspath(self.db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        """Lazily create the subscriptions table once on first use."""
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            conn = self._connect()
            try:
                conn.execute(_SCHEMA_SQL)
                conn.commit()
                self._initialized = True
            finally:
                if not self._is_memory:
                    conn.close()

    def close(self) -> None:
        """Close any persistent in-memory SQLite connection."""
        with self._lock:
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                except Exception:
                    pass
                self._mem_conn = None
            self._initialized = False

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        """Convert a SQLite Row into a normalized JSON-serializable dictionary."""
        try:
            known = json.loads(row["known_episodes"] or "[]")
        except Exception:
            known = []
        return {
            "sub_id": row["sub_id"],
            "site_id": row["site_id"],
            "anime_id": row["anime_id"],
            "series_url": row["series_url"],
            "title": row["title"],
            "status": row["status"],
            "known_episodes": _normalize_episode_numbers(known),
            "audio_pref": row["audio_pref"],
            "output_dir": row["output_dir"],
            "auto_download": bool(row["auto_download"]),
            "enabled": bool(row["enabled"]),
            "check_interval_minutes": int(row["check_interval_minutes"]),
            "poster_url": row["poster_url"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_checked_at": row["last_checked_at"],
            "last_new_episode_at": row["last_new_episode_at"],
        }

    def add_subscription(
        self,
        anime_id: str,
        title: str,
        series_url: str,
        known_episodes: Optional[Iterable[int]] = None,
        status: str = "ongoing",
        audio_pref: str = "sub",
        output_dir: str = "",
        auto_download: bool = True,
        enabled: bool = True,
        site_id: str = "aniwatchtv_ro",
        check_interval_minutes: int = 30,
        poster_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create or update a subscription for a series, merging ``known_episodes``
        without duplicating rows for the same ``(site_id, anime_id)``.
        """
        clean_anime_id = str(anime_id or "").strip()
        if not clean_anime_id:
            raise ValueError("anime_id is required for a subscription")
        clean_site = (site_id or "aniwatchtv_ro").strip()
        sub_id = f"{clean_site}-{clean_anime_id}"
        eff_audio = (audio_pref or "sub").strip().lower()
        if eff_audio not in ("sub", "dub"):
            eff_audio = "sub"
        now_iso = _utc_now_iso()
        new_known = _normalize_episode_numbers(known_episodes)

        self._ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("SELECT * FROM subscriptions WHERE sub_id = ?", (sub_id,))
                existing = cur.fetchone()
                if existing:
                    prev_known = json.loads(existing["known_episodes"] or "[]")
                    merged_known = _normalize_episode_numbers(list(prev_known) + new_known)
                    conn.execute(
                        """
                        UPDATE subscriptions
                           SET series_url = ?,
                               title = ?,
                               status = ?,
                               known_episodes = ?,
                               audio_pref = ?,
                               output_dir = ?,
                               auto_download = ?,
                               enabled = ?,
                               check_interval_minutes = ?,
                               poster_url = COALESCE(?, poster_url),
                               updated_at = ?
                         WHERE sub_id = ?
                        """,
                        (
                            series_url or existing["series_url"],
                            title or existing["title"],
                            status or existing["status"],
                            json.dumps(merged_known),
                            eff_audio,
                            output_dir if output_dir != "" else existing["output_dir"],
                            1 if auto_download else 0,
                            1 if enabled else 0,
                            max(1, int(check_interval_minutes)),
                            poster_url,
                            now_iso,
                            sub_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO subscriptions (
                            sub_id, site_id, anime_id, series_url, title, status,
                            known_episodes, audio_pref, output_dir, auto_download,
                            enabled, check_interval_minutes, poster_url,
                            created_at, updated_at, last_checked_at, last_new_episode_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
                        """,
                        (
                            sub_id,
                            clean_site,
                            clean_anime_id,
                            series_url,
                            title,
                            status or "ongoing",
                            json.dumps(new_known),
                            eff_audio,
                            output_dir or "",
                            1 if auto_download else 0,
                            1 if enabled else 0,
                            max(1, int(check_interval_minutes)),
                            poster_url,
                            now_iso,
                            now_iso,
                        ),
                    )
                conn.commit()
                row = conn.execute("SELECT * FROM subscriptions WHERE sub_id = ?", (sub_id,)).fetchone()
                return self._row_to_dict(row)
            finally:
                if not self._is_memory:
                    conn.close()

    def get_subscription(self, sub_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a single subscription record by ``sub_id``."""
        if not sub_id:
            return None
        self._ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM subscriptions WHERE sub_id = ?", (sub_id,)).fetchone()
                return self._row_to_dict(row) if row else None
            finally:
                if not self._is_memory:
                    conn.close()

    def list_subscriptions(
        self,
        enabled_only: bool = False,
        site_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Return all stored subscriptions filtered optionally by enabled/site_id."""
        self._ensure_schema()
        clauses = []
        params: List[Any] = []
        if enabled_only:
            clauses.append("enabled = 1")
        if site_id:
            clauses.append("site_id = ?")
            params.append(site_id.strip())
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT * FROM subscriptions{where_sql} ORDER BY created_at ASC, title ASC",
                    tuple(params),
                ).fetchall()
                return [self._row_to_dict(r) for r in rows]
            finally:
                if not self._is_memory:
                    conn.close()

    def toggle_subscription(
        self,
        sub_id: str,
        enabled: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        """Enable/disable a subscription (or flip its ``enabled`` flag when ``enabled=None``)."""
        if not sub_id:
            return None
        self._ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM subscriptions WHERE sub_id = ?", (sub_id,)).fetchone()
                if not row:
                    return None
                next_enabled = (not bool(row["enabled"])) if enabled is None else bool(enabled)
                now_iso = _utc_now_iso()
                conn.execute(
                    "UPDATE subscriptions SET enabled = ?, updated_at = ? WHERE sub_id = ?",
                    (1 if next_enabled else 0, now_iso, sub_id),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM subscriptions WHERE sub_id = ?", (sub_id,)).fetchone()
                return self._row_to_dict(updated) if updated else None
            finally:
                if not self._is_memory:
                    conn.close()

    def remove_subscription(self, sub_id: str) -> bool:
        """Delete a subscription by ``sub_id``. Returns True if a row was removed."""
        if not sub_id:
            return False
        self._ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM subscriptions WHERE sub_id = ?", (sub_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                if not self._is_memory:
                    conn.close()

    def check_subscription_updates(
        self,
        sub_id: str,
        adapter: Optional[SiteAdapter] = None,
        enqueue_callback: Optional[Callable[[Dict[str, Any], List[EpisodeInfo]], Any]] = None,
        mark_known: bool = True,
    ) -> Dict[str, Any]:
        """
        Poll the registered ``SiteAdapter`` for new episodes of ``sub_id``.

        Per-subscription locking serializes concurrent checks so the same
        episode cannot be double-queued, and DB state is re-read inside
        ``self._lock`` before committing to avoid stale ``known_episodes``
        overwrites. Paused subscriptions (``enabled=False``) never trigger
        ``enqueue_callback``.
        """
        with self._get_sub_lock(sub_id):
            sub = self.get_subscription(sub_id)
            if not sub:
                return {"found": False, "sub_id": sub_id, "new_episodes": [], "queued": False}

            eff_adapter = adapter or SiteRegistry.get_adapter(sub["site_id"])
            if eff_adapter is None:
                return {
                    "found": True,
                    "sub_id": sub_id,
                    "title": sub["title"],
                    "new_episodes": [],
                    "queued": False,
                    "error": f"No registered adapter for site_id={sub['site_id']!r}",
                }

            new_eps = eff_adapter.check_new_episodes(
                sub["anime_id"],
                sub["known_episodes"],
                series_url=sub["series_url"],
            )
            known_set = set(sub["known_episodes"])
            dedup_eps: List[EpisodeInfo] = []
            seen_nums = set()
            for ep in sorted(new_eps, key=lambda item: item.number):
                if ep.number not in known_set and ep.number not in seen_nums:
                    seen_nums.add(ep.number)
                    dedup_eps.append(ep)

            queued = False
            queue_result: Any = None
            if dedup_eps and sub["enabled"] and sub["auto_download"] and enqueue_callback is not None:
                queue_result = enqueue_callback(sub, dedup_eps)
                queued = True

            now_iso = _utc_now_iso()
            should_mark = bool(dedup_eps and mark_known and (sub["enabled"] or not sub["auto_download"]))
            with self._lock:
                conn = self._connect()
                try:
                    row = conn.execute("SELECT known_episodes FROM subscriptions WHERE sub_id = ?", (sub_id,)).fetchone()
                    if row is not None:
                        if should_mark:
                            try:
                                latest_known = json.loads(row["known_episodes"] or "[]")
                            except Exception:
                                latest_known = list(sub["known_episodes"])
                            merged_known = _normalize_episode_numbers(
                                list(latest_known) + [ep.number for ep in dedup_eps]
                            )
                            conn.execute(
                                """
                                UPDATE subscriptions
                                   SET known_episodes = ?,
                                       last_checked_at = ?,
                                       last_new_episode_at = ?,
                                       updated_at = ?
                                 WHERE sub_id = ?
                                """,
                                (json.dumps(merged_known), now_iso, now_iso, now_iso, sub_id),
                            )
                        else:
                            conn.execute(
                                "UPDATE subscriptions SET last_checked_at = ?, updated_at = ? WHERE sub_id = ?",
                                (now_iso, now_iso, sub_id),
                            )
                        conn.commit()
                finally:
                    if not self._is_memory:
                        conn.close()

            return {
                "found": True,
                "sub_id": sub_id,
                "site_id": sub["site_id"],
                "anime_id": sub["anime_id"],
                "title": sub["title"],
                "new_episodes": [ep.to_dict() for ep in dedup_eps],
                "new_count": len(dedup_eps),
                "enabled": sub["enabled"],
                "auto_download": sub["auto_download"],
                "queued": queued,
                "queue_result": queue_result,
                "checked_at": now_iso,
            }

    def check_all_due(
        self,
        force: bool = False,
        adapter: Optional[SiteAdapter] = None,
        enqueue_callback: Optional[Callable[[Dict[str, Any], List[EpisodeInfo]], Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Check all enabled subscriptions whose polling interval has elapsed
        (or all enabled subscriptions when ``force=True``).
        """
        subs = self.list_subscriptions(enabled_only=True)
        now = datetime.now(timezone.utc)
        results: List[Dict[str, Any]] = []

        for sub in subs:
            if not force:
                last_dt = _parse_iso(sub.get("last_checked_at"))
                if last_dt is not None:
                    elapsed = (now - last_dt).total_seconds()
                    if elapsed < (sub["check_interval_minutes"] * 60):
                        continue
            try:
                res = self.check_subscription_updates(
                    sub["sub_id"],
                    adapter=adapter,
                    enqueue_callback=enqueue_callback,
                )
            except Exception as exc:
                res = {
                    "found": True,
                    "sub_id": sub["sub_id"],
                    "title": sub["title"],
                    "new_episodes": [],
                    "new_count": 0,
                    "queued": False,
                    "error": str(exc),
                }
            results.append(res)

        return results


_DEFAULT_WATCHER_LOCK = threading.RLock()
_DEFAULT_WATCHER: Optional[SubscriptionWatcher] = None


def get_default_watcher() -> SubscriptionWatcher:
    """Return the process-wide default ``SubscriptionWatcher`` instance."""
    global _DEFAULT_WATCHER
    with _DEFAULT_WATCHER_LOCK:
        if _DEFAULT_WATCHER is None:
            _DEFAULT_WATCHER = SubscriptionWatcher()
        return _DEFAULT_WATCHER


def add_subscription(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Module-level wrapper for ``get_default_watcher().add_subscription(...)``."""
    return get_default_watcher().add_subscription(*args, **kwargs)


def list_subscriptions(*args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    """Module-level wrapper for ``get_default_watcher().list_subscriptions(...)``."""
    return get_default_watcher().list_subscriptions(*args, **kwargs)


def get_subscription(sub_id: str) -> Optional[Dict[str, Any]]:
    """Module-level wrapper for ``get_default_watcher().get_subscription(...)``."""
    return get_default_watcher().get_subscription(sub_id)


def toggle_subscription(sub_id: str, enabled: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    """Module-level wrapper for ``get_default_watcher().toggle_subscription(...)``."""
    return get_default_watcher().toggle_subscription(sub_id, enabled=enabled)


def remove_subscription(sub_id: str) -> bool:
    """Module-level wrapper for ``get_default_watcher().remove_subscription(...)``."""
    return get_default_watcher().remove_subscription(sub_id)


def check_subscription_updates(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Module-level wrapper for ``get_default_watcher().check_subscription_updates(...)``."""
    return get_default_watcher().check_subscription_updates(*args, **kwargs)


def check_all_due(*args: Any, **kwargs: Any) -> List[Dict[str, Any]]:
    """Module-level wrapper for ``get_default_watcher().check_all_due(...)``."""
    return get_default_watcher().check_all_due(*args, **kwargs)
