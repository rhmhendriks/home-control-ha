"""Bundled Home Assistant feature endpoints: Ambient (Time/Weather/Calendar), Security, Cameras, and Assist."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import logging
import re
import secrets
import time
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers import entity_registry

_LOGGER = logging.getLogger(__name__)

CALENDAR_CACHE_TTL = 60.0
MAX_CAMERAS = 8
MAX_CALENDARS = 8
MAX_QUICK_PROMPTS = 6
MAX_ALARM_USERS = 24
MAX_SNAP_W = 640
MAX_SNAP_H = 400
PIN_RE = re.compile(r"^\d{6,10}$")

ALLOWED_TIMEZONES = (
    "Europe/Amsterdam",
    "Europe/Brussels",
    "Europe/Berlin",
    "Europe/Paris",
    "Europe/London",
    "UTC",
)

DUTCH_WEEKDAYS = ("maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag")
DUTCH_MONTHS = (
    "",
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
)

WEATHER_NL = {
    "clear-night": "Heldere nacht",
    "cloudy": "Bewolkt",
    "exceptional": "Uitzonderlijk",
    "fog": "Mist",
    "hail": "Hagel",
    "lightning": "Onweer",
    "lightning-rainy": "Onweer & regen",
    "partlycloudy": "Half bewolkt",
    "pouring": "Stortregen",
    "rainy": "Regen",
    "snowy": "Sneeuw",
    "snowy-rainy": "Natte sneeuw",
    "sunny": "Zonnig",
    "windy": "Winderig",
    "windy-variant": "Winderig",
}

ALARM_ACTIONS = {
    "alarm_disarm",
    "alarm_arm_home",
    "alarm_arm_away",
    "alarm_arm_night",
    "alarm_arm_vacation",
}

SECURITY_SENSOR_CLASSES = {"door", "window", "garage_door", "motion", "smoke", "safety", "gas", "moisture", "lock"}

DEFAULT_QUICK_PROMPTS = [
    "Zet alle lampen uit",
    "Hoe warm is het buiten?",
    "Wat staat er vandaag in mijn agenda?",
]


def _local_now(tz_name: str | None = None) -> datetime:
    """Return local datetime using the selected IANA timezone, HA timezone, or UTC."""
    if tz_name and tz_name in ALLOWED_TIMEZONES:
        try:
            return datetime.now(ZoneInfo(tz_name))
        except Exception:  # noqa: BLE001
            pass
    try:
        from homeassistant.util import dt as dt_util  # noqa: PLC0415

        return dt_util.now()
    except Exception:  # noqa: BLE001
        return datetime.now(timezone.utc)


def _all_domain_states(hass: Any, domain: str) -> list[Any]:
    """Return all enabled states for a given domain across HA and unit test stubs."""
    ent_reg = entity_registry.async_get(hass)
    if hasattr(hass.states, "async_all"):
        raw = list(hass.states.async_all(domain))
    else:
        raw = [
            st
            for st in getattr(hass.states, "entities", {}).values()
            if getattr(st, "entity_id", "").startswith(f"{domain}.")
        ]
    out: list[Any] = []
    for st in raw:
        entry = ent_reg.async_get(st.entity_id)
        if entry and (entry.disabled_by or entry.hidden_by):
            continue
        out.append(st)
    out.sort(key=lambda s: (getattr(s, "name", None) or s.entity_id).lower())
    return out


def format_dutch_clock(now: datetime | None = None, tz_name: str | None = None) -> dict[str, str]:
    """Format local time (HH:MM) and Dutch date string for the Ambient header."""
    dt = now or _local_now(tz_name)
    return {
        "time": f"{dt.hour:02d}:{dt.minute:02d}",
        "date": f"{DUTCH_WEEKDAYS[dt.weekday()]} {dt.day} {DUTCH_MONTHS[dt.month]}",
        "timezone": tz_name if (tz_name and tz_name in ALLOWED_TIMEZONES) else "Europe/Amsterdam",
    }


def _hash_pin(pin: str, salt: str) -> str:
    """Compute a salted SHA-256 digest for a 6-10 digit alarm PIN."""
    return hashlib.sha256(f"{salt}:{pin}".encode("utf-8")).hexdigest()


def create_alarm_user(
    name: str,
    pin: str,
    kind: str = "permanent",
    valid_from: str | None = None,
    valid_until: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate and construct a hashed alarm user record (6-10 digit PIN required)."""
    clean_name = (name or "").strip()[:48]
    if not clean_name:
        return None, "Voer een gebruikersnaam in."
    clean_pin = (pin or "").strip()
    if not PIN_RE.match(clean_pin):
        return None, "De pincode moet uit 6 tot 10 cijfers bestaan."
    clean_kind = kind if kind in ("permanent", "once", "temporary") else "permanent"

    vf_norm = None
    vu_norm = None
    if clean_kind == "temporary":
        try:
            dt_from = datetime.fromisoformat((valid_from or "").strip().replace("Z", "+00:00"))
            dt_until = datetime.fromisoformat((valid_until or "").strip().replace("Z", "+00:00"))
        except ValueError:
            return None, "Vul geldige begin- en einddatum/tijd in voor een tijdelijke code."
        if dt_from.tzinfo is None:
            dt_from = dt_from.replace(tzinfo=timezone.utc)
        if dt_until.tzinfo is None:
            dt_until = dt_until.replace(tzinfo=timezone.utc)
        if dt_until <= dt_from:
            return None, "Eindtijd moet na de begintijd liggen."
        vf_norm = dt_from.astimezone(timezone.utc).isoformat()
        vu_norm = dt_until.astimezone(timezone.utc).isoformat()

    salt = secrets.token_hex(16)
    return {
        "id": secrets.token_hex(8),
        "name": clean_name,
        "kind": clean_kind,
        "salt": salt,
        "pin_hash": _hash_pin(clean_pin, salt),
        "once_stage": "ready" if clean_kind == "once" else None,
        "valid_from": vf_norm,
        "valid_until": vu_norm,
        "created_at": int(time.time()),
        "last_used_at": None,
    }, None


