"""
Workflow Engine Package.

Provides non-invasive runtime redirection of `series_detector` and `stream_sniffer`
to pluggable `sites/` adapters, automated series analysis/subscription workflows,
a dedicated Workflow Studio FastAPI server + Web UI, and an interactive/scripted CLI.
"""

from workflow_engine.redirect import (
    activate_workflow_redirection,
    deactivate_workflow_redirection,
    get_adapter_base_url,
    get_registered_adapter_domains,
    get_site_adapter_for_url,
    is_redirection_active,
    register_adapter_domains,
)

__all__ = [
    "activate_workflow_redirection",
    "deactivate_workflow_redirection",
    "get_adapter_base_url",
    "get_registered_adapter_domains",
    "get_site_adapter_for_url",
    "is_redirection_active",
    "register_adapter_domains",
]
