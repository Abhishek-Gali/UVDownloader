"""
Backwards-compatible re-export of the site-agnostic ``SubscriptionWatcher``
store from ``sites.watcher``.
"""

from sites.watcher import (
    SubscriptionWatcher,
    add_subscription,
    check_all_due,
    check_subscription_updates,
    get_default_watcher,
    get_subscription,
    list_subscriptions,
    remove_subscription,
    toggle_subscription,
)

__all__ = [
    "SubscriptionWatcher",
    "get_default_watcher",
    "add_subscription",
    "list_subscriptions",
    "get_subscription",
    "toggle_subscription",
    "remove_subscription",
    "check_subscription_updates",
    "check_all_due",
]
