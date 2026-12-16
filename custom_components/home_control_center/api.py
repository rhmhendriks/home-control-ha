"""Token-authenticated pairing, dashboard, energy, and scoped room-action HTTP endpoints."""

from __future__ import annotations

import hmac
import json
import logging
import secrets
from typing import Any

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers import area_registry, device_registry, entity_registry

from .security import Pairing, digest

_LOGGER = logging.getLogger(__name__)

MAX_ENTITIES = 64
MAX_WIDGETS = 8
MIN_ENERGY_CIRCLES = 2
MAX_ENERGY_CIRCLES = 6
MAX_ENERGY_STATS = 4
MAX_ENERGY_DEVICES = 8
MAX_ENERGY_FAVORITES = 2
ENERGY_LAYOUTS = ("auto", "single_row", "grid_2", "grid_3")
MAX_BODY_BYTES = 2048

ALLOWED_LIGHT_ACTIONS = {"toggle", "turn_on", "turn_off", "set_brightness", "set_kelvin", "set_rgb"}
ALLOWED_SWITCH_ACTIONS = {"toggle", "turn_on", "turn_off"}
ALLOWED_SCENE_ACTIONS = {"turn_on"}
ALLOWED_MEDIA_ACTIONS = {"media_play_pause", "volume_up", "volume_down", "volume_set"}

COLOR_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}
DIM_MODES = {"brightness", "color_temp", "white"} | COLOR_MODES


def json_no_store(data: dict[str, Any], status: int = 200) -> web.Response:
    """Return a JSON response with caching disabled."""
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


async def read_json_body(request: web.Request) -> dict[str, Any] | None:
    """Read and parse a bounded JSON object from an HTTP request."""
    if request.content_length is not None and request.content_length > MAX_BODY_BYTES:
        return None
    try:
        raw = bytearray()
        async for chunk in request.content.iter_chunked(MAX_BODY_BYTES + 1):
            raw.extend(chunk)
            if len(raw) > MAX_BODY_BYTES:
                return None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (ValueError, UnicodeDecodeError):
        return None


class Bridge:
    """Hold ephemeral pairing state and persist hashed display tokens in the config entry."""

    def __init__(self, hass: Any, entry: Any) -> None:
        """Initialize the bridge bound to a single Home Assistant config entry."""
        self.hass = hass
        self.entry = entry
        self.pairing = Pairing()
        self.active = True

    @property
    def profiles(self) -> dict[str, dict[str, Any]]:
        """Return configured display profiles keyed by profile ID."""
        return self.entry.data.get("profiles", {})

    def save(self, profiles: dict[str, dict[str, Any]]) -> None:
        """Persist updated profiles atomically into the config entry."""
        self.hass.config_entries.async_update_entry(
            self.entry, data={**self.entry.data, "profiles": profiles}
        )

    def authenticate(self, request: web.Request) -> tuple[str, dict[str, Any]] | None:
        """Validate the X-Home-Control-Token header and return (profile_id, profile)."""
        token = request.headers.get("X-Home-Control-Token", "")
        if not token or len(token) > 128:
            return None
        hashed = digest(token)
        for profile_id, profile in self.profiles.items():
            stored = profile.get("token_hash")
            if stored and hmac.compare_digest(stored, hashed):
                return profile_id, profile
        return None

    def register(self) -> None:
        """Register HTTP views once on the Home Assistant HTTP server."""
        for view_cls in (SessionView, ClaimView, DashboardView, ActionView):
            self.hass.http.register_view(view_cls(self.hass))


def current(hass: Any) -> Bridge | None:
    """Look up the active bridge instance so registered views survive integration reloads."""
    return next(iter(hass.data.get("home_control_center", {}).values()), None)


class BaseView(HomeAssistantView):
    """Base HTTP view using dedicated per-display token authentication."""

    requires_auth = False

    def __init__(self, hass: Any) -> None:
        """Store Home Assistant reference."""
        self.hass = hass


