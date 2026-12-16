"""Admin-managed display profiles and one-time pairing codes for Home Control Center."""

from __future__ import annotations

import secrets
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.helpers import area_registry, selector

from . import DOMAIN
from .api import MAX_WIDGETS, current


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
        """Return the options flow used to manage display profiles and pairing codes."""
        return OptionsFlow()


class OptionsFlow(config_entries.OptionsFlow):
    """Manage display profiles (area, default media player, top widgets) and pairing codes."""

    selected: str | None = None

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Show the top-level profile and pairing action menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["add", "edit", "remove", "revoke", "pair"],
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
        """Handle profile selection for edit, remove, and revoke steps."""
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
