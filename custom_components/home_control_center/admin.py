"""Admin-only Home Assistant HTTP endpoints backing the Home Control Center sidebar panel."""

from __future__ import annotations

import logging
import secrets
import time
from typing import Any

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers import area_registry, entity_registry

from .api import (
    BAR_DEFAULT_COLORS,
    DEFAULT_EXPORT_COLOR,
    DEFAULT_HERO_GOAL,
    DEFAULT_IMPORT_COLOR,
    DEFAULT_SOLAR_COLOR,
    DEFAULT_SOLAR_GOAL,
    ENERGY_LAYOUTS,
    MAX_ENERGY_BARS,
    MAX_ENERGY_DEVICES,
    MAX_ENERGY_FAVORITES,
    MAX_SECONDARY_RINGS,
    MAX_WIDGETS,
    RING_DEFAULT_COLORS,
    _async_build_energy,
    _async_get_ha_energy_sources,
    _discover_all_energy_devices,
    _find_device_power_sensor,
    current,
    default_goal_for_unit,
    json_no_store,
    normalize_display_settings,
    read_json_body,
    sanitize_hex_color,
)

_LOGGER = logging.getLogger(__name__)

WIDGET_DOMAINS = ("sensor", "binary_sensor", "weather", "climate", "number", "input_number")
ONLINE_WINDOW_S = 90.0


def _is_admin(request: web.Request) -> bool:
    """Return True only when the authenticated Home Assistant user is an administrator."""
    user = request.get("hass_user") if hasattr(request, "get") else None
    return bool(user and getattr(user, "is_admin", False))


def _normalize_layout_for_editor(raw: Any) -> str:
    """Map legacy layout names to the modern HomeWizard layout identifiers for the UI editor."""
    if raw in ("hw_left", "hero_center", "hero_top", "grid_even"):
        return str(raw)
    if raw in ("grid_2", "grid_3", "single_row"):
        return "grid_even"
    return "hw_left"


def _normalize_gauge_config(
    raw_items: Any,
    max_items: int,
    palette: tuple[str, ...],
    hass: Any | None = None,
) -> list[dict[str, Any]]:
    """Sanitize a list of secondary ring or bar config dicts from admin input or storage."""
    if not isinstance(raw_items, list):
        return []
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items[:max_items]):
        if not isinstance(item, dict):
            continue
        eid = item.get("entity_id")
        if not isinstance(eid, str) or "." not in eid or len(eid) > 128:
            continue
        label = str(item.get("label") or "").strip()[:32]
        unit = None
        if hass is not None:
            st = hass.states.get(eid)
            if st:
                unit = st.attributes.get("unit_of_measurement")
        try:
            goal = float(item.get("goal")) if item.get("goal") is not None else default_goal_for_unit(unit)
        except (TypeError, ValueError):
            goal = default_goal_for_unit(unit)
        if goal <= 0.0 or goal > 1_000_000.0:
            goal = default_goal_for_unit(unit)
        color = sanitize_hex_color(item.get("color"), palette[idx % len(palette)])
        out.append(
            {
                "entity_id": eid,
                "label": label,
                "goal": round(goal, 3),
                "color": color,
            }
        )
    return out