class SessionView(BaseView):
    """Exchange a one-time pairing code for a claim session and list of unpaired profiles."""

    url = "/api/home_control_center/pair/session"
    name = "api:home_control_center:pair:session"

    async def post(self, request: web.Request) -> web.Response:
        """Validate the pairing code and return claimable display profiles."""
        bridge = current(self.hass)
        data = await read_json_body(request)
        if not bridge or not data:
            return json_no_store({"error": "unauthorized"}, 401)
        session = bridge.pairing.exchange(data.get("code"))
        if not session:
            return json_no_store({"error": "unauthorized"}, 401)
        areas = area_registry.async_get(self.hass)
        profiles = []
        for key, profile in bridge.profiles.items():
            if profile.get("token_hash"):
                continue
            area = areas.async_get_area(profile["area"])
            profiles.append(
                {
                    "id": key,
                    "name": profile["name"],
                    "area": area.name if area else profile["area"],
                }
            )
        profiles.sort(key=lambda item: item["name"].lower())
        return json_no_store({"session": session, "profiles": profiles})


class ClaimView(BaseView):
    """Claim an unpaired display profile and issue a per-display bearer token."""

    url = "/api/home_control_center/pair/claim"
    name = "api:home_control_center:pair:claim"

    async def post(self, request: web.Request) -> web.Response:
        """Bind the selected profile to a newly generated token."""
        bridge = current(self.hass)
        data = await read_json_body(request)
        if not bridge or not data or not bridge.pairing.valid_session(data.get("session")):
            return json_no_store({"error": "unauthorized"}, 401)
        profile_id = data.get("profile_id")
        if not isinstance(profile_id, str) or len(profile_id) > 128:
            return json_no_store({"error": "invalid_profile"}, 400)
        profiles = dict(bridge.profiles)
        profile = profiles.get(profile_id)
        if not profile or profile.get("token_hash"):
            return json_no_store({"error": "invalid_profile"}, 400)
        token = secrets.token_urlsafe(32)
        profiles[profile_id] = {**profile, "token_hash": digest(token)}
        bridge.save(profiles)
        bridge.pairing.consume(data["session"])
        _LOGGER.info("Display profile '%s' claimed", profile["name"])
        return json_no_store({"token": token})


class DashboardView(BaseView):
    """Return the room-scoped dashboard and energy payload for the authenticated display."""

    url = "/api/home_control_center/dashboard"
    name = "api:home_control_center:dashboard"

    async def get(self, request: web.Request) -> web.Response:
        """Fetch current widgets, media player, scenes, lights, switches, devices, and energy."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        _, profile = auth
        return json_no_store(build_dashboard(self.hass, profile))


class ActionView(BaseView):
    """Execute a scoped control action or toggle one of the two favorite energy meters."""

    url = "/api/home_control_center/action"
    name = "api:home_control_center:action"

    async def post(self, request: web.Request) -> web.Response:
        """Validate entity scope and action, execute it, and return updated dashboard."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        profile_id, profile = auth

        data = await read_json_body(request)
        if not data:
            return json_no_store({"error": "invalid_request"}, 400)

        entity_id = data.get("entity_id")
        action = data.get("action")
        if not isinstance(entity_id, str) or not isinstance(action, str):
            return json_no_store({"error": "invalid_request"}, 400)

        if action == "toggle_energy_favorite":
            updated = toggle_energy_favorite(profile, entity_id)
            if updated is None:
                return json_no_store({"error": "forbidden"}, 403)
            profiles = dict(bridge.profiles)
            profiles[profile_id] = updated
            bridge.save(profiles)
            return json_no_store(build_dashboard(self.hass, updated))

        service_call = validate_scoped_action(
            self.hass, profile, entity_id, action, data.get("value"), data.get("rgb")
        )
        if not service_call:
            return json_no_store({"error": "forbidden"}, 403)

        domain, service, service_data = service_call
        try:
            await self.hass.services.async_call(domain, service, service_data, blocking=True)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Failed executing %s.%s for %s", domain, service, entity_id)
            return json_no_store({"error": "service_failed"}, 502)

        return json_no_store(build_dashboard(self.hass, profile))