def sanitize_alarm_users(users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return non-secret metadata for alarm users (never leaking salt or pin_hash)."""
    out: list[dict[str, Any]] = []
    for u in users or []:
        if not isinstance(u, dict) or not u.get("id"):
            continue
        out.append(
            {
                "id": u["id"],
                "name": u.get("name", ""),
                "kind": u.get("kind", "permanent"),
                "once_stage": u.get("once_stage"),
                "valid_from": u.get("valid_from"),
                "valid_until": u.get("valid_until"),
                "last_used_at": u.get("last_used_at"),
            }
        )
    return out


def verify_and_consume_alarm_pin(
    users: list[dict[str, Any]],
    pin: str,
    action: str,
    now_utc: datetime | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str | None]:
    """Verify a 6-10 digit PIN against permanent, one-time (disarm+arm), or temporary users."""
    clean_pin = (pin or "").strip()
    if not PIN_RE.match(clean_pin):
        return None, users, "Voer een geldige code van 6 tot 10 cijfers in."
    if not users:
        return None, users, "Voeg eerst een alarmgebruiker (6–10 cijfers) toe in het HA zijmenu."

    now = now_utc or datetime.now(timezone.utc)
    updated_users = [dict(u) for u in users]
    is_disarm = action == "alarm_disarm"

    for u in updated_users:
        salt = u.get("salt")
        stored_hash = u.get("pin_hash")
        if not salt or not stored_hash:
            continue
        if not hmac.compare_digest(stored_hash, _hash_pin(clean_pin, salt)):
            continue

        kind = u.get("kind", "permanent")
        if kind == "once":
            stage = u.get("once_stage", "ready")
            if stage == "used":
                return None, users, "Deze eenmalige code is al verbruikt (uit- en aangezet)."
            if is_disarm:
                if stage != "ready":
                    return None, users, "Deze eenmalige code is al gebruikt om uit te schakelen."
                u["once_stage"] = "disarmed"
            else:
                if stage == "disarmed":
                    u["once_stage"] = "used"
                elif stage == "ready":
                    # Allow arming once if user arms first, mark used.
                    u["once_stage"] = "used"
        elif kind == "temporary":
            vf = u.get("valid_from")
            vu = u.get("valid_until")
            try:
                dt_from = datetime.fromisoformat(str(vf).replace("Z", "+00:00"))
                dt_until = datetime.fromisoformat(str(vu).replace("Z", "+00:00"))
            except ValueError:
                return None, users, "Tijdelijke code heeft een ongeldige geldigheidsperiode."
            if now < dt_from:
                return None, users, "Deze tijdelijke code is nog niet geldig."
            if now > dt_until:
                return None, users, "Deze tijdelijke code is verlopen."

        u["last_used_at"] = int(time.time())
        return u, updated_users, None

    return None, users, "Onjuiste pincode."


def build_weather_summary(hass: Any, profile: dict[str, Any]) -> dict[str, Any] | None:
    """Read configured or auto-discovered weather.* entity into a compact ambient weather dict."""
    amb_cfg = profile.get("ambient") if isinstance(profile.get("ambient"), dict) else {}
    eid = amb_cfg.get("weather_entity") or None
    st = hass.states.get(eid) if eid else None
    if st is None:
        all_w = _all_domain_states(hass, "weather")
        st = all_w[0] if all_w else None
        eid = st.entity_id if st else None
    if st is None or st.state in ("unavailable", "unknown", ""):
        return None

    attrs = st.attributes or {}
    temp = attrs.get("temperature")
    unit = str(attrs.get("temperature_unit") or "°C")
    hum = attrs.get("humidity")
    cond = str(st.state)
    high = None
    low = None
    forecast = attrs.get("forecast")
    if isinstance(forecast, list) and forecast and isinstance(forecast[0], dict):
        high = forecast[0].get("temperature")
        low = forecast[0].get("templow")

    return {
        "id": eid,
        "name": getattr(st, "name", None) or eid,
        "condition": cond,
        "condition_nl": WEATHER_NL.get(cond, cond.replace("-", " ").capitalize()),
        "temp": round(float(temp), 1) if isinstance(temp, (int, float)) else None,
        "unit": unit,
        "humidity": int(round(float(hum))) if isinstance(hum, (int, float)) else None,
        "high": round(float(high), 1) if isinstance(high, (int, float)) else None,
        "low": round(float(low), 1) if isinstance(low, (int, float)) else None,
    }


def _parse_event_dt(raw: Any, local_tz: Any) -> tuple[datetime | None, bool]:
    """Parse an ISO calendar start string into (local datetime, is_all_day)."""
    if not isinstance(raw, str) or not raw:
        return None, False
    s = raw.strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=local_tz)
            return dt, True
        except ValueError:
            return None, False
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=local_tz)
        else:
            dt = dt.astimezone(local_tz)
        return dt, False
    except ValueError:
        return None, False


def select_ambient_agenda(
    events: list[dict[str, Any]],
    max_events: int = 3,
) -> list[dict[str, Any]]:
    """Select up to max_events entries, always reserving 1 slot for the earliest timed event."""
    all_day = [e for e in events if e.get("all_day")]
    timed = [e for e in events if not e.get("all_day")]
    if not timed:
        return all_day[:max_events]
    if not all_day:
        return timed[:max_events]
    all_day_keep = min(len(all_day), max(0, max_events - 1))
    picked = all_day[:all_day_keep]
    picked.extend(timed[: max(0, max_events - len(picked))])
    return picked[:max_events]


async def async_build_agenda(
    hass: Any,
    profile: dict[str, Any],
    calendar_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] | None = None,
    now_local: datetime | None = None,
) -> list[dict[str, Any]]:
    """Query configured or auto-discovered HA calendar.* entities via calendar.get_events with 60s cache."""
    amb_cfg = profile.get("ambient") if isinstance(profile.get("ambient"), dict) else {}
    cfg_cals = [c for c in (amb_cfg.get("calendars") or []) if isinstance(c, str) and c.startswith("calendar.")][:MAX_CALENDARS]
    if cfg_cals:
        cal_ids = cfg_cals
    else:
        cal_ids = [st.entity_id for st in _all_domain_states(hass, "calendar")[:MAX_CALENDARS]]
    if not cal_ids:
        return []

    try:
        max_events = max(1, min(5, int(amb_cfg.get("max_events", 3))))
    except (TypeError, ValueError):
        max_events = 3
    try:
        lookahead_h = max(2, min(72, int(amb_cfg.get("lookahead_hours", 12))))
    except (TypeError, ValueError):
        lookahead_h = 12

    now_mono = time.monotonic()
    cache_key = (tuple(cal_ids), max_events, lookahead_h)
    if calendar_cache is not None and cache_key in calendar_cache:
        cached_at, cached_items = calendar_cache[cache_key]
        if now_mono - cached_at < CALENDAR_CACHE_TTL:
            return cached_items

    disp_tz = (profile.get("display") or {}).get("timezone") if isinstance(profile.get("display"), dict) else None
    now = now_local or _local_now(disp_tz)
    start_window = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_window = now + timedelta(hours=lookahead_h)
    raw_items: list[tuple[bool, datetime, dict[str, Any]]] = []

    services = getattr(hass, "services", None)
    if services and hasattr(services, "has_service") and services.has_service("calendar", "get_events"):
        try:
            resp = await services.async_call(
                "calendar",
                "get_events",
                {
                    "entity_id": cal_ids,
                    "start_date_time": start_window.isoformat(),
                    "end_date_time": end_window.isoformat(),
                },
                blocking=True,
                return_response=True,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.debug("calendar.get_events query failed", exc_info=True)
            resp = None

        if isinstance(resp, dict):
            for cid, cdata in resp.items():
                st = hass.states.get(cid)
                cname = (getattr(st, "name", None) or cid.split(".", 1)[-1])[:32]
                for ev in (cdata.get("events") if isinstance(cdata, dict) else []) or []:
                    if not isinstance(ev, dict):
                        continue
                    summary = str(ev.get("summary") or "").strip()[:64]
                    if not summary:
                        continue
                    ev_dt, is_all_day = _parse_event_dt(ev.get("start"), now.tzinfo)
                    if ev_dt is None:
                        continue
                    if not is_all_day and ev_dt < now - timedelta(minutes=30):
                        end_dt, _ = _parse_event_dt(ev.get("end"), now.tzinfo)
                        if not end_dt or end_dt <= now:
                            continue
                    if is_all_day and ev_dt.date() > now.date():
                        continue
                    raw_items.append(
                        (
                            not is_all_day,
                            ev_dt,
                            {
                                "summary": summary,
                                "start": "" if is_all_day else f"{ev_dt.hour:02d}:{ev_dt.minute:02d}",
                                "all_day": is_all_day,
                                "calendar": cname,
                            },
                        )
                    )

    raw_items.sort(key=lambda t: (t[0], t[1]))
    picked = select_ambient_agenda([t[2] for t in raw_items], max_events=max_events)
    if calendar_cache is not None:
        if len(calendar_cache) >= 16:
            calendar_cache.clear()
        calendar_cache[cache_key] = (now_mono, picked)
    return picked


async def async_build_ambient_context(
    hass: Any,
    profile: dict[str, Any],
    calendar_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] | None = None,
    now_local: datetime | None = None,
) -> dict[str, Any]:
    """Assemble local clock/date (using display timezone), weather, and upcoming agenda."""
    disp_tz = (profile.get("display") or {}).get("timezone") if isinstance(profile.get("display"), dict) else None
    clock = format_dutch_clock(now_local, tz_name=disp_tz)
    weather = build_weather_summary(hass, profile)
    agenda = await async_build_agenda(hass, profile, calendar_cache=calendar_cache, now_local=now_local)
    return {
        "time": clock["time"],
        "date": clock["date"],
        "timezone": clock["timezone"],
        "weather": weather,
        "agenda": agenda,
    }


def _resolve_alarm_entities(hass: Any, profile: dict[str, Any]) -> list[Any]:
    """Resolve all enabled alarm_control_panel.* entities (supporting both Ring and Tuya simultaneously)."""
    all_panels = _all_domain_states(hass, "alarm_control_panel")
    sec_cfg = profile.get("security") if isinstance(profile.get("security"), dict) else {}
    primary_eid = sec_cfg.get("alarm_entity") or None
    if primary_eid:
        all_panels.sort(key=lambda s: (s.entity_id != primary_eid, (getattr(s, "name", None) or s.entity_id).lower()))
    return all_panels[:6]


def _serialize_alarm_panel(st: Any) -> dict[str, Any]:
    """Serialize one alarm_control_panel state including supported arm modes."""
    attrs = st.attributes or {}
    feats = int(attrs.get("supported_features") or 0)
    modes: list[str] = []
    if feats & 1:
        modes.append("armed_home")
    if feats & 2:
        modes.append("armed_away")
    if feats & 4:
        modes.append("armed_night")
    if feats & 32:
        modes.append("armed_vacation")
    if not modes:
        modes = ["armed_home", "armed_away", "armed_night"]
    return {
        "id": st.entity_id,
        "name": getattr(st, "name", None) or st.entity_id,
        "state": None if st.state in ("unavailable", "unknown", "") else st.state,
        "code_format": "number",
        "code_arm_required": True,
        "modes": modes,
    }


def build_security_status(hass: Any, profile: dict[str, Any], user_count: int = 0) -> dict[str, Any]:
    """Build multi-alarm (Ring & Tuya) status, supported arm modes, and open security sensors."""
    panel_states = _resolve_alarm_entities(hass, profile)
    panels = [_serialize_alarm_panel(st) for st in panel_states]
    primary = panels[0] if panels else None

    sensors: list[dict[str, Any]] = []
    for bs in _all_domain_states(hass, "binary_sensor"):
        attrs = bs.attributes or {}
        dc = str(attrs.get("device_class") or "")
        if dc not in SECURITY_SENSOR_CLASSES:
            continue
        is_open = bs.state == "on"
        sensors.append(
            {
                "id": bs.entity_id,
                "name": getattr(bs, "name", None) or bs.entity_id,
                "device_class": dc,
                "open": is_open,
            }
        )
    sensors.sort(key=lambda item: (not item["open"], item["name"].lower()))
    return {
        "panel": primary,
        "panels": panels,
        "sensors": sensors[:16],
        "open_count": sum(1 for s in sensors if s["open"]),
        "user_count": user_count,
    }


def validate_alarm_action(
    hass: Any,
    profile: dict[str, Any],
    entity_id: str,
    action: str,
    code: Any = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Validate an allowlisted alarm_control_panel action targeting any managed Ring/Tuya alarm."""
    if action not in ALARM_ACTIONS:
        return None
    allowed = {st.entity_id for st in _resolve_alarm_entities(hass, profile)}
    if entity_id not in allowed:
        return None
    service_data: dict[str, Any] = {"entity_id": entity_id}
    if isinstance(code, str) and code.strip():
        clean_code = code.strip()
        if len(clean_code) > 32:
            return None
        service_data["code"] = clean_code
    return "alarm_control_panel", action, service_data


_CAM_SUFFIX_MAP = (
    (" laatste opname", "Laatste opname", False),
    (" last recording", "Laatste opname", False),
    (" live-weergave", "Live-weergave", True),
    (" live weergave", "Live-weergave", True),
    (" live view", "Live-weergave", True),
    (" live", "Live-weergave", True),
)


def _split_camera_label(friendly_name: str) -> tuple[str, str, bool]:
    """Split a Ring/camera friendly name into (group_name, view_label, is_live)."""
    raw = (friendly_name or "").strip()
    low = raw.lower()
    for suffix, label, is_live in _CAM_SUFFIX_MAP:
        if low.endswith(suffix):
            base = raw[: len(raw) - len(suffix)].strip(" -_:")
            return (base or raw), label, is_live
    return raw, "Bekijken", True


def build_cameras_list(hass: Any, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Return physical cameras grouped by device/base name with per-entity view buttons."""
    cfg_cams = [c for c in (profile.get("cameras") or []) if isinstance(c, str) and c.startswith("camera.")]
    if cfg_cams:
        states = [hass.states.get(cid) for cid in cfg_cams if hass.states.get(cid)]
    else:
        states = [
            st
            for st in _all_domain_states(hass, "camera")
            if getattr(st, "state", None) not in ("unavailable", "unknown", "")
        ]

    ent_reg = entity_registry.async_get(hass)
    grouped: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for st in states:
        cid = st.entity_id
        fname = getattr(st, "name", None) or cid
        base_name, view_label, is_live = _split_camera_label(fname)
        entry = ent_reg.async_get(cid)
        dev_id = getattr(entry, "device_id", None) if entry else None
        gkey = f"dev:{dev_id}" if dev_id else f"name:{base_name.lower()}"
        if gkey not in grouped:
            grouped[gkey] = {
                "id": cid,
                "name": base_name,
                "state": None if st.state in ("unavailable", "unknown", "") else st.state,
                "views": [],
            }
            order.append(gkey)
        grp = grouped[gkey]
        if len(grp["views"]) < 3:
            grp["views"].append({"id": cid, "label": view_label, "live": is_live})
        # Prefer recording/last-recording as the default display state id if present, otherwise first.
        if grp["state"] is None and st.state not in ("unavailable", "unknown", ""):
            grp["state"] = st.state

    return [grouped[k] for k in order[:MAX_CAMERAS]]


def _convert_camera_image(raw_bytes: bytes, width: int, height: int, fmt: str) -> tuple[bytes, str] | None:
    """Resize a camera snapshot to fit width x height and encode as RGB565 or JPEG."""
    try:
        from PIL import Image  # noqa: PLC0415

        img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        src_w, src_h = img.size
        target_ratio = width / float(height)
        src_ratio = src_w / float(src_h) if src_h else target_ratio
        if src_ratio > target_ratio:
            crop_w = int(round(src_h * target_ratio))
            left = max(0, (src_w - crop_w) // 2)
            img = img.crop((left, 0, left + crop_w, src_h))
        else:
            crop_h = int(round(src_w / target_ratio))
            top = max(0, (src_h - crop_h) // 2)
            img = img.crop((0, top, src_w, top + crop_h))
        img = img.resize((width, height), Image.Resampling.BILINEAR)

        if fmt == "jpeg":
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=75)
            return buf.getvalue(), "image/jpeg"

        pixels = img.tobytes()
        out = bytearray(width * height * 2)
        j = 0
        for i in range(0, len(pixels), 3):
            rgb565 = ((pixels[i] & 0xF8) << 8) | ((pixels[i + 1] & 0xFC) << 3) | (pixels[i + 2] >> 3)
            out[j] = rgb565 & 0xFF
            out[j + 1] = (rgb565 >> 8) & 0xFF
            j += 2
        return bytes(out), "application/octet-stream"
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Camera snapshot conversion failed", exc_info=True)
        return None


async def async_get_camera_snapshot(
    hass: Any,
    profile: dict[str, Any],
    entity_id: str,
    width: int = 320,
    height: int = 180,
    fmt: str = "rgb565",
) -> tuple[bytes, str] | None:
    """Fetch a live snapshot from an allowed HA camera.* entity and scale it for the display."""
    cfg_cams = [c for c in (profile.get("cameras") or []) if isinstance(c, str) and c.startswith("camera.")]
    if cfg_cams:
        allowed_ids: set[str] = set()
        for c in build_cameras_list(hass, profile):
            allowed_ids.add(c["id"])
            for vw in c.get("views") or []:
                if isinstance(vw, dict) and vw.get("id"):
                    allowed_ids.add(vw["id"])
        if entity_id not in allowed_ids:
            _LOGGER.warning("Camera snapshot rejected (not in configured cameras): %s", entity_id)
            return None
    elif not hass.states.get(entity_id):
        _LOGGER.warning("Camera snapshot rejected (unknown entity): %s", entity_id)
        return None
    w = max(80, min(MAX_SNAP_W, width))
    h = max(60, min(MAX_SNAP_H, height))
    out_fmt = "jpeg" if fmt == "jpeg" else "rgb565"

    try:
        from homeassistant.components.camera import async_get_image  # noqa: PLC0415

        image = await async_get_image(hass, entity_id, timeout=12)
        raw = image.content if image else b""
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Failed fetching snapshot from %s", entity_id, exc_info=True)
        return None
    if not raw:
        _LOGGER.warning("Camera snapshot empty response from %s", entity_id)
        return None
    conv = await hass.async_add_executor_job(_convert_camera_image, raw, w, h, out_fmt)
    if not conv:
        _LOGGER.warning("Camera snapshot conversion returned None for %s (%d bytes)", entity_id, len(raw))
    return conv


def build_assist_config(hass: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Return configured Assist quick prompts and TTS player info for the display."""
    cfg = profile.get("assist") if isinstance(profile.get("assist"), dict) else {}
    prompts = [str(p).strip()[:80] for p in (cfg.get("quick_prompts") or []) if str(p).strip()][:MAX_QUICK_PROMPTS]
    if not prompts:
        prompts = list(DEFAULT_QUICK_PROMPTS)
    services = getattr(hass, "services", None)
    ready = bool(services and hasattr(services, "has_service") and services.has_service("conversation", "process"))
    return {
        "ready": ready,
        "tts_player": cfg.get("tts_player") or profile.get("media_player") or None,
        "quick_prompts": prompts,
    }


async def async_run_assist(
    hass: Any,
    profile: dict[str, Any],
    text_in: str,
    speak: bool = False,
) -> dict[str, Any]:
    """Process a natural-language Assist command through Home Assistant's Conversation integration."""
    prompt = text_in.strip()[:256]
    if not prompt:
        return {"ok": False, "reply": "Geen opdracht ontvangen."}
    services = getattr(hass, "services", None)
    if not services or not hasattr(services, "has_service") or not services.has_service("conversation", "process"):
        return {"ok": False, "reply": "Home Assistant Assist (conversation) is niet actief."}

    cfg = profile.get("assist") if isinstance(profile.get("assist"), dict) else {}
    service_data: dict[str, Any] = {"text": prompt}
    if cfg.get("agent_id"):
        service_data["agent_id"] = cfg["agent_id"]

    try:
        resp = await services.async_call(
            "conversation",
            "process",
            service_data,
            blocking=True,
            return_response=True,
        )
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("Assist conversation.process failed: %s", exc)
        return {"ok": False, "reply": "Assist kon de opdracht niet verwerken."}

    reply = "Uitgevoerd."
    intent_ok = True
    if isinstance(resp, dict):
        r_obj = resp.get("response") if isinstance(resp.get("response"), dict) else resp
        speech = r_obj.get("speech") if isinstance(r_obj, dict) else None
        if isinstance(speech, dict):
            plain = speech.get("plain")
            if isinstance(plain, dict) and isinstance(plain.get("speech"), str) and plain["speech"].strip():
                reply = plain["speech"].strip()[:240]
        if isinstance(r_obj, dict) and r_obj.get("response_type") == "error":
            intent_ok = False

    if speak and reply:
        tts_target = cfg.get("tts_player") or profile.get("media_player")
        if tts_target and services.has_service("tts", "cloud_say"):
            try:
                await services.async_call(
                    "tts",
                    "cloud_say",
                    {"entity_id": tts_target, "message": reply},
                    blocking=False,
                )
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Optional TTS announcement skipped", exc_info=True)

    return {"ok": True, "reply": reply, "intent_ok": intent_ok}


class SecurityView(HomeAssistantView):
    """Return all alarm control panel statuses (Ring/Tuya), supported modes, and open security sensors."""

    url = "/api/home_control_center/security"
    name = "api:home_control_center:security"
    requires_auth = False

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        _, profile = auth
        users = bridge.entry.data.get("alarm_users") or []
        return json_no_store(build_security_status(self.hass, profile, user_count=len(users)))


class AdminAlarmUsersView(HomeAssistantView):
    """Admin-only endpoints to manage 6-10 digit permanent, one-time, and temporary alarm codes."""

    url = "/api/home_control_center/admin/alarm_users"
    name = "api:home_control_center:admin:alarm_users"
    requires_auth = True

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        user = request.get("hass_user") if hasattr(request, "get") else None
        if not (user and getattr(user, "is_admin", False)):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        users = bridge.entry.data.get("alarm_users") or []
        return json_no_store({"users": sanitize_alarm_users(users)})

    async def post(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store, read_json_body  # noqa: PLC0415

        user = request.get("hass_user") if hasattr(request, "get") else None
        if not (user and getattr(user, "is_admin", False)):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        data = await read_json_body(request)
        if not data:
            return json_no_store({"error": "invalid_request"}, 400)

        action = data.get("action")
        users = list(bridge.entry.data.get("alarm_users") or [])

        if action == "add":
            if len(users) >= MAX_ALARM_USERS:
                return json_no_store({"error": "limit_reached", "message": "Maximaal 24 alarmgebruikers bereikt."}, 400)
            rec, err = create_alarm_user(
                str(data.get("name") or ""),
                str(data.get("pin") or ""),
                str(data.get("kind") or "permanent"),
                data.get("valid_from"),
                data.get("valid_until"),
            )
            if err or rec is None:
                return json_no_store({"error": "validation_error", "message": err or "Ongeldige code."}, 400)
            users.append(rec)
            self.hass.config_entries.async_update_entry(
                bridge.entry, data={**bridge.entry.data, "alarm_users": users}
            )
            return json_no_store({"ok": True, "users": sanitize_alarm_users(users)})

        if action == "delete":
            uid = data.get("id")
            if not isinstance(uid, str):
                return json_no_store({"error": "invalid_request"}, 400)
            users = [u for u in users if u.get("id") != uid]
            self.hass.config_entries.async_update_entry(
                bridge.entry, data={**bridge.entry.data, "alarm_users": users}
            )
            return json_no_store({"ok": True, "users": sanitize_alarm_users(users)})

        return json_no_store({"error": "unknown_action"}, 400)


class CamerasView(HomeAssistantView):
    """Return configured or auto-discovered cameras for the Camera's page."""

    url = "/api/home_control_center/cameras"
    name = "api:home_control_center:cameras"
    requires_auth = False

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        _, profile = auth
        return json_no_store({"cameras": build_cameras_list(self.hass, profile)})


class CameraSnapView(HomeAssistantView):
    """Return a resized RGB565 or JPEG live snapshot for an allowed camera entity."""

    url = "/api/home_control_center/camera/snap"
    name = "api:home_control_center:camera:snap"
    requires_auth = False

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        _, profile = auth
        q = request.query if hasattr(request, "query") else {}
        entity_id = q.get("entity_id", "")
        if not entity_id.startswith("camera.") or len(entity_id) > 128:
            return web.Response(status=204)
        try:
            w = int(q.get("w", "320"))
            h = int(q.get("h", "180"))
        except ValueError:
            w, h = 320, 180
        fmt = q.get("fmt", "rgb565")
        is_live = q.get("live") == "1"
        if is_live and fmt != "jpeg" and getattr(bridge, "live_cam", None) is not None:
            lw = max(80, min(MAX_SNAP_W, w))
            lh = max(60, min(MAX_SNAP_H, h))
            live_frame = await bridge.live_cam.async_get_live_frame(self.hass, entity_id, lw, lh)
            if live_frame:
                return web.Response(
                    body=live_frame,
                    status=200,
                    content_type="application/octet-stream",
                    headers={"Cache-Control": "no-store"},
                )
        res = await async_get_camera_snapshot(self.hass, profile, entity_id, w, h, fmt)
        if not res:
            return web.Response(status=204)
        body, ctype = res
        return web.Response(
            body=body,
            status=200,
            content_type=ctype,
            headers={"Cache-Control": "no-store"},
        )


class AssistView(HomeAssistantView):
    """Execute a natural-language Assist request via Home Assistant Conversation."""

    url = "/api/home_control_center/assist"
    name = "api:home_control_center:assist"
    requires_auth = False

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store, read_json_body  # noqa: PLC0415

        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        _, profile = auth
        data = await read_json_body(request)
        if not data or not isinstance(data.get("text"), str):
            return json_no_store({"error": "invalid_request"}, 400)
        res = await async_run_assist(
            self.hass,
            profile,
            data["text"],
            speak=bool(data.get("speak", False)),
        )
        return json_no_store(res)
