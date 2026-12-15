"""Public surface of the extension system. Re-exports only."""

from .setup import hydrate_all_routes, setup_extensions, start_asset_session_cleanup, start_side_apps

__all__ = ["setup_extensions", "hydrate_all_routes", "start_side_apps", "start_asset_session_cleanup"]