def toggle_energy_favorite(profile: dict[str, Any], entity_id: str) -> dict[str, Any] | None:
    """Toggle an energy meter's favorite state (keeping at most 2 favorites) inside a profile."""
    energy = dict(profile.get("energy") or {})
    devices = list(energy.get("devices") or [])[:MAX_ENERGY_DEVICES]
    if entity_id not in devices:
        return None
    favorites = [f for f in (energy.get("favorites") or []) if f in devices]
    if entity_id in favorites:
        favorites.remove(entity_id)
    elif len(favorites) < MAX_ENERGY_FAVORITES:
        favorites.append(entity_id)
    else:
        favorites = [favorites[-1], entity_id]
    energy["favorites"] = favorites[:MAX_ENERGY_FAVORITES]
    return {**profile, "energy": energy}


def _effective_area(entry: Any, devices: Any) -> str | None:
    """Resolve an entity's area, with direct entity assignment overriding its device area."""
    if entry.area_id:
        return entry.area_id
    if entry.device_id:
        device = devices.async_get(entry.device_id)
        if device:
            return device.area_id
    return None


def _is_primary_entity(entry: Any) -> bool:
    """Return True if an entity should appear in automatic room discovery."""
    if entry.disabled_by or entry.hidden_by:
        return False
    category = getattr(entry, "entity_category", None)
    if category is not None and str(category) not in ("", "None"):
        return False
    return True


def _light_capabilities(state: Any) -> dict[str, Any]:
    """Extract capability flags and live brightness/kelvin/RGB attributes for a light entity."""
    attrs = state.attributes if state else {}
    raw_modes = attrs.get("supported_color_modes") or []
    modes = {str(m) for m in raw_modes}

    can_dim = bool(modes & DIM_MODES)
    can_ct = "color_temp" in modes
    can_color = bool(modes & COLOR_MODES)

    extra: dict[str, Any] = {
        "can_dim": can_dim,
        "can_ct": can_ct,
        "can_color": can_color,
    }
    brightness = attrs.get("brightness")
    if isinstance(brightness, (int, float)) and 0 <= brightness <= 255:
        extra["brightness"] = max(1, int(round((float(brightness) / 255.0) * 100.0)))
    elif state and state.state == "on" and can_dim:
        extra["brightness"] = 100

    min_k = attrs.get("min_color_temp_kelvin")
    max_k = attrs.get("max_color_temp_kelvin")
    cur_k = attrs.get("color_temp_kelvin")
    if isinstance(min_k, (int, float)) and isinstance(max_k, (int, float)) and min_k < max_k:
        extra["min_kelvin"] = int(round(min_k))
        extra["max_kelvin"] = int(round(max_k))
    if isinstance(cur_k, (int, float)) and cur_k > 0:
        extra["kelvin"] = int(round(cur_k))

    rgb = attrs.get("rgb_color")
    if (
        isinstance(rgb, (list, tuple))
        and len(rgb) == 3
        and all(isinstance(c, (int, float)) and 0 <= c <= 255 for c in rgb)
    ):
        extra["rgb"] = [int(round(rgb[0])), int(round(rgb[1])), int(round(rgb[2]))]

    active_mode = attrs.get("color_mode")
    if active_mode is not None:
        extra["color_active"] = str(active_mode) in COLOR_MODES
    return extra


def _float_state(hass: Any, entity_id: str | None) -> float | None:
    """Parse a sensor's numeric state, returning None if missing or unavailable."""
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if not state or state.state in ("unavailable", "unknown", ""):
        return None
    try:
        return float(state.state)
    except (ValueError, TypeError):
        return None