def validate_admin_profile_payload(
    hass: Any,
    payload: dict[str, Any],
    existing: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate and normalize an admin profile save request (preserving secret token_hash)."""
    old = dict(existing) if isinstance(existing, dict) else {}

    name = str(payload.get("name") or "").strip()
    if not name:
        return None, "Voer een schermnaam in."
    if len(name) > 80:
        return None, "Schermnaam mag maximaal 80 tekens bevatten."

    area = str(payload.get("area") or "").strip()
    if not area or len(area) > 128:
        return None, "Kies een kamer voor dit scherm."

    media_player = payload.get("media_player")
    if media_player is not None:
        media_player = str(media_player).strip() or None
        if media_player and (not media_player.startswith("media_player.") or len(media_player) > 128):
            return None, "Ongeldige mediaspeler."

    raw_widgets = payload.get("widgets")
    widgets: list[str] = []
    if isinstance(raw_widgets, list):
        seen_w: set[str] = set()
        for w in raw_widgets:
            if isinstance(w, str) and "." in w and len(w) <= 128 and w not in seen_w:
                seen_w.add(w)
                widgets.append(w)
            if len(widgets) >= MAX_WIDGETS:
                break

    display = normalize_display_settings(payload.get("display", old.get("display")))

    raw_energy = payload.get("energy") if isinstance(payload.get("energy"), dict) else {}
    old_energy = old.get("energy") if isinstance(old.get("energy"), dict) else {}

    layout = str(raw_energy.get("layout") or old_energy.get("layout") or "hw_left")
    if layout not in ENERGY_LAYOUTS:
        layout = "hw_left"

    raw_hero = raw_energy.get("hero") if isinstance(raw_energy.get("hero"), dict) else {}
    hero_eid = str(raw_hero.get("entity_id") or "").strip() or None
    if hero_eid and (not hero_eid.startswith("sensor.") or len(hero_eid) > 128):
        return None, "Ongeldige sensor voor de grote energie-cirkel."
    try:
        hero_goal = float(raw_hero.get("goal", DEFAULT_HERO_GOAL))
    except (TypeError, ValueError):
        hero_goal = DEFAULT_HERO_GOAL
    if hero_goal <= 0.0 or hero_goal > 1_000_000.0:
        hero_goal = DEFAULT_HERO_GOAL
    hero_cfg = {
        "entity_id": hero_eid,
        "goal": round(hero_goal, 2),
        "import_color": sanitize_hex_color(raw_hero.get("import_color"), DEFAULT_IMPORT_COLOR),
        "export_color": sanitize_hex_color(raw_hero.get("export_color"), DEFAULT_EXPORT_COLOR),
    }

    raw_solar = raw_energy.get("solar") if isinstance(raw_energy.get("solar"), dict) else {}
    solar_eid = str(raw_solar.get("entity_id") or "").strip() or None
    if solar_eid and (not solar_eid.startswith("sensor.") or len(solar_eid) > 128):
        return None, "Ongeldige omvormer-sensor voor zonne-productie."
    try:
        solar_goal = float(raw_solar.get("goal", DEFAULT_SOLAR_GOAL))
    except (TypeError, ValueError):
        solar_goal = DEFAULT_SOLAR_GOAL
    if solar_goal <= 0.0 or solar_goal > 1_000_000.0:
        solar_goal = DEFAULT_SOLAR_GOAL
    solar_cfg = {
        "enabled": bool(raw_solar.get("enabled")),
        "entity_id": solar_eid,
        "goal": round(solar_goal, 2),
        "color": sanitize_hex_color(raw_solar.get("color"), DEFAULT_SOLAR_COLOR),
    }

    rings = _normalize_gauge_config(raw_energy.get("rings"), MAX_SECONDARY_RINGS, RING_DEFAULT_COLORS, hass)
    bars = _normalize_gauge_config(raw_energy.get("bars"), MAX_ENERGY_BARS, BAR_DEFAULT_COLORS, hass)

    raw_devices = raw_energy.get("devices") if isinstance(raw_energy.get("devices"), list) else old_energy.get("devices") or []
    devices: list[str] = []
    seen_d: set[str] = set()
    for d in raw_devices:
        if isinstance(d, str) and d.startswith("sensor.") and len(d) <= 128 and d not in seen_d:
            seen_d.add(d)
            devices.append(d)
        if len(devices) >= MAX_ENERGY_DEVICES:
            break

    raw_favs = raw_energy.get("favorites") if isinstance(raw_energy.get("favorites"), list) else old_energy.get("favorites") or []
    favorites: list[str] = []
    seen_f: set[str] = set()
    for f in raw_favs:
        if isinstance(f, str) and f.startswith("sensor.") and len(f) <= 128 and f not in seen_f:
            seen_f.add(f)
            favorites.append(f)
        if len(favorites) >= MAX_ENERGY_FAVORITES:
            break

    grid_price_raw = raw_energy.get("grid_price_eur", old_energy.get("grid_price_eur"))
    gas_price_raw = raw_energy.get("gas_price_eur", old_energy.get("gas_price_eur"))
    try:
        grid_price_eur = round(float(grid_price_raw), 4) if grid_price_raw not in (None, "") and float(grid_price_raw) >= 0 else None
    except (TypeError, ValueError):
        grid_price_eur = None
    try:
        gas_price_eur = round(float(gas_price_raw), 4) if gas_price_raw not in (None, "") and float(gas_price_raw) >= 0 else None
    except (TypeError, ValueError):
        gas_price_eur = None

    energy_saved: dict[str, Any] = {
        **old_energy,
        "layout": layout,
        "hero": hero_cfg,
        "solar": solar_cfg,
        "rings": rings,
        "bars": bars,
        "devices": devices,
        "favorites": favorites,
        "grid_power": hero_eid,
        "solar_power": solar_eid if solar_cfg["enabled"] else old_energy.get("solar_power"),
        "grid_price_eur": grid_price_eur,
        "gas_price_eur": gas_price_eur,
    }

    # Optional Ambient (Weather & Calendar), Security (Alarm), Cameras, and Assist settings.
    raw_amb = payload.get("ambient") if isinstance(payload.get("ambient"), dict) else old.get("ambient") or {}
    weather_eid = str(raw_amb.get("weather_entity") or "").strip() or None
    if weather_eid and (not weather_eid.startswith("weather.") or len(weather_eid) > 128):
        weather_eid = None
    cals: list[str] = []
    if isinstance(raw_amb.get("calendars"), list):
        for c in raw_amb["calendars"]:
            if isinstance(c, str) and c.startswith("calendar.") and len(c) <= 128 and c not in cals:
                cals.append(c)
            if len(cals) >= 8:
                break
    try:
        max_ev = max(1, min(5, int(raw_amb.get("max_events", 3))))
    except (TypeError, ValueError):
        max_ev = 3
    try:
        look_h = max(2, min(72, int(raw_amb.get("lookahead_hours", 12))))
    except (TypeError, ValueError):
        look_h = 12
    ambient_saved = {
        "weather_entity": weather_eid,
        "calendars": cals,
        "max_events": max_ev,
        "lookahead_hours": look_h,
    }

    raw_sec = payload.get("security") if isinstance(payload.get("security"), dict) else old.get("security") or {}
    alarm_eid = str(raw_sec.get("alarm_entity") or "").strip() or None
    if alarm_eid and (not alarm_eid.startswith("alarm_control_panel.") or len(alarm_eid) > 128):
        alarm_eid = None
    security_saved = {"alarm_entity": alarm_eid}

    raw_cams = payload.get("cameras") if isinstance(payload.get("cameras"), list) else old.get("cameras") or []
    cameras_saved: list[str] = []
    for cm in raw_cams:
        if isinstance(cm, str) and cm.startswith("camera.") and len(cm) <= 128 and cm not in cameras_saved:
            cameras_saved.append(cm)
        if len(cameras_saved) >= 8:
            break

    raw_assist = payload.get("assist") if isinstance(payload.get("assist"), dict) else old.get("assist") or {}
    tts_mp = str(raw_assist.get("tts_player") or "").strip() or None
    if tts_mp and (not tts_mp.startswith("media_player.") or len(tts_mp) > 128):
        tts_mp = None
    prompts: list[str] = []
    if isinstance(raw_assist.get("quick_prompts"), list):
        for pr in raw_assist["quick_prompts"]:
            s = str(pr or "").strip()[:80]
            if s and s not in prompts:
                prompts.append(s)
            if len(prompts) >= 6:
                break
    assist_saved = {
        "tts_player": tts_mp,
        "quick_prompts": prompts,
    }

    saved = {
        **old,
        "name": name,
        "area": area,
        "media_player": media_player,
        "widgets": widgets,
        "display": display,
        "energy": energy_saved,
        "ambient": ambient_saved,
        "security": security_saved,
        "cameras": cameras_saved,
        "assist": assist_saved,
    }
    return saved, None


def _collect_entity_catalog(hass: Any) -> dict[str, list[dict[str, Any]]]:
    """Collect sorted areas, media players, sensors, and widget entities for admin selectors."""
    areas_reg = area_registry.async_get(hass)
    ent_reg = entity_registry.async_get(hass)

    areas: list[dict[str, str]] = []
    raw_areas = getattr(areas_reg, "areas", None)
    if isinstance(raw_areas, dict):
        area_iter = raw_areas.values()
    elif hasattr(areas_reg, "async_list_areas"):
        area_iter = areas_reg.async_list_areas()
    else:
        area_iter = getattr(areas_reg, "entities", {}).values()
    for a in area_iter:
        areas.append({"id": a.id, "name": a.name})
    areas.sort(key=lambda item: item["name"].lower())

    media_players: list[dict[str, Any]] = []
    sensors: list[dict[str, Any]] = []
    widget_entities: list[dict[str, Any]] = []
    weathers: list[dict[str, Any]] = []
    calendars: list[dict[str, Any]] = []
    alarms: list[dict[str, Any]] = []
    cameras: list[dict[str, Any]] = []

    all_states = (
        list(hass.states.async_all())
        if hasattr(hass.states, "async_all")
        else list(getattr(hass.states, "entities", {}).values())
    )
    for st in all_states:
        eid = getattr(st, "entity_id", "")
        if "." not in eid:
            continue
        reg_entry = ent_reg.async_get(eid)
        if reg_entry and reg_entry.disabled_by:
            continue
        domain = eid.split(".", 1)[0]
        attrs = getattr(st, "attributes", {}) or {}
        name = getattr(st, "name", None) or attrs.get("friendly_name") or eid
        state_val = None if st.state in ("unavailable", "unknown", "") else st.state
        unit = str(attrs["unit_of_measurement"]) if attrs.get("unit_of_measurement") is not None else None
        dc = str(attrs["device_class"]) if attrs.get("device_class") is not None else None
        sc = str(attrs["state_class"]) if attrs.get("state_class") is not None else None

        if domain == "media_player":
            media_players.append({"id": eid, "name": name, "state": state_val})
        elif domain == "weather":
            weathers.append({"id": eid, "name": name, "state": state_val})
        elif domain == "calendar":
            calendars.append({"id": eid, "name": name, "state": state_val})
        elif domain == "alarm_control_panel":
            alarms.append({"id": eid, "name": name, "state": state_val})
        elif domain == "camera":
            cameras.append({"id": eid, "name": name, "state": state_val})
        elif domain in ("sensor", "number", "input_number", "counter"):
            sensors.append(
                {
                    "id": eid,
                    "name": name,
                    "state": state_val,
                    "unit": unit,
                    "device_class": dc,
                    "state_class": sc,
                }
            )
        if domain in WIDGET_DOMAINS:
            widget_entities.append({"id": eid, "name": name, "state": state_val, "unit": unit})

    media_players.sort(key=lambda item: item["name"].lower())
    sensors.sort(key=lambda item: item["name"].lower())
    widget_entities.sort(key=lambda item: item["name"].lower())
    weathers.sort(key=lambda item: item["name"].lower())
    calendars.sort(key=lambda item: item["name"].lower())
    alarms.sort(key=lambda item: item["name"].lower())
    cameras.sort(key=lambda item: item["name"].lower())
    return {
        "areas": areas,
        "media_players": media_players,
        "sensors": sensors,
        "widget_entities": widget_entities,
        "weathers": weathers,
        "calendars": calendars,
        "alarms": alarms,
        "cameras": cameras,
    }


async def async_build_admin_config(hass: Any, bridge: Any) -> dict[str, Any]:
    """Assemble the complete sanitized configuration payload for the HA sidebar panel."""
    areas_reg = area_registry.async_get(hass)
    ent_reg = entity_registry.async_get(hass)
    ha_sources = await _async_get_ha_energy_sources(hass)
    catalog = _collect_entity_catalog(hass)

    default_grid_power = (
        (ha_sources["grid_power"][0] if ha_sources["grid_power"] else None)
        or _find_device_power_sensor(hass, ent_reg, ha_sources["grid_from"])
    )
    default_solar_power = (
        (ha_sources["solar_power"][0] if ha_sources["solar_power"] else None)
        or _find_device_power_sensor(hass, ent_reg, ha_sources["solar"])
    )
    discovered_devices = _discover_all_energy_devices(hass, ent_reg, ha_sources, [])

    now_ts = time.time()
    profiles_out: list[dict[str, Any]] = []
    for pid, prof in bridge.profiles.items():
        area = areas_reg.async_get_area(prof.get("area", ""))
        seen = bridge.last_seen.get(pid) or {}
        last_ts = seen.get("ts")
        age_s = int(now_ts - last_ts) if isinstance(last_ts, (int, float)) else None
        online = age_s is not None and age_s <= ONLINE_WINDOW_S

        energy_live = await _async_build_energy(
            hass, ent_reg, prof, period="day", stat_cache=bridge.stat_cache
        )
        cfg_e = prof.get("energy") or {}
        hero_cfg = cfg_e.get("hero") if isinstance(cfg_e.get("hero"), dict) else {}
        solar_cfg = cfg_e.get("solar") if isinstance(cfg_e.get("solar"), dict) else {}

        # Pre-populate rings in editor from explicit rings OR from current live-resolved rings.
        if isinstance(cfg_e.get("rings"), list):
            rings_cfg = _normalize_gauge_config(cfg_e["rings"], MAX_SECONDARY_RINGS, RING_DEFAULT_COLORS, hass)
        else:
            rings_cfg = [
                {
                    "entity_id": r["id"],
                    "label": r["name"],
                    "goal": r["goal"],
                    "color": r["color"],
                }
                for r in energy_live.get("rings", [])
                if isinstance(r.get("id"), str) and r["id"].startswith("sensor.")
            ]

        bars_cfg = _normalize_gauge_config(cfg_e.get("bars"), MAX_ENERGY_BARS, BAR_DEFAULT_COLORS, hass)

        radio_favs = [
            {"id": fav.get("id", ""), "name": fav.get("name", fav.get("id", ""))}
            for fav in (prof.get("radio_favorites") or [])
            if isinstance(fav, dict) and fav.get("id")
        ]

        profiles_out.append(
            {
                "id": pid,
                "name": prof.get("name", ""),
                "area": prof.get("area", ""),
                "area_name": area.name if area else prof.get("area", ""),
                "media_player": prof.get("media_player") or "",
                "widgets": list(prof.get("widgets") or []),
                "paired": bool(prof.get("token_hash")),
                "online": online,
                "last_seen_s": age_s,
                "firmware": seen.get("fw"),
                "display": normalize_display_settings(prof.get("display")),
                "energy": {
                    "layout": _normalize_layout_for_editor(cfg_e.get("layout")),
                    "hero": {
                        "entity_id": hero_cfg.get("entity_id") or cfg_e.get("grid_power") or "",
                        "goal": float(hero_cfg.get("goal", DEFAULT_HERO_GOAL)),
                        "import_color": sanitize_hex_color(hero_cfg.get("import_color"), DEFAULT_IMPORT_COLOR),
                        "export_color": sanitize_hex_color(hero_cfg.get("export_color"), DEFAULT_EXPORT_COLOR),
                    },
                    "solar": {
                        "enabled": bool(solar_cfg.get("enabled")),
                        "entity_id": solar_cfg.get("entity_id") or cfg_e.get("solar_power") or "",
                        "goal": float(solar_cfg.get("goal", DEFAULT_SOLAR_GOAL)),
                        "color": sanitize_hex_color(solar_cfg.get("color"), DEFAULT_SOLAR_COLOR),
                    },
                    "rings": rings_cfg,
                    "bars": bars_cfg,
                    "grid_price_eur": cfg_e.get("grid_price_eur"),
                    "gas_price_eur": cfg_e.get("gas_price_eur"),
                    "devices": list(cfg_e.get("devices") or []),
                    "favorites": list(cfg_e.get("favorites") or []),
                },
                "energy_live": {
                    "hero": energy_live["hero"],
                    "solar_ring": energy_live["solar_ring"],
                    "rings": energy_live["rings"],
                    "bars": energy_live["bars"],
                    "devices": energy_live["devices"],
                },
                "ambient": {
                    "weather_entity": (prof.get("ambient") or {}).get("weather_entity") or "",
                    "calendars": list((prof.get("ambient") or {}).get("calendars") or []),
                    "max_events": int((prof.get("ambient") or {}).get("max_events", 3)),
                    "lookahead_hours": int((prof.get("ambient") or {}).get("lookahead_hours", 12)),
                },
                "security": {
                    "alarm_entity": (prof.get("security") or {}).get("alarm_entity") or "",
                },
                "cameras": list(prof.get("cameras") or []),
                "assist": {
                    "tts_player": (prof.get("assist") or {}).get("tts_player") or "",
                    "quick_prompts": list((prof.get("assist") or {}).get("quick_prompts") or []),
                },
                "radio_favorites": radio_favs,
            }
        )

    profiles_out.sort(key=lambda item: item["name"].lower())
    return {
        "profiles": profiles_out,
        "areas": catalog["areas"],
        "media_players": catalog["media_players"],
        "sensors": catalog["sensors"],
        "widget_entities": catalog["widget_entities"],
        "weathers": catalog["weathers"],
        "calendars": catalog["calendars"],
        "alarms": catalog["alarms"],
        "cameras": catalog["cameras"],
        "ha_energy_defaults": {
            "grid_power": default_grid_power,
            "solar_power": default_solar_power,
            "gas": ha_sources["gas"][0] if ha_sources["gas"] else None,
            "water": ha_sources["water"][0] if ha_sources["water"] else None,
            "discovered_devices": discovered_devices,
        },
    }


class AdminBaseView(HomeAssistantView):
    """Home Assistant authenticated admin view."""

    requires_auth = True

    def __init__(self, hass: Any) -> None:
        self.hass = hass


class AdminConfigView(AdminBaseView):
    """Return all displays, HA registries, and live preview values for the sidebar panel."""

    url = "/api/home_control_center/admin/config"
    name = "api:home_control_center:admin:config"

    async def get(self, request: web.Request) -> web.Response:
        if not _is_admin(request):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        payload = await async_build_admin_config(self.hass, bridge)
        return json_no_store(payload)


class AdminProfileView(AdminBaseView):
    """Create or update a display profile from the HA sidebar panel."""

    url = "/api/home_control_center/admin/profile"
    name = "api:home_control_center:admin:profile"

    async def post(self, request: web.Request) -> web.Response:
        if not _is_admin(request):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        data = await read_json_body(request)
        if not data:
            return json_no_store({"error": "invalid_request"}, 400)

        profiles = dict(bridge.profiles)
        raw_id = data.get("id")
        if isinstance(raw_id, str) and raw_id.strip():
            profile_id = raw_id.strip()
            if profile_id not in profiles:
                return json_no_store({"error": "not_found"}, 404)
            existing = profiles[profile_id]
        else:
            if len(profiles) >= 64:
                return json_no_store({"error": "too_many_profiles", "message": "Maximaal 64 schermen bereikt."}, 400)
            profile_id = secrets.token_hex(16)
            existing = None

        saved, err = validate_admin_profile_payload(self.hass, data, existing=existing)
        if err or saved is None:
            return json_no_store({"error": "validation_error", "message": err or "Ongeldige invoer."}, 400)

        profiles[profile_id] = saved
        bridge.save(profiles)
        _LOGGER.info("Admin saved display profile '%s' (%s)", saved["name"], profile_id)
        return json_no_store({"ok": True, "profile_id": profile_id})


class AdminProfileActionView(AdminBaseView):
    """Execute admin actions: issue pairing code, revoke token, delete display, remove radio favorite."""

    url = "/api/home_control_center/admin/profile/action"
    name = "api:home_control_center:admin:profile:action"

    async def post(self, request: web.Request) -> web.Response:
        if not _is_admin(request):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        data = await read_json_body(request)
        if not data:
            return json_no_store({"error": "invalid_request"}, 400)

        action = data.get("action")
        if action == "pair":
            if not bridge.profiles:
                return json_no_store({"error": "no_profiles", "message": "Maak eerst een scherm aan."}, 400)
            code = bridge.pairing.issue()
            return json_no_store({"ok": True, "code": code, "expires_in": 300})

        profile_id = data.get("profile_id")
        if not isinstance(profile_id, str) or profile_id not in bridge.profiles:
            return json_no_store({"error": "not_found"}, 404)

        profiles = dict(bridge.profiles)
        if action == "revoke":
            profiles[profile_id] = {**profiles[profile_id], "token_hash": None}
            bridge.save(profiles)
            return json_no_store({"ok": True})

        if action == "delete":
            profiles.pop(profile_id, None)
            bridge.last_seen.pop(profile_id, None)
            bridge.save(profiles)
            return json_no_store({"ok": True})

        if action == "remove_radio_favorite":
            media_id = data.get("media_id")
            if not isinstance(media_id, str) or not media_id:
                return json_no_store({"error": "invalid_request"}, 400)
            prof = dict(profiles[profile_id])
            favs = [f for f in (prof.get("radio_favorites") or []) if f.get("id") != media_id]
            prof["radio_favorites"] = favs
            profiles[profile_id] = prof
            bridge.save(profiles)
            return json_no_store({"ok": True})

        return json_no_store({"error": "unknown_action"}, 400)
