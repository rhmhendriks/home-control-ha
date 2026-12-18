"""Bundled Home Assistant feature endpoints: Ambient (Time/Weather/Calendar), Security, Cameras, and Assist."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import logging
import time
from typing import Any

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers import entity_registry

_LOGGER = logging.getLogger(__name__)

CALENDAR_CACHE_TTL = 60.0
MAX_CAMERAS = 8
MAX_CALENDARS = 8
MAX_QUICK_PROMPTS = 6
MAX_SNAP_W = 640
MAX_SNAP_H = 400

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


def _local_now() -> datetime:
    """Return Home Assistant's configured local datetime, falling back to UTC."""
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


def format_dutch_clock(now: datetime | None = None) -> dict[str, str]:
    """Format local time (HH:MM) and Dutch date string for the Ambient header."""
    dt = now or _local_now()
    return {
        "time": f"{dt.hour:02d}:{dt.minute:02d}",
        "date": f"{DUTCH_WEEKDAYS[dt.weekday()]} {dt.day} {DUTCH_MONTHS[dt.month]}",
    }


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

    now = now_local or _local_now()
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
                    # Drop timed events that already started more than 30 min ago unless ongoing.
                    if not is_all_day and ev_dt < now - timedelta(minutes=30):
                        end_dt, _ = _parse_event_dt(ev.get("end"), now.tzinfo)
                        if not end_dt or end_dt <= now:
                            continue
                    # Keep only today's all-day events (avoid tomorrow's all-day leaking early).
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
    """Assemble local clock/date, weather, and upcoming agenda for the Ambient screen."""
    clock = format_dutch_clock(now_local)
    weather = build_weather_summary(hass, profile)
    agenda = await async_build_agenda(hass, profile, calendar_cache=calendar_cache, now_local=now_local)
    return {
        "time": clock["time"],
        "date": clock["date"],
        "weather": weather,
        "agenda": agenda,
    }


def _resolve_alarm_entity(hass: Any, profile: dict[str, Any]) -> Any | None:
    """Resolve configured or first enabled alarm_control_panel.* entity."""
    sec_cfg = profile.get("security") if isinstance(profile.get("security"), dict) else {}
    eid = sec_cfg.get("alarm_entity") or None
    st = hass.states.get(eid) if eid else None
    if st is None:
        panels = _all_domain_states(hass, "alarm_control_panel")
        st = panels[0] if panels else None
    return st


def build_security_status(hass: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Build alarm_control_panel status, supported arm modes, and active door/window/motion sensors."""
    st = _resolve_alarm_entity(hass, profile)
    panel_obj: dict[str, Any] | None = None
    if st is not None:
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
        code_fmt = attrs.get("code_format")
        panel_obj = {
            "id": st.entity_id,
            "name": getattr(st, "name", None) or st.entity_id,
            "state": None if st.state in ("unavailable", "unknown", "") else st.state,
            "code_format": str(code_fmt) if code_fmt else None,
            "code_arm_required": bool(attrs.get("code_arm_required", False)),
            "modes": modes,
        }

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
    # Sort open/triggered sensors first, keep bounded to 16.
    sensors.sort(key=lambda item: (not item["open"], item["name"].lower()))
    return {
        "panel": panel_obj,
        "sensors": sensors[:16],
        "open_count": sum(1 for s in sensors if s["open"]),
    }


def validate_alarm_action(
    hass: Any,
    profile: dict[str, Any],
    entity_id: str,
    action: str,
    code: Any = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Validate an allowlisted alarm_control_panel action with optional PIN code."""
    if action not in ALARM_ACTIONS:
        return None
    st = _resolve_alarm_entity(hass, profile)
    if st is None or st.entity_id != entity_id:
        return None
    service_data: dict[str, Any] = {"entity_id": entity_id}
    if isinstance(code, str) and code.strip():
        clean_code = code.strip()
        if len(clean_code) > 32:
            return None
        service_data["code"] = clean_code
    return "alarm_control_panel", action, service_data


def build_cameras_list(hass: Any, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Return configured or auto-discovered camera.* entities for the Camera's page."""
    cfg_cams = [c for c in (profile.get("cameras") or []) if isinstance(c, str) and c.startswith("camera.")][:MAX_CAMERAS]
    out: list[dict[str, Any]] = []
    if cfg_cams:
        for cid in cfg_cams:
            st = hass.states.get(cid)
            if not st:
                continue
            out.append(
                {
                    "id": cid,
                    "name": getattr(st, "name", None) or cid,
                    "state": None if st.state in ("unavailable", "unknown", "") else st.state,
                }
            )
    else:
        for st in _all_domain_states(hass, "camera")[:MAX_CAMERAS]:
            out.append(
                {
                    "id": st.entity_id,
                    "name": getattr(st, "name", None) or st.entity_id,
                    "state": None if st.state in ("unavailable", "unknown", "") else st.state,
                }
            )
    return out


def _convert_camera_image(raw_bytes: bytes, width: int, height: int, fmt: str) -> tuple[bytes, str] | None:
    """Resize a camera snapshot to fit width x height and encode as RGB565 or JPEG."""
    try:
        from PIL import Image  # noqa: PLC0415

        img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        # Center-crop to target aspect ratio so camera tiles stay crisp without stretching.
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
        _LOGGER.debug("Camera snapshot conversion failed", exc_info=True)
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
    allowed_ids = {c["id"] for c in build_cameras_list(hass, profile)}
    if entity_id not in allowed_ids:
        return None
    w = max(80, min(MAX_SNAP_W, width))
    h = max(60, min(MAX_SNAP_H, height))
    out_fmt = "jpeg" if fmt == "jpeg" else "rgb565"

    try:
        from homeassistant.components.camera import async_get_image  # noqa: PLC0415

        image = await async_get_image(hass, entity_id, timeout=6)
        raw = image.content if image else b""
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Failed fetching snapshot from %s", entity_id, exc_info=True)
        return None
    if not raw:
        return None
    return await hass.async_add_executor_job(_convert_camera_image, raw, w, h, out_fmt)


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
    """Return alarm control panel status, supported arm modes, and open security sensors."""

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
        return json_no_store(build_security_status(self.hass, profile))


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