def _serialize_entity(
    hass: Any,
    entities: Any,
    entity_id: str,
    include_media: bool = False,
    include_light: bool = False,
) -> dict[str, Any] | None:
    """Serialize one entity into a compact, bounded representation."""
    entry = entities.async_get(entity_id)
    if entry and (entry.disabled_by or entry.hidden_by):
        return None
    state = hass.states.get(entity_id)
    if not entry and not state:
        return None
    domain = entity_id.split(".", 1)[0]
    if domain == "scene":
        value: str | None = "ready"
    else:
        value = state.state if state and state.state not in ("unavailable", "unknown") else None
    name = (
        state.name
        if state and getattr(state, "name", None)
        else (entry.name or entry.original_name or entity_id if entry else entity_id)
    )
    unit = (
        str(state.attributes["unit_of_measurement"])
        if state and state.attributes.get("unit_of_measurement") is not None
        else None
    )
    obj: dict[str, Any] = {"id": entity_id, "name": name, "state": value, "unit": unit}
    if include_media and state:
        title = state.attributes.get("media_title")
        artist = state.attributes.get("media_artist") or state.attributes.get("media_channel")
        volume = state.attributes.get("volume_level")
        if isinstance(title, str) and title:
            obj["title"] = title[:96]
        if isinstance(artist, str) and artist:
            obj["artist"] = artist[:96]
        if isinstance(volume, (int, float)) and 0.0 <= volume <= 1.0:
            obj["volume"] = int(round(volume * 100))
    if include_light and state:
        obj.update(_light_capabilities(state))
    return obj


def _build_energy(hass: Any, entities: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Build the configured energy circles, daily stats, flow values, and device meters."""
    cfg = profile.get("energy") or {}
    layout = cfg.get("layout", "auto")
    if layout not in ENERGY_LAYOUTS:
        layout = "auto"

    circles = []
    for entity_id in (cfg.get("circles") or [])[:MAX_ENERGY_CIRCLES]:
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            circles.append(obj)

    stats = []
    for entity_id in (cfg.get("stats") or [])[:MAX_ENERGY_STATS]:
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            stats.append(obj)

    favorites = set((cfg.get("favorites") or [])[:MAX_ENERGY_FAVORITES])
    devices = []
    for entity_id in (cfg.get("devices") or [])[:MAX_ENERGY_DEVICES]:
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            obj["favorite"] = entity_id in favorites
            devices.append(obj)

    grid_w = _float_state(hass, cfg.get("grid_power"))
    solar_w = _float_state(hass, cfg.get("solar_power"))
    if grid_w is not None and solar_w is not None:
        home_w: float | None = max(0.0, round(grid_w + solar_w, 1))
    elif grid_w is not None:
        home_w = max(0.0, round(grid_w, 1))
    else:
        home_w = None

    flow = {
        "grid_w": round(grid_w, 1) if grid_w is not None else None,
        "solar_w": round(solar_w, 1) if solar_w is not None else None,
        "home_w": home_w,
        "grid_kwh": _float_state(hass, cfg.get("grid_today")),
        "solar_kwh": _float_state(hass, cfg.get("solar_today")),
        "return_kwh": _float_state(hass, cfg.get("return_today")),
        "cost_eur": _float_state(hass, cfg.get("cost_today")),
        "gas_m3": _float_state(hass, cfg.get("gas_today")),
    }
    return {
        "layout": layout,
        "circles": circles,
        "stats": stats,
        "devices": devices,
        "flow": flow,
    }


def validate_scoped_action(
    hass: Any,
    profile: dict[str, Any],
    entity_id: str,
    action: str,
    value: Any = None,
    rgb: Any = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Verify that the entity belongs to the display profile and the action is allowlisted."""
    if "." not in entity_id:
        return None
    domain = entity_id.split(".", 1)[0]
    entities = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)

    if domain == "media_player":
        if entity_id != profile.get("media_player") or action not in ALLOWED_MEDIA_ACTIONS:
            return None
        service_data: dict[str, Any] = {"entity_id": entity_id}
        if action == "volume_set":
            if not isinstance(value, (int, float)) or not (0 <= value <= 100):
                return None
            service_data["volume_level"] = round(float(value) / 100.0, 2)
        return domain, action, service_data

    entry = entities.async_get(entity_id)
    if not entry or entry.disabled_by or entry.hidden_by:
        return None
    if _effective_area(entry, devices) != profile["area"]:
        return None

    if domain == "light" and action in ALLOWED_LIGHT_ACTIONS:
        if action in ("toggle", "turn_on", "turn_off"):
            return domain, action, {"entity_id": entity_id}
        state = hass.states.get(entity_id)
        caps = _light_capabilities(state) if state else {}
        if action == "set_brightness":
            if not caps.get("can_dim") or not isinstance(value, (int, float)) or not (1 <= value <= 100):
                return None
            return domain, "turn_on", {"entity_id": entity_id, "brightness_pct": int(round(value))}
        if action == "set_kelvin":
            if not caps.get("can_ct") or not isinstance(value, (int, float)):
                return None
            min_k = caps.get("min_kelvin", 2000)
            max_k = caps.get("max_kelvin", 6500)
            kelvin = max(min_k, min(max_k, int(round(value))))
            return domain, "turn_on", {"entity_id": entity_id, "color_temp_kelvin": kelvin}
        if action == "set_rgb":
            if (
                not caps.get("can_color")
                or not isinstance(rgb, list)
                or len(rgb) != 3
                or not all(isinstance(c, (int, float)) and 0 <= c <= 255 for c in rgb)
            ):
                return None
            return domain, "turn_on", {
                "entity_id": entity_id,
                "rgb_color": [int(round(rgb[0])), int(round(rgb[1])), int(round(rgb[2]))],
            }
        return None

    if domain == "switch" and action in ALLOWED_SWITCH_ACTIONS:
        return domain, action, {"entity_id": entity_id}

    if domain == "scene" and action in ALLOWED_SCENE_ACTIONS:
        return domain, action, {"entity_id": entity_id}

    return None


