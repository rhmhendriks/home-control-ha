"""Home Control Center integration."""

from __future__ import annotations

import logging
from pathlib import Path

from .api import Bridge

DOMAIN = "home_control_center"
PANEL_URL_PATH = "home-control-center"
PANEL_STATIC_URL = "/home_control_center_static"
PANEL_VERSION = "0.5.2"

_LOGGER = logging.getLogger(__name__)


async def _async_register_sidebar_panel(hass) -> None:
    """Register the local static assets and Home Assistant sidebar panel once."""
    if hass.data.get(f"{DOMAIN}_panel_registered"):
        return

    frontend_dir = Path(__file__).parent / "frontend"
    try:
        from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

        await hass.http.async_register_static_paths(
            [StaticPathConfig(PANEL_STATIC_URL, str(frontend_dir), cache_headers=False)]
        )
    except (ImportError, AttributeError):
        if hasattr(hass.http, "register_static_path"):
            hass.http.register_static_path(PANEL_STATIC_URL, str(frontend_dir), False)

    try:
        from homeassistant.components import panel_custom  # noqa: PLC0415

        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name="home-control-center-panel",
            sidebar_title="Home Control",
            sidebar_icon="mdi:tablet-dashboard",
            module_url=f"{PANEL_STATIC_URL}/panel.js?v={PANEL_VERSION}",
            require_admin=True,
        )
        hass.data[f"{DOMAIN}_panel_registered"] = True
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Failed registering Home Control Center sidebar panel")


async def async_setup_entry(hass, entry):
    """Set up the singleton bridge, HTTP endpoints, and HA sidebar panel."""
    bridge = Bridge(hass, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = bridge
    if not hass.data.get(f"{DOMAIN}_views_registered"):
        bridge.register()
        hass.data[f"{DOMAIN}_views_registered"] = True
    await _async_register_sidebar_panel(hass)
    return True


async def async_unload_entry(hass, entry):
    """Invalidate ephemeral authorizations and remove the sidebar panel when unloaded."""
    bridge = hass.data[DOMAIN].pop(entry.entry_id, None)
    if bridge:
        bridge.active = False
    if not hass.data.get(DOMAIN) and hass.data.pop(f"{DOMAIN}_panel_registered", False):
        try:
            from homeassistant.components import frontend  # noqa: PLC0415

            frontend.async_remove_panel(hass, PANEL_URL_PATH)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Sidebar panel removal skipped", exc_info=True)
    return True
