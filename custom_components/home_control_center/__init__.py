"""Home Control Center integration."""
from .api import Bridge

DOMAIN = "home_control_center"

async def async_setup_entry(hass, entry):
    """Set up the singleton bridge and its HTTP endpoints."""
    bridge = Bridge(hass, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = bridge
    if not hass.data.get(f"{DOMAIN}_views_registered"):
        bridge.register()
        hass.data[f"{DOMAIN}_views_registered"] = True
    return True

async def async_unload_entry(hass, entry):
    """Invalidate ephemeral authorizations when unloaded."""
    bridge = hass.data[DOMAIN].pop(entry.entry_id, None)
    if bridge:
        bridge.active = False
    return True