def build_dashboard(hass: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Project a display profile's area entities, widgets, scenes, media player, and energy."""
    entities = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)
    areas = area_registry.async_get(hass)
    area = areas.async_get_area(profile["area"])

    media_id = profile.get("media_player")
    media_obj = _serialize_entity(hass, entities, media_id, include_media=True) if media_id else None

    result: dict[str, Any] = {
        "name": profile["name"],
        "area": area.name if area else profile["area"],
        "media_player": media_obj,
        "widgets": [],
        "scenes": [],
        "lights": [],
        "switches": [],
        "devices": [],
        "energy": _build_energy(hass, entities, profile),
    }
    used: set[str] = set()
    if media_obj:
        used.add(media_obj["id"])

    for entity_id in profile.get("widgets", [])[:MAX_WIDGETS]:
        if entity_id in used:
            continue
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            result["widgets"].append(obj)
            used.add(entity_id)

    candidates = []
    for entry in entities.entities.values():
        if entry.entity_id in used or not _is_primary_entity(entry):
            continue
        if _effective_area(entry, devices) != profile["area"]:
            continue
        domain = entry.entity_id.split(".", 1)[0]
        obj = _serialize_entity(
            hass, entities, entry.entity_id, include_light=(domain == "light")
        )
        if obj:
            candidates.append((domain, obj))

    # Sort available entities first, then alphabetically by friendly name.
    candidates.sort(key=lambda pair: (pair[1]["state"] is None, pair[1]["name"].lower(), pair[1]["id"]))
    for domain, obj in candidates:
        if len(used) >= MAX_ENTITIES:
            break
        if domain == "light":
            group = "lights"
        elif domain == "switch":
            group = "switches"
        elif domain == "scene":
            group = "scenes"
        else:
            group = "devices"
        result[group].append(obj)
        used.add(obj["id"])

    return result
