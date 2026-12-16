"""Admin-managed display profiles, energy settings, and pairing codes for Home Control Center."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import area_registry, selector

from . import DOMAIN
from .api import (
    ENERGY_LAYOUTS,
    MAX_ENERGY_CIRCLES,
    MAX_ENERGY_DEVICES,
    MAX_ENERGY_FAVORITES,
    MAX_ENERGY_STATS,
    MAX_WIDGETS,
    MIN_ENERGY_CIRCLES,
    current,
)


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Allow a single Home Control Center bridge configuration."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Create the singleton config entry."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            return self.async_create_entry(title="Home Control Center", data={"profiles": {}})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @staticmethod
    def async_get_options_flow(config_entry):
        """Return the options flow used to manage display profiles, energy, and pairing codes."""
        return OptionsFlow()


class OptionsFlow(config_entries.OptionsFlow):
    """Manage display profiles (area, media, widgets, energy) and pairing codes."""

    selected: str | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Show the top-level profile, energy, and pairing action menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["add", "edit", "energy", "remove", "revoke", "pair"],
        )

    def bridge(self):
        """Return the active bridge instance."""
        return current(self.hass)

    def select_schema(self) -> vol.Schema:
        """Build a profile selector showing each display's name, area, and pairing state."""
        profiles = self.bridge().profiles
        areas = area_registry.async_get(self.hass)
        options = []
        for key, profile in profiles.items():
            area = areas.async_get_area(profile["area"])
            area_name = area.name if area else profile["area"]
            status = "gekoppeld" if profile.get("token_hash") else "niet gekoppeld"
            options.append(
                selector.SelectOptionDict(
                    value=key, label=f"{profile['name']} ({area_name} · {status})"
                )
            )
        return vol.Schema(
            {
                vol.Required("profile"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options)
                )
            }
        )

    async def choose(self, step: str, user_input: dict[str, Any] | None):
        """Handle profile selection for edit, energy, remove, and revoke steps."""
        bridge = self.bridge()
        if not bridge or not bridge.profiles:
            return self.async_abort(reason="no_profiles")
        if user_input is None:
            return self.async_show_form(step_id=step, data_schema=self.select_schema())
        self.selected = user_input["profile"]
        if self.selected not in bridge.profiles:
            return self.async_abort(reason="no_profiles")
        if step == "edit":
            return await self.async_step_profile()
        if step == "energy":
            return await self.async_step_energy_config()
        profiles = dict(bridge.profiles)
        if step == "remove":
            profiles.pop(self.selected)
        else:
            profiles[self.selected] = {**profiles[self.selected], "token_hash": None}
        bridge.save(profiles)
        return self.async_create_entry(title="", data={})

    async def async_step_add(self, user_input: dict[str, Any] | None = None):
        """Add a new display profile."""
        self.selected = None
        return await self.async_step_profile(user_input)

    async def async_step_edit(self, user_input: dict[str, Any] | None = None):
        """Edit an existing display profile."""
        return await self.choose("edit", user_input)

    async def async_step_energy(self, user_input: dict[str, Any] | None = None):
        """Select a display profile to configure its Energy circles, flow, and favorites."""
        return await self.choose("energy", user_input)

    async def async_step_remove(self, user_input: dict[str, Any] | None = None):
        """Remove a display profile and revoke its token."""
        return await self.choose("remove", user_input)

    async def async_step_revoke(self, user_input: dict[str, Any] | None = None):
        """Revoke a display's token so it can be paired again."""
        return await self.choose("revoke", user_input)

    async def async_step_pair(self, user_input: dict[str, Any] | None = None):
        """Issue a short-lived pairing code for the on-screen first-boot wizard."""
        bridge = self.bridge()
        if not bridge or not bridge.profiles:
            return self.async_abort(reason="no_profiles")
        if user_input is not None:
            return self.async_create_entry(title="", data={})
        code = bridge.pairing.issue()
        return self.async_show_form(
            step_id="pair",
            data_schema=vol.Schema({}),
            description_placeholders={"code": code},
        )

    async def async_step_profile(self, user_input: dict[str, Any] | None = None):
        """Create or update a display profile's name, area, default media player, and widgets."""
        bridge = self.bridge()
        profiles = dict(bridge.profiles)
        old = profiles.get(self.selected, {}) if self.selected else {}
        errors: dict[str, str] = {}

        if user_input is not None:
            name = user_input.get("name", "").strip()
            widgets = user_input.get("widgets", [])
            if not self.selected and len(profiles) >= 64:
                errors["base"] = "too_many_profiles"
            elif not name:
                errors["base"] = "name_empty"
            elif len(name) > 80:
                errors["base"] = "name_too_long"
            elif len(widgets) > MAX_WIDGETS:
                errors["base"] = "too_many_widgets"
            else:
                key = self.selected or secrets.token_hex(16)
                profiles[key] = {
                    **old,
                    "name": name,
                    "area": user_input["area"],
                    "media_player": user_input.get("media_player") or None,
                    "widgets": list(widgets),
                }
                bridge.save(profiles)
                return self.async_create_entry(title="", data={})

        source = user_input if user_input is not None else old

        def field(key: str, required: bool = False):
            marker = vol.Required if required else vol.Optional
            if key in source and source[key] is not None:
                return marker(key, default=source[key])
            return marker(key)

        schema = vol.Schema(
            {
                field("name", True): str,
                field("area", True): selector.AreaSelector(),
                field("media_player"): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        filter=[selector.EntityFilterSelectorConfig(domain="media_player")]
                    )
                ),
                field("widgets"): selector.EntitySelector(
                    selector.EntitySelectorConfig(multiple=True, reorder=True)
                ),
            }
        )
        return self.async_show_form(step_id="profile", data_schema=schema, errors=errors)

    async def async_step_energy_config(self, user_input: dict[str, Any] | None = None):
        """Configure Energy circles (2-6 + layout), daily stats, flow meters, and device favorites."""
        bridge = self.bridge()
        profiles = dict(bridge.profiles)
        if not self.selected or self.selected not in profiles:
            return self.async_abort(reason="no_profiles")
        old = profiles[self.selected]
        old_energy = old.get("energy", {})
        errors: dict[str, str] = {}

        if user_input is not None:
            circles = list(user_input.get("circles", []))
            stats = list(user_input.get("stats", []))
            devices = list(user_input.get("devices", []))
            favorites = list(user_input.get("favorites", []))
            layout = user_input.get("layout", "auto")

            if circles and not (MIN_ENERGY_CIRCLES <= len(circles) <= MAX_ENERGY_CIRCLES):
                errors["base"] = "invalid_circle_count"
            elif layout not in ENERGY_LAYOUTS:
                errors["base"] = "invalid_layout"
            elif len(stats) > MAX_ENERGY_STATS:
                errors["base"] = "too_many_stats"
            elif len(devices) > MAX_ENERGY_DEVICES:
                errors["base"] = "too_many_energy_devices"
            elif len(favorites) > MAX_ENERGY_FAVORITES:
                errors["base"] = "too_many_favorites"
            else:
                # Ensure chosen favorites are also present in the devices list (up to max 8).
                for fav in favorites:
                    if fav not in devices and len(devices) < MAX_ENERGY_DEVICES:
                        devices.append(fav)
                if not favorites and devices:
                    favorites = devices[:MAX_ENERGY_FAVORITES]

                profiles[self.selected] = {
                    **old,
                    "energy": {
                        "layout": layout,
                        "circles": circles,
                        "stats": stats,
                        "devices": devices,
                        "favorites": favorites[:MAX_ENERGY_FAVORITES],
                        "grid_power": user_input.get("grid_power") or None,
                        "solar_power": user_input.get("solar_power") or None,
                        "grid_today": user_input.get("grid_today") or None,
                        "solar_today": user_input.get("solar_today") or None,
                        "return_today": user_input.get("return_today") or None,
                        "cost_today": user_input.get("cost_today") or None,
                        "gas_today": user_input.get("gas_today") or None,
                    },
                }
                bridge.save(profiles)
                return self.async_create_entry(title="", data={})

        source = user_input if user_input is not None else old_energy

        def opt(key: str, default: Any = None):
            val = source.get(key, default)
            return vol.Optional(key, default=val) if val is not None else vol.Optional(key)

        sensor_single = selector.EntitySelector(
            selector.EntitySelectorConfig(filter=[selector.EntityFilterSelectorConfig(domain="sensor")])
        )
        sensor_multi = selector.EntitySelector(
            selector.EntitySelectorConfig(
                filter=[selector.EntityFilterSelectorConfig(domain="sensor")],
                multiple=True,
                reorder=True,
            )
        )
        layout_selector = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    selector.SelectOptionDict(value="auto", label="Automatisch (past bij aantal & stand)"),
                    selector.SelectOptionDict(value="single_row", label="Eén rij (alle cirkels naast elkaar)"),
                    selector.SelectOptionDict(value="grid_2", label="Raster 2 per rij (2×1, 2×2, 2×3)"),
                    selector.SelectOptionDict(value="grid_3", label="Raster 3 per rij (3×1, 3×2)"),
                ]
            )
        )

        schema = vol.Schema(
            {
                opt("circles", []): sensor_multi,
                vol.Required("layout", default=source.get("layout", "auto")): layout_selector,
                opt("stats", []): sensor_multi,
                opt("devices", []): sensor_multi,
                opt("favorites", []): sensor_multi,
                opt("grid_power"): sensor_single,
                opt("solar_power"): sensor_single,
                opt("grid_today"): sensor_single,
                opt("solar_today"): sensor_single,
                opt("return_today"): sensor_single,
                opt("cost_today"): sensor_single,
                opt("gas_today"): sensor_single,
            }
        )
        return self.async_show_form(step_id="energy_config", data_schema=schema, errors=errors)
