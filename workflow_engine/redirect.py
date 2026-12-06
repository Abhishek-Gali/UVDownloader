"""
Runtime Redirection Layer for Workflow Engine.

Binds `sys.modules['series_detector']` and `sys.modules['stream_sniffer']` to
`workflow_engine`'s site-adapter-aware implementations, provides shared
`SiteRegistry` lookup helpers, and registers all adapter domains in
`download._known_sniff_domains` without modifying root files.
"""

import importlib
import sys
import threading
from typing import Any, Dict, List, Optional, Set
from urllib.parse import urlparse

_REDIRECT_LOCK = threading.RLock()
_ORIGINAL_MODULES: Dict[str, Any] = {}
_ORIGINAL_DOWNLOAD_ATTRS: Dict[str, Any] = {}
_REDIRECTION_ACTIVE = False


def _normalize_domain(raw: str) -> str:
    """Normalize a domain entry or URL into a lowercase bare hostname."""
    val = (raw or "").strip().lower()
    if not val:
        return ""
    if "://" in val:
        val = urlparse(val).netloc or ""
    return val.split(":")[0].strip().lstrip(".")


def get_site_adapter_for_url(url: str) -> Optional[Any]:
    """Look up the matching `SiteAdapter` in `sites.SiteRegistry` for `url`, or return None."""
    if not url or not isinstance(url, str):
        return None
    try:
        from sites import SiteRegistry
        return SiteRegistry.get_adapter_for_url(url)
    except Exception:
        return None


def get_adapter_base_url(adapter: Any) -> str:
    """Return the effective base URL of a `SiteAdapter` across contract variants."""
    if adapter is None:
        return ""
    return str(
        getattr(adapter, "base_url", None)
        or getattr(getattr(adapter, "config", None), "effective_base_url", None)
        or ""
    )


def get_registered_adapter_domains() -> Set[str]:
    """Collect normalized domains from all adapters registered in `sites.SiteRegistry`."""
    domains: Set[str] = set()
    try:
        from sites import SiteRegistry

        for adapter in SiteRegistry.list_adapters():
            for raw_dom in getattr(adapter, "domains", None) or ():
                norm = _normalize_domain(str(raw_dom))
                if norm:
                    domains.add(norm)
            base_url = get_adapter_base_url(adapter)
            if base_url:
                norm_base = _normalize_domain(base_url)
                if norm_base:
                    domains.add(norm_base)
    except Exception:
        pass
    return domains


def register_adapter_domains(download_mod: Optional[Any] = None) -> List[str]:
    """
    Register all SiteRegistry adapter domains into `download._known_sniff_domains`.
    Returns the sorted list of domains added/present from adapters.
    """
    adapter_domains = get_registered_adapter_domains()
    if not adapter_domains:
        return []

    target_dl = download_mod or sys.modules.get("download")
    if target_dl is None:
        return sorted(adapter_domains)

    known = getattr(target_dl, "_known_sniff_domains", None)
    if isinstance(known, set):
        lock = getattr(target_dl, "_META_CACHE_LOCK", None)
        if lock is not None:
            with lock:
                known.update(adapter_domains)
        else:
            known.update(adapter_domains)
    return sorted(adapter_domains)


def _bind_download_module(download_mod: Any, wf_series: Any, wf_sniffer: Any) -> None:
    """Rebind module-level series_detector / stream_sniffer symbols on `download`."""
    bindings = {
        "sniff_stream": getattr(wf_sniffer, "sniff_stream", None),
        "is_sniffer_available": getattr(wf_sniffer, "is_sniffer_available", None),
        "detect_episode_pattern": getattr(wf_series, "detect_episode_pattern", None),
        "detect_series_from_page": getattr(wf_series, "detect_series_from_page", None),
        "probe_series_range": getattr(wf_series, "probe_series_range", None),
        "parse_range_string": getattr(wf_series, "parse_range_string", None),
        "expand_multilink_series": getattr(wf_series, "expand_multilink_series", None),
    }
    for attr_name, attr_val in bindings.items():
        if attr_val is None:
            continue
        if attr_name not in _ORIGINAL_DOWNLOAD_ATTRS and hasattr(download_mod, attr_name):
            _ORIGINAL_DOWNLOAD_ATTRS[attr_name] = getattr(download_mod, attr_name)
        setattr(download_mod, attr_name, attr_val)


def activate_workflow_redirection(bind_download: bool = True) -> Dict[str, Any]:
    """
    Activate runtime module redirection so `download.py` and downstream callers
    transparently resolve `series_detector` and `stream_sniffer` via `workflow_engine`.

    Safe to call multiple times (idempotent).
    """
    global _REDIRECTION_ACTIVE
    with _REDIRECT_LOCK:
        wf_series = importlib.import_module("workflow_engine.series_detector")
        wf_sniffer = importlib.import_module("workflow_engine.stream_sniffer")

        if "series_detector" not in _ORIGINAL_MODULES and "series_detector" in sys.modules:
            if sys.modules["series_detector"] is not wf_series:
                _ORIGINAL_MODULES["series_detector"] = sys.modules["series_detector"]
        if "stream_sniffer" not in _ORIGINAL_MODULES and "stream_sniffer" in sys.modules:
            if sys.modules["stream_sniffer"] is not wf_sniffer:
                _ORIGINAL_MODULES["stream_sniffer"] = sys.modules["stream_sniffer"]

        sys.modules["series_detector"] = wf_series
        sys.modules["stream_sniffer"] = wf_sniffer

        download_mod = sys.modules.get("download")
        if download_mod is None and bind_download:
            download_mod = importlib.import_module("download")

        if download_mod is not None:
            _bind_download_module(download_mod, wf_series, wf_sniffer)

        registered_domains = register_adapter_domains(download_mod)
        _REDIRECTION_ACTIVE = True

        return {
            "active": True,
            "series_detector": wf_series.__name__,
            "stream_sniffer": wf_sniffer.__name__,
            "download_bound": download_mod is not None,
            "registered_domains": registered_domains,
        }


def deactivate_workflow_redirection() -> None:
    """Restore original `series_detector`, `stream_sniffer`, and `download` bindings (primarily for tests)."""
    global _REDIRECTION_ACTIVE
    with _REDIRECT_LOCK:
        for mod_name in ("series_detector", "stream_sniffer"):
            if mod_name in _ORIGINAL_MODULES:
                sys.modules[mod_name] = _ORIGINAL_MODULES.pop(mod_name)
            else:
                sys.modules.pop(mod_name, None)

        download_mod = sys.modules.get("download")
        if download_mod is not None:
            for attr_name, orig_val in list(_ORIGINAL_DOWNLOAD_ATTRS.items()):
                setattr(download_mod, attr_name, orig_val)
        _ORIGINAL_DOWNLOAD_ATTRS.clear()
        _REDIRECTION_ACTIVE = False


def is_redirection_active() -> bool:
    """Return True if `sys.modules` currently points `series_detector` and `stream_sniffer` to `workflow_engine`."""
    with _REDIRECT_LOCK:
        try:
            wf_series = sys.modules.get("workflow_engine.series_detector")
            wf_sniffer = sys.modules.get("workflow_engine.stream_sniffer")
            return bool(
                _REDIRECTION_ACTIVE
                and wf_series is not None
                and wf_sniffer is not None
                and sys.modules.get("series_detector") is wf_series
                and sys.modules.get("stream_sniffer") is wf_sniffer
            )
        except Exception:
            return False
