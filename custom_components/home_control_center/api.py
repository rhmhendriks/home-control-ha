"""Token-authenticated pairing, dashboard, energy, and scoped room-action HTTP endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import json
import logging
import secrets
import time
from typing import Any

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers import area_registry, device_registry, entity_registry

from .media import (
    ALLOWED_MEDIA_ACTIONS,
    DEFAULT_PAGE_SIZE,
    RADIO_COUNTRIES,
    async_get_cover_art_rgb565,
    async_get_media_catalog,
    async_play_media,
    build_media_summary,
    lookup_cached_radio_thumb,
    register_art,
    toggle_radio_favorite,
)
from .security import Pairing, digest

_LOGGER = logging.getLogger(__name__)

MAX_ENTITIES = 64
MAX_WIDGETS = 8
MIN_ENERGY_CIRCLES = 2
MAX_ENERGY_CIRCLES = 6
MAX_ENERGY_STATS = 4
MAX_ENERGY_DEVICES = 20
MAX_ENERGY_FAVORITES = 2
MAX_SECONDARY_RINGS = 5
MAX_ENERGY_BARS = 3
ENERGY_LAYOUTS = ("hw_left", "hero_center", "hero_top", "grid_even", "auto", "single_row", "grid_2", "grid_3")
ENERGY_PERIODS = ("day", "week", "month", "year")
ALLOWED_ROTATIONS = (0, 90, 180, 270)
DEFAULT_HERO_GOAL = 5000.0
DEFAULT_SOLAR_GOAL = 3000.0
DEFAULT_IMPORT_COLOR = "#A855F7"
DEFAULT_EXPORT_COLOR = "#22C55E"
DEFAULT_SOLAR_COLOR = "#F59E0B"
RING_DEFAULT_COLORS = ("#38BDF8", "#F43F5E", "#34D399", "#F59E0B", "#FB923C")
BAR_DEFAULT_COLORS = ("#E2E8F0", "#22C55E", "#FB923C")
STAT_CACHE_TTL = 30.0
MAX_BODY_BYTES = 16384

ALLOWED_LIGHT_ACTIONS = {"toggle", "turn_on", "turn_off", "set_brightness", "set_kelvin", "set_rgb"}
ALLOWED_SWITCH_ACTIONS = {"toggle", "turn_on", "turn_off"}
ALLOWED_SCENE_ACTIONS = {"turn_on"}

COLOR_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}
DIM_MODES = {"brightness", "color_temp", "white"} | COLOR_MODES
CUMULATIVE_STATE_CLASSES = {"total_increasing", "total"}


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
        self.stat_cache: dict[tuple[Any, ...], tuple[float, dict[str, list[dict[str, Any]]]]] = {}
        self.calendar_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
        self.radio_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self.art_urls: dict[str, str] = {}
        self.art_cache: dict[str, tuple[float, bytes]] = {}
        self.last_seen: dict[str, dict[str, Any]] = {}
        self.ota_release_cache: dict[str, Any] | None = None
        self.ota_binaries: dict[str, dict[str, Any]] = {}
        self.pending_ota: dict[str, dict[str, Any]] = {}
        self.pending_screenshot: dict[str, float] = {}
        self.last_screenshot: dict[str, bytes] = {}
        self.last_screenshot_meta: dict[str, dict[str, Any]] = {}
        self.pending_logs: dict[str, float] = {}
        self.last_logs: dict[str, str] = {}
        self.last_logs_meta: dict[str, dict[str, Any]] = {}
        from .live_cam import LiveCameraHub  # noqa: PLC0415

        self.live_cam = LiveCameraHub()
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
        from .admin import AdminConfigView, AdminProfileActionView, AdminProfileView  # noqa: PLC0415
        from .features import AdminAlarmUsersView, AssistView, CamerasView, CameraSnapView, SecurityView  # noqa: PLC0415
        from .ota import AdminOtaUploadView, AdminOtaView, OtaBinaryView  # noqa: PLC0415

        for view_cls in (
            SessionView,
            ClaimView,
            DashboardView,
            RoomsListView,
            RoomDetailView,
            SecurityView,
            CamerasView,
            CameraSnapView,
            AssistView,
            MediaCatalogView,
            MediaArtView,
            ActionView,
            OtaBinaryView,
            AdminConfigView,
            AdminProfileView,
            AdminProfileActionView,
            AdminAlarmUsersView,
            AdminOtaView,
            AdminOtaUploadView,
            ScreenshotUploadView,
            AdminScreenshotView,
            AdminScreenshotRequestView,
            DeviceLogsUploadView,
            AdminDeviceLogsView,
            AdminDeviceLogsRequestView,
        ):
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
        profile_id, profile = auth
        headers = getattr(request, "headers", {}) or {}
        fw_ver = str(headers.get("X-HCC-Firmware", ""))[:24] or None
        bridge.last_seen[profile_id] = {
            "ts": time.time(),
            "fw": fw_ver,
        }
        raw_period = request.query.get("period", "day") if hasattr(request, "query") else "day"
        period = raw_period if raw_period in ENERGY_PERIODS else "day"
        payload = await async_build_dashboard(
            self.hass,
            profile,
            period=period,
            stat_cache=bridge.stat_cache,
            art_urls=bridge.art_urls,
            calendar_cache=bridge.calendar_cache,
        )

        # Evaluate optional automatic OTA (only for dual-OTA displays >= v0.2.0) and attach pending OTA directive.
        from .ota import (  # noqa: PLC0415
            async_check_github_release,
            async_fetch_release_binary,
            build_display_ota_directive,
            build_ota_available,
            is_newer_version,
            normalize_ota_settings,
            parse_semver,
            queue_ota_for_profile,
        )

        if bridge.ota_release_cache is None and hasattr(self.hass, "async_create_task"):
            self.hass.async_create_task(async_check_github_release(self.hass, bridge, force=False))

        ota_cfg = normalize_ota_settings(bridge.entry.data.get("ota"))
        if (
            ota_cfg["auto_update"]
            and fw_ver
            and parse_semver(fw_ver) >= (0, 2, 0)
            and not bridge.pending_ota.get(profile_id)
        ):
            rel = await async_check_github_release(self.hass, bridge, force=False)
            if rel.get("ok") and rel.get("has_binary") and is_newer_version(rel.get("version"), fw_ver):
                fw_meta, _ = await async_fetch_release_binary(self.hass, bridge, force_check=False)
                if fw_meta:
                    queue_ota_for_profile(bridge, profile_id, fw_meta)

        payload["ota_available"] = build_ota_available(bridge, fw_ver)
        ota_directive = build_display_ota_directive(bridge, profile_id, fw_ver)
        if ota_directive:
            payload["ota"] = ota_directive
        req_ts = bridge.pending_screenshot.get(profile_id, 0.0)
        if req_ts and (time.monotonic() - req_ts) < 30.0:
            payload["capture_screenshot"] = True
        elif req_ts:
            bridge.pending_screenshot.pop(profile_id, None)
        log_req_ts = bridge.pending_logs.get(profile_id, 0.0)
        if log_req_ts and (time.monotonic() - log_req_ts) < 30.0:
            payload["upload_logs"] = True
        elif log_req_ts:
            bridge.pending_logs.pop(profile_id, None)
        return json_no_store(payload)


class ScreenshotUploadView(BaseView):
    """Receive an on-demand JPEG screenshot from an authenticated display."""

    url = "/api/home_control_center/screenshot"
    name = "api:home_control_center:screenshot"

    async def post(self, request: web.Request) -> web.Response:
        """Store the latest JPEG frame uploaded by a display."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        profile_id, profile = auth
        raw = await request.read()
        if not raw or len(raw) > 1024 * 1024 or not raw.startswith(b"\xff\xd8"):
            return json_no_store({"error": "invalid_jpeg"}, 400)
        q = getattr(request, "query", {}) or {}
        try:
            w = max(0, min(4096, int(q.get("w", 0))))
        except ValueError:
            w = 0
        try:
            h = max(0, min(4096, int(q.get("h", 0))))
        except ValueError:
            h = 0
        page = str(q.get("page", ""))[:32]
        bridge.last_screenshot[profile_id] = bytes(raw)
        bridge.last_screenshot_meta[profile_id] = {
            "profile_id": profile_id,
            "name": profile.get("name", profile_id),
            "w": w,
            "h": h,
            "page": page,
            "size": len(raw),
            "ts": time.time(),
        }
        bridge.pending_screenshot.pop(profile_id, None)
        return json_no_store({"ok": True, "size": len(raw)})


class AdminScreenshotView(BaseView):
    """Serve the latest uploaded display screenshot or its metadata to HA admins."""

    url = "/api/home_control_center/admin/screenshot"
    name = "api:home_control_center:admin:screenshot"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        """Return JPEG bytes or ?meta=1 JSON summary for the selected profile."""
        user = request.get("hass_user") if hasattr(request, "get") else None
        if not user or not getattr(user, "is_admin", False):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_loaded"}, 503)
        q = getattr(request, "query", {}) or {}
        pid = str(q.get("profile_id", ""))
        if not pid:
            pid = next(iter(bridge.last_screenshot_meta.keys()), "") or next(iter(bridge.profiles.keys()), "")
        meta = bridge.last_screenshot_meta.get(pid)
        pending_ts = bridge.pending_screenshot.get(pid, 0.0)
        pending = bool(pending_ts and (time.monotonic() - pending_ts) < 30.0)
        if q.get("meta") == "1":
            return json_no_store({"has_image": pid in bridge.last_screenshot, "pending": pending, "meta": meta})
        data = bridge.last_screenshot.get(pid)
        if not data:
            return json_no_store({"error": "no_screenshot"}, 404)
        return web.Response(
            body=data,
            content_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )


class AdminScreenshotRequestView(BaseView):
    """Queue an on-demand screenshot capture on the next display poll."""

    url = "/api/home_control_center/admin/screenshot/request"
    name = "api:home_control_center:admin:screenshot:request"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        """Mark the display profile so it uploads a screenshot on its next poll."""
        user = request.get("hass_user") if hasattr(request, "get") else None
        if not user or not getattr(user, "is_admin", False):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_loaded"}, 503)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        pid = str((body or {}).get("profile_id", ""))
        if not pid or pid not in bridge.profiles:
            pid = next(iter(bridge.profiles.keys()), "")
        if not pid:
            return json_no_store({"error": "no_profile"}, 404)
        bridge.pending_screenshot[pid] = time.monotonic()
        return json_no_store({"ok": True, "profile_id": pid})


class DeviceLogsUploadView(BaseView):
    """Receive an on-demand diagnostic log ring buffer snapshot from an authenticated display."""

    url = "/api/home_control_center/logs"
    name = "api:home_control_center:logs"

    async def post(self, request: web.Request) -> web.Response:
        """Store the latest diagnostic log text uploaded by a display."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        profile_id, profile = auth
        raw = await request.read()
        if not raw or len(raw) > 65536:
            return json_no_store({"error": "invalid_logs"}, 400)
        text = raw.decode("utf-8", errors="replace")
        q = getattr(request, "query", {}) or {}
        headers = getattr(request, "headers", {}) or {}
        bridge.last_logs[profile_id] = text
        bridge.last_logs_meta[profile_id] = {
            "profile_id": profile_id,
            "name": profile.get("name", profile_id),
            "fw": str(headers.get("X-HCC-Firmware", ""))[:24] or None,
            "reset": str(q.get("reset", ""))[:24] or None,
            "bytes": len(raw),
            "ts": time.time(),
        }
        bridge.pending_logs.pop(profile_id, None)
        return json_no_store({"ok": True, "bytes": len(raw)})


class AdminDeviceLogsView(BaseView):
    """Serve the latest uploaded display diagnostic logs to HA admins."""

    url = "/api/home_control_center/admin/logs"
    name = "api:home_control_center:admin:logs"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        """Return JSON or ?format=text diagnostic log dump for the selected profile."""
        user = request.get("hass_user") if hasattr(request, "get") else None
        if not user or not getattr(user, "is_admin", False):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_loaded"}, 503)
        q = getattr(request, "query", {}) or {}
        pid = str(q.get("profile_id", ""))
        if not pid:
            pid = next(iter(bridge.last_logs_meta.keys()), "") or next(iter(bridge.profiles.keys()), "")
        text = bridge.last_logs.get(pid, "")
        meta = bridge.last_logs_meta.get(pid)
        pending_ts = bridge.pending_logs.get(pid, 0.0)
        pending = bool(pending_ts and (time.monotonic() - pending_ts) < 30.0)
        if q.get("format") == "text":
            return web.Response(body=text, content_type="text/plain", headers={"Cache-Control": "no-store"})
        return json_no_store({"has_logs": bool(text), "pending": pending, "meta": meta, "logs": text})


class AdminDeviceLogsRequestView(BaseView):
    """Queue an on-demand diagnostic log upload on the next display poll."""

    url = "/api/home_control_center/admin/logs/request"
    name = "api:home_control_center:admin:logs:request"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        """Mark the display profile so it uploads its log ring buffer on its next poll."""
        user = request.get("hass_user") if hasattr(request, "get") else None
        if not user or not getattr(user, "is_admin", False):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_loaded"}, 503)
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        pid = str((body or {}).get("profile_id", ""))
        if not pid or pid not in bridge.profiles:
            pid = next(iter(bridge.profiles.keys()), "")
        if not pid:
            return json_no_store({"error": "no_profile"}, 404)
        bridge.pending_logs[pid] = time.monotonic()
        return json_no_store({"ok": True, "profile_id": pid})


class RoomsListView(BaseView):
    """Return Home Assistant floors and areas with live climate and lights-on summaries."""

    url = "/api/home_control_center/rooms"
    name = "api:home_control_center:rooms"

    async def get(self, request: web.Request) -> web.Response:
        """List all HA floors and rooms for the Kamers graphical selector."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        return json_no_store(build_floors_and_rooms(self.hass))


class RoomDetailView(BaseView):
    """Return Home-style room controls (widgets, media, scenes, lights, switches, devices) for any HA Area."""

    url = "/api/home_control_center/room"
    name = "api:home_control_center:room"

    async def get(self, request: web.Request) -> web.Response:
        """Project all primary entities belonging to the requested HA Area."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        area_id = request.query.get("area", "") if hasattr(request, "query") else ""
        if not area_id or len(area_id) > 128:
            return json_no_store({"error": "invalid_area"}, 400)
        payload = build_room_detail(self.hass, area_id, art_urls=bridge.art_urls)
        if payload is None:
            return json_no_store({"error": "not_found"}, 404)
        return json_no_store(payload)


class MediaCatalogView(BaseView):
    """Return playable Radio Browser stations (by country/favorites) or Spotify playlists."""

    url = "/api/home_control_center/media/catalog"
    name = "api:home_control_center:media:catalog"

    async def get(self, request: web.Request) -> web.Response:
        """Fetch Radio Browser or Spotify items for the authenticated display."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        _, profile = auth
        source = request.query.get("source", "radio") if hasattr(request, "query") else "radio"
        if source not in ("radio", "spotify"):
            source = "radio"
        filt = request.query.get("filter", "all") if hasattr(request, "query") else "all"
        if filt not in ("all", "favorites"):
            filt = "all"
        raw_country = request.query.get("country", "NL") if hasattr(request, "query") else "NL"
        country = raw_country.upper() if raw_country and raw_country.upper() in RADIO_COUNTRIES else "NL"
        try:
            page = int(request.query.get("page", "1")) if hasattr(request, "query") else 1
        except ValueError:
            page = 1
        try:
            page_size = int(request.query.get("page_size", str(DEFAULT_PAGE_SIZE))) if hasattr(request, "query") else DEFAULT_PAGE_SIZE
        except ValueError:
            page_size = DEFAULT_PAGE_SIZE
        query = request.query.get("q", "") if hasattr(request, "query") else ""
        entities = entity_registry.async_get(self.hass)
        payload = await async_get_media_catalog(
            self.hass,
            entities,
            profile,
            source,
            filt,
            bridge.radio_cache,
            country=country,
            art_urls=bridge.art_urls,
            page=page,
            page_size=page_size,
            query=query,
        )
        return json_no_store(payload)


class MediaArtView(BaseView):
    """Serve pre-scaled 80x80 RGB565 cover art thumbnails for the display's PSRAM art cache."""

    url = "/api/home_control_center/media/art"
    name = "api:home_control_center:media:art"

    async def get(self, request: web.Request) -> web.Response:
        """Return raw 12800-byte RGB565 cover art or HTTP 204 if unavailable."""
        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        key = request.query.get("key", "") if hasattr(request, "query") else ""
        if not key or len(key) > 32 or not key.isalnum():
            return web.Response(status=204)
        rgb565 = await async_get_cover_art_rgb565(
            self.hass, key, bridge.art_urls, bridge.art_cache
        )
        if not rgb565:
            return web.Response(status=204)
        return web.Response(
            body=rgb565,
            status=200,
            content_type="application/octet-stream",
            headers={"Cache-Control": "private, max-age=600"},
        )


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
        raw_period = data.get("period", "day")
        period = raw_period if raw_period in ENERGY_PERIODS else "day"
        if not isinstance(entity_id, str) or not isinstance(action, str):
            return json_no_store({"error": "invalid_request"}, 400)

        if action == "ota_status":
            from .ota import update_ota_progress  # noqa: PLC0415

            job = update_ota_progress(bridge, profile_id, data)
            return json_no_store({"ok": True, "job": job})

        if action in ("check_ota", "start_ota"):
            from .ota import (  # noqa: PLC0415
                async_check_github_release,
                async_fetch_release_binary,
                build_display_ota_directive,
                build_ota_available,
                queue_ota_for_profile,
            )

            headers = getattr(request, "headers", {}) or {}
            fw_ver = str(headers.get("X-HCC-Firmware", ""))[:24] or None
            if action == "check_ota":
                await async_check_github_release(self.hass, bridge, force=True)
            else:
                fw_meta, err = await async_fetch_release_binary(self.hass, bridge, force_check=True)
                if err or not fw_meta:
                    return json_no_store({"error": "ota_unavailable", "message": err or "Update niet beschikbaar."}, 400)
                queue_ota_for_profile(bridge, profile_id, fw_meta)

            payload = await async_build_dashboard(
                self.hass,
                profile,
                period=period,
                stat_cache=bridge.stat_cache,
                art_urls=bridge.art_urls,
            )
            payload["ota_available"] = build_ota_available(bridge, fw_ver)
            ota_directive = build_display_ota_directive(bridge, profile_id, fw_ver)
            if ota_directive:
                payload["ota"] = ota_directive
            return json_no_store(payload)

        if action == "update_display_settings":
            updated = update_display_settings(profile, data)
            if updated is None:
                return json_no_store({"error": "invalid_request"}, 400)
            profiles = dict(bridge.profiles)
            profiles[profile_id] = updated
            bridge.save(profiles)
            payload = await async_build_dashboard(
                self.hass,
                updated,
                period=period,
                stat_cache=bridge.stat_cache,
                art_urls=bridge.art_urls,
            )
            return json_no_store(payload)

        if action == "toggle_energy_favorite":
            ha_sources = await _async_get_ha_energy_sources(self.hass)
            entities = entity_registry.async_get(self.hass)
            all_devs = _discover_all_energy_devices(
                self.hass, entities, ha_sources, list((profile.get("energy") or {}).get("devices") or [])
            )
            updated = toggle_energy_favorite(profile, entity_id, all_devs)
            if updated is None:
                return json_no_store({"error": "forbidden"}, 403)
            profiles = dict(bridge.profiles)
            profiles[profile_id] = updated
            bridge.save(profiles)
            payload = await async_build_dashboard(
                self.hass, updated, period=period, stat_cache=bridge.stat_cache
            )
            return json_no_store(payload)

        if action == "toggle_radio_favorite":
            media_id = data.get("media_id")
            if not isinstance(media_id, str) or not media_id or len(media_id) > 192:
                return json_no_store({"error": "invalid_request"}, 400)
            art_key = data.get("art") if isinstance(data.get("art"), str) else None
            art_ref = (
                bridge.art_urls.get(art_key)
                if art_key
                else lookup_cached_radio_thumb(bridge.radio_cache, media_id)
            )
            updated = toggle_radio_favorite(
                profile,
                media_id,
                data.get("name") if isinstance(data.get("name"), str) else None,
                data.get("media_type") if isinstance(data.get("media_type"), str) else None,
                art_ref=art_ref,
            )
            profiles = dict(bridge.profiles)
            profiles[profile_id] = updated
            bridge.save(profiles)
            return json_no_store({"ok": True})

        if action == "play_media":
            media_id = data.get("media_id")
            media_type = data.get("media_type") if isinstance(data.get("media_type"), str) else None
            if not isinstance(media_id, str) or not media_id or len(media_id) > 192:
                return json_no_store({"error": "invalid_request"}, 400)
            entities = entity_registry.async_get(self.hass)
            try:
                ok, err_msg = await async_play_media(self.hass, entities, entity_id, media_id, media_type)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.exception("Failed playing media %s on %s", media_id, entity_id)
                return json_no_store({"error": "service_failed", "message": str(exc)[:120]}, 502)
            if not ok:
                return json_no_store({"error": "playback_unavailable", "message": err_msg or "Kan niet afspelen"}, 400)
            payload = await async_build_dashboard(
                self.hass,
                profile,
                period=period,
                stat_cache=bridge.stat_cache,
                art_urls=bridge.art_urls,
            )
            return json_no_store(payload)

        from .features import (  # noqa: PLC0415
            ALARM_ACTIONS,
            build_security_status,
            validate_alarm_action,
            verify_and_consume_alarm_pin,
        )

        if action in ALARM_ACTIONS:
            raw_pin = str(data.get("code") or "")
            alarm_users = list(bridge.entry.data.get("alarm_users") or [])
            matched_user, updated_users, pin_err = verify_and_consume_alarm_pin(
                alarm_users, raw_pin, action
            )
            if pin_err or not matched_user:
                return json_no_store({"error": "invalid_pin", "message": pin_err or "Ongeldige pincode."}, 403)

            sec_cfg = bridge.entry.data.get("security") if isinstance(bridge.entry.data.get("security"), dict) else {}
            backend_code = sec_cfg.get("backend_code") or None
            alarm_call = validate_alarm_action(
                self.hass, profile, entity_id, action, backend_code if backend_code else None
            )
            if not alarm_call:
                return json_no_store({"error": "forbidden", "message": "Alarm niet toegestaan."}, 403)
            domain, service, service_data = alarm_call
            try:
                await self.hass.services.async_call(domain, service, service_data, blocking=True)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Failed executing %s.%s for %s", domain, service, entity_id)
                return json_no_store({"error": "service_failed", "message": "Alarm-opdracht mislukt in HA."}, 502)

            self.hass.config_entries.async_update_entry(
                bridge.entry, data={**bridge.entry.data, "alarm_users": updated_users}
            )
            resp_sec = build_security_status(self.hass, profile, user_count=len(updated_users))
            resp_sec["last_user"] = matched_user.get("name", "")
            return json_no_store(resp_sec)

        target_area = data.get("area_id") if isinstance(data.get("area_id"), str) and data.get("area_id") else None
        service_call = validate_scoped_action(
            self.hass,
            profile,
            entity_id,
            action,
            data.get("value"),
            data.get("rgb"),
            target_area=target_area,
        )
        if not service_call:
            return json_no_store({"error": "forbidden"}, 403)

        domain, service, service_data = service_call
        try:
            await self.hass.services.async_call(domain, service, service_data, blocking=True)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Failed executing %s.%s for %s", domain, service, entity_id)
            return json_no_store({"error": "service_failed"}, 502)

        if target_area:
            room_payload = build_room_detail(self.hass, target_area, art_urls=bridge.art_urls)
            if room_payload is not None:
                return json_no_store(room_payload)

        payload = await async_build_dashboard(
            self.hass, profile, period=period, stat_cache=bridge.stat_cache, art_urls=bridge.art_urls
        )
        return json_no_store(payload)


def sanitize_hex_color(value: Any, fallback: str) -> str:
    """Validate a #RRGGBB hex color string, returning uppercase fallback if invalid."""
    if isinstance(value, str):
        s = value.strip()
        if len(s) == 7 and s.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in s[1:]):
            return s.upper()
    return fallback


def default_goal_for_unit(unit: str | None) -> float:
    """Choose a sensible default gauge full-scale goal based on sensor unit."""
    u = (unit or "").strip()
    if u == "W":
        return 3000.0
    if u == "kW":
        return 5.0
    if u == "kWh":
        return 25.0
    if u == "Wh":
        return 25000.0
    if u in ("m³", "m3"):
        return 10.0
    if u in ("L", "l"):
        return 500.0
    if u in ("°C", "C"):
        return 30.0
    if u == "%":
        return 100.0
    if u in ("€", "EUR"):
        return 20.0
    return 100.0


def normalize_display_settings(raw: Any) -> dict[str, Any]:
    """Normalize display hardware settings (rotation, brightness, idle_timeout_s, timezone)."""
    from .features import ALLOWED_TIMEZONES  # noqa: PLC0415

    src = raw if isinstance(raw, dict) else {}
    rot = src.get("rotation", 0)
    try:
        rot_int = int(rot)
    except (TypeError, ValueError):
        rot_int = 0
    if rot_int not in ALLOWED_ROTATIONS:
        rot_int = 0

    try:
        bright = int(round(float(src.get("brightness", 100))))
    except (TypeError, ValueError):
        bright = 100
    bright = max(10, min(100, bright))

    try:
        timeout = int(round(float(src.get("idle_timeout_s", 60))))
    except (TypeError, ValueError):
        timeout = 60
    timeout = max(15, min(600, timeout))

    tz = str(src.get("timezone") or "Europe/Amsterdam").strip()
    if tz not in ALLOWED_TIMEZONES:
        tz = "Europe/Amsterdam"

    return {"rotation": rot_int, "brightness": bright, "idle_timeout_s": timeout, "timezone": tz}


def update_display_settings(profile: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any] | None:
    """Apply validated display setting updates sent from the display itself."""
    from .features import ALLOWED_TIMEZONES  # noqa: PLC0415

    cur = normalize_display_settings(profile.get("display"))
    changed = False
    if "rotation" in patch:
        try:
            rot = int(patch["rotation"])
        except (TypeError, ValueError):
            return None
        if rot not in ALLOWED_ROTATIONS:
            return None
        cur["rotation"] = rot
        changed = True
    if "brightness" in patch:
        try:
            bright = int(round(float(patch["brightness"])))
        except (TypeError, ValueError):
            return None
        if not (10 <= bright <= 100):
            return None
        cur["brightness"] = bright
        changed = True
    if "idle_timeout_s" in patch:
        try:
            timeout = int(round(float(patch["idle_timeout_s"])))
        except (TypeError, ValueError):
            return None
        if not (15 <= timeout <= 600):
            return None
        cur["idle_timeout_s"] = timeout
        changed = True
    if "timezone" in patch:
        tz = str(patch["timezone"] or "").strip()
        if tz not in ALLOWED_TIMEZONES:
            return None
        cur["timezone"] = tz
        changed = True
    if not changed:
        return None
    return {**profile, "display": cur}


def _to_watts(value: float | None, unit: str | None) -> tuple[float | None, str]:
    """Convert kW readings to W so power hero/solar gauges stay consistent in W."""
    if value is None:
        return None, "W"
    if (unit or "").strip() == "kW":
        return round(value * 1000.0, 1), "W"
    return round(value, 1), (unit or "W")


def _compute_progress(value: float | None, goal: float) -> int:
    """Compute integer percentage 0..100 for a ring/bar relative to its positive goal."""
    if value is None or goal <= 0.0:
        return 0
    return max(0, min(100, int(round((abs(value) / goal) * 100.0))))


def _build_ambient_energy_gauges(
    hass: Any,
    entities: Any,
    cfg: dict[str, Any],
    today_stats: dict[str, list[dict[str, Any]]],
    grid_power_id: str | None,
    solar_power_id: str | None,
    grid_w: float | None,
    solar_w: float | None,
    home_w: float | None,
    today_grid_kwh: float | None,
    today_return_kwh: float | None,
    today_gas_m3: float | None,
    today_water_m3: float | None,
    today_cost_eur: float | None,
    ha_sources: dict[str, Any] | None = None,
    today_solar_kwh: float | None = None,
    today_low_carbon_kwh: float | None = None,
    today_grid_cost_eur: float | None = None,
    today_gas_cost_eur: float | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Build HomeWizard-style hero ring, optional solar mini-ring, secondary rings (0-5), and bars (0-3)."""
    hero_cfg = cfg.get("hero") if isinstance(cfg.get("hero"), dict) else {}
    hero_eid = hero_cfg.get("entity_id") or grid_power_id
    try:
        hero_goal = float(hero_cfg.get("goal", DEFAULT_HERO_GOAL))
    except (TypeError, ValueError):
        hero_goal = DEFAULT_HERO_GOAL
    if hero_goal <= 0.0:
        hero_goal = DEFAULT_HERO_GOAL
    import_color = sanitize_hex_color(hero_cfg.get("import_color"), DEFAULT_IMPORT_COLOR)
    export_color = sanitize_hex_color(hero_cfg.get("export_color"), DEFAULT_EXPORT_COLOR)

    hero_raw: float | None = None
    hero_unit = "W"
    hero_name = "Energie"
    if hero_eid:
        st = hass.states.get(hero_eid)
        if st:
            hero_name = st.name or hero_name
            unit_raw = st.attributes.get("unit_of_measurement")
            hero_raw, hero_unit = _to_watts(_float_state(hass, hero_eid), unit_raw)
    if hero_raw is None and grid_w is not None:
        hero_raw = round(grid_w, 1)
        hero_unit = "W"
    elif hero_raw is None and home_w is not None:
        hero_raw = round(home_w, 1)
        hero_unit = "W"

    exporting = hero_raw is not None and hero_raw < 0.0
    hero_abs = abs(hero_raw) if hero_raw is not None else None
    if hero_abs is None:
        hero_state_str: str | None = None
    elif hero_unit == "W":
        hero_state_str = f"{int(round(hero_abs))}"
    else:
        hero_state_str = _format_period_value(hero_abs, hero_unit)

    hero = {
        "id": hero_eid or "energy.hero_w",
        "name": hero_name,
        "state": hero_state_str,
        "unit": hero_unit,
        "numeric": hero_raw,
        "goal": hero_goal,
        "progress": _compute_progress(hero_raw, hero_goal),
        "exporting": exporting,
        "color": export_color if exporting else import_color,
        "import_color": import_color,
        "export_color": export_color,
        "today_import_kwh": round(today_grid_kwh, 2) if today_grid_kwh is not None else None,
        "today_export_kwh": round(today_return_kwh, 2) if today_return_kwh is not None else None,
    }

    # Optional Solar mini-ring (diagonally above hero with dotted line).
    solar_cfg = cfg.get("solar") if isinstance(cfg.get("solar"), dict) else {}
    solar_eid = solar_cfg.get("entity_id") or None
    solar_enabled = bool(solar_cfg.get("enabled")) and bool(solar_eid or solar_power_id)
    if solar_enabled and not solar_eid:
        solar_eid = solar_power_id
    try:
        solar_goal = float(solar_cfg.get("goal", DEFAULT_SOLAR_GOAL))
    except (TypeError, ValueError):
        solar_goal = DEFAULT_SOLAR_GOAL
    if solar_goal <= 0.0:
        solar_goal = DEFAULT_SOLAR_GOAL
    solar_color = sanitize_hex_color(solar_cfg.get("color"), DEFAULT_SOLAR_COLOR)

    solar_val: float | None = None
    solar_name = "Zon"
    if solar_enabled and solar_eid:
        st = hass.states.get(solar_eid)
        unit_raw = st.attributes.get("unit_of_measurement") if st else "W"
        if st and getattr(st, "name", None):
            solar_name = st.name
        solar_val, _ = _to_watts(_float_state(hass, solar_eid), unit_raw)
        if solar_val is not None and solar_val < 0.0:
            solar_val = 0.0
    elif solar_enabled and solar_w is not None:
        solar_val = max(0.0, round(solar_w, 1))

    solar_ring = {
        "enabled": solar_enabled,
        "id": solar_eid or "",
        "name": solar_name,
        "state": f"{int(round(solar_val))}" if solar_val is not None else ("0" if solar_enabled else None),
        "unit": "W",
        "numeric": solar_val,
        "goal": solar_goal,
        "progress": _compute_progress(solar_val, solar_goal),
        "color": solar_color,
    }

    def _build_gauge_list(
        raw_items: list[Any],
        max_items: int,
        palette: tuple[str, ...],
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_items[:max_items]):
            if isinstance(item, str):
                eid = item
                custom_label = ""
                raw_goal = None
                raw_color = None
            elif isinstance(item, dict):
                eid = item.get("entity_id") or item.get("id") or ""
                custom_label = str(item.get("label") or "").strip()[:32]
                raw_goal = item.get("goal")
                raw_color = item.get("color")
            else:
                continue
            if not isinstance(eid, str) or not eid:
                continue
            virtual_map: dict[str, tuple[str, float | None, str, str, float]] = {
                "energy.grid_kwh": ("Stroom vandaag", today_grid_kwh, "kWh", "day", 20.0),
                "energy.return_kwh": ("Teruglevering", today_return_kwh, "kWh", "day", 20.0),
                "energy.solar_kwh": ("Zonne-energie", today_solar_kwh, "kWh", "day", 25.0),
                "energy.gas_m3": ("Gas vandaag", today_gas_m3, "m³", "day", 10.0),
                "energy.water_m3": ("Water vandaag", today_water_m3, "m³", "day", 0.5),
                "energy.low_carbon_kwh": ("Koolstofarm", today_low_carbon_kwh, "kWh", "day", 20.0),
                "energy.cost_grid_eur": ("Stroom kosten", today_grid_cost_eur, "€", "day", 15.0),
                "energy.cost_gas_eur": ("Gas kosten", today_gas_cost_eur, "€", "day", 10.0),
                "energy.cost_total_eur": ("Totale kosten", today_cost_eur, "€", "day", 20.0),
            }
            if eid in virtual_map:
                v_name, v_val, v_unit, v_scope, v_def_goal = virtual_map[eid]
                try:
                    goal = float(raw_goal) if raw_goal is not None else v_def_goal
                except (TypeError, ValueError):
                    goal = v_def_goal
                if goal <= 0.0:
                    goal = v_def_goal
                v_state = f"{v_val:.2f}" if (v_val is not None and v_unit == "€") else (_format_period_value(v_val, v_unit) if v_val is not None else None)
                out.append(
                    {
                        "id": eid,
                        "name": custom_label or v_name,
                        "state": v_state,
                        "unit": v_unit,
                        "scope": v_scope,
                        "numeric": round(v_val, 3) if v_val is not None else None,
                        "goal": goal,
                        "progress": _compute_progress(v_val, goal),
                        "color": sanitize_hex_color(raw_color, palette[idx % len(palette)]),
                    }
                )
                continue
            obj = _serialize_entity(hass, entities, eid, allow_hidden=True)
            if not obj:
                continue
            obj = _apply_cumulative_delta(obj, hass, today_stats, "day")
            unit = obj.get("unit")
            try:
                goal = float(raw_goal) if raw_goal is not None else default_goal_for_unit(unit)
            except (TypeError, ValueError):
                goal = default_goal_for_unit(unit)
            if goal <= 0.0:
                goal = default_goal_for_unit(unit)
            numeric: float | None = None
            if obj.get("state") is not None:
                try:
                    numeric = float(obj["state"])
                except (TypeError, ValueError):
                    numeric = None
            color = sanitize_hex_color(raw_color, palette[idx % len(palette)])
            out.append(
                {
                    "id": eid,
                    "name": custom_label or obj["name"],
                    "state": obj["state"],
                    "unit": unit,
                    "scope": obj.get("scope", "live"),
                    "numeric": numeric,
                    "goal": goal,
                    "progress": _compute_progress(numeric, goal),
                    "color": color,
                }
            )
        return out

    if isinstance(cfg.get("rings"), list):
        rings = _build_gauge_list(cfg["rings"], MAX_SECONDARY_RINGS, RING_DEFAULT_COLORS)
    elif cfg.get("circles"):
        # Legacy migration: expose non-hero configured circles as proportional secondary rings.
        legacy_ids = [cid for cid in cfg["circles"] if cid != hero_eid][:MAX_SECONDARY_RINGS]
        rings = _build_gauge_list(legacy_ids, MAX_SECONDARY_RINGS, RING_DEFAULT_COLORS)
    else:
        # Auto-populate up to 3 clean HomeWizard-style secondary rings from HA Energy.
        rings = []
        gas_ids = (ha_sources or {}).get("gas") or []
        water_ids = (ha_sources or {}).get("water") or []
        if today_water_m3 is not None or water_ids:
            w_val = today_water_m3
            rings.append(
                {
                    "id": water_ids[0] if water_ids else "energy.water_m3",
                    "name": "Water",
                    "state": _format_period_value(w_val, "m³") if w_val is not None else None,
                    "unit": "m³",
                    "scope": "day",
                    "numeric": w_val,
                    "goal": 0.5,
                    "progress": _compute_progress(w_val, 0.5),
                    "color": RING_DEFAULT_COLORS[0],
                }
            )
        if today_gas_m3 is not None or gas_ids:
            g_val = today_gas_m3
            rings.append(
                {
                    "id": gas_ids[0] if gas_ids else "energy.gas_m3",
                    "name": "Gas",
                    "state": _format_period_value(g_val, "m³") if g_val is not None else None,
                    "unit": "m³",
                    "scope": "day",
                    "numeric": g_val,
                    "goal": 10.0,
                    "progress": _compute_progress(g_val, 10.0),
                    "color": RING_DEFAULT_COLORS[1],
                }
            )
        if today_cost_eur is not None:
            rings.append(
                {
                    "id": "energy.cost_eur",
                    "name": "Kosten",
                    "state": f"{today_cost_eur:.2f}",
                    "unit": "€",
                    "scope": "day",
                    "numeric": today_cost_eur,
                    "goal": 20.0,
                    "progress": _compute_progress(today_cost_eur, 20.0),
                    "color": RING_DEFAULT_COLORS[2],
                }
            )

    raw_bars = cfg.get("bars") if isinstance(cfg.get("bars"), list) else []
    bars = _build_gauge_list(raw_bars, MAX_ENERGY_BARS, BAR_DEFAULT_COLORS)

    return hero, solar_ring, rings, bars


def toggle_energy_favorite(
    profile: dict[str, Any],
    entity_id: str,
    ha_devices: list[str] | None = None,
) -> dict[str, Any] | None:
    """Toggle an energy meter's favorite state (keeping at most 2 favorites) inside a profile."""
    energy = dict(profile.get("energy") or {})
    configured = list(energy.get("devices") or [])
    devices = (configured if configured else list(ha_devices or []))[:MAX_ENERGY_DEVICES]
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


def _is_cumulative_sensor(hass: Any, entity_id: str) -> bool:
    """Return True if an entity represents a cumulative counter (e.g. total_increasing)."""
    state = hass.states.get(entity_id)
    if not state:
        return False
    state_class = state.attributes.get("state_class")
    if state_class in CUMULATIVE_STATE_CLASSES:
        return True
    return False


def _format_period_value(value: float, unit: str | None) -> str:
    """Format a period delta into a compact string matching Home Assistant conventions."""
    if unit in ("m³", "m3", "€", "EUR"):
        return f"{value:.2f}"
    if abs(value) >= 100.0:
        return f"{value:.0f}"
    if abs(value) >= 10.0:
        return f"{value:.1f}"
    if abs(value) < 0.005:
        return "0"
    return f"{value:.2f}"


def _period_window(
    period: str, now_local: datetime | None = None
) -> tuple[datetime, datetime, str]:
    """Compute UTC [start, end) and recorder granularity for day/week/month/year."""
    if now_local is None:
        try:
            from homeassistant.util import dt as dt_util  # noqa: PLC0415

            now_local = dt_util.now()
        except Exception:  # noqa: BLE001
            now_local = datetime.now(timezone.utc)

    if period == "week":
        start_local = (now_local - timedelta(days=now_local.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        stat_period = "hour"
    elif period == "month":
        start_local = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        stat_period = "day"
    elif period == "year":
        start_local = now_local.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        stat_period = "day"
    else:
        start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        stat_period = "hour"

    start_utc = start_local.astimezone(timezone.utc)
    end_utc = now_local.astimezone(timezone.utc)
    return start_utc, end_utc, stat_period


def _find_fossil_sensor(hass: Any) -> str | None:
    """Auto-discover a CO2 Signal / Electricity Maps grid fossil fuel percentage sensor."""
    all_states: list[Any] = []
    if hasattr(hass.states, "async_all"):
        try:
            all_states = list(hass.states.async_all("sensor"))
        except Exception:  # noqa: BLE001
            all_states = []
    elif hasattr(hass.states, "entities"):
        all_states = list(hass.states.entities.values())

    for st in all_states:
        eid = getattr(st, "entity_id", "")
        if not eid.startswith("sensor."):
            continue
        if "fossil_fuel_percentage" in eid:
            return eid
    return None


async def _async_get_ha_energy_sources(hass: Any) -> dict[str, Any]:
    """Read native Home Assistant Energy Dashboard preferences if configured."""
    out: dict[str, Any] = {
        "grid_from": [],
        "grid_to": [],
        "grid_cost": [],
        "grid_comp": [],
        "grid_power": [],
        "solar": [],
        "solar_power": [],
        "gas": [],
        "gas_cost": [],
        "water": [],
        "water_cost": [],
        "devices": [],
        "fossil_pct": None,
    }
    try:
        from homeassistant.components.energy.data import async_get_manager  # noqa: PLC0415

        manager = await async_get_manager(hass)
        data = manager.data if manager else None
    except Exception:  # noqa: BLE001
        data = None

    if isinstance(data, dict):
        for src in data.get("energy_sources") or []:
            if not isinstance(src, dict):
                continue
            src_type = src.get("type")
            if src_type == "grid":
                # HA 2025.12+ flat grid schema
                if src.get("stat_energy_from"):
                    out["grid_from"].append(src["stat_energy_from"])
                if src.get("stat_cost"):
                    out["grid_cost"].append(src["stat_cost"])
                if src.get("stat_energy_to"):
                    out["grid_to"].append(src["stat_energy_to"])
                if src.get("stat_compensation"):
                    out["grid_comp"].append(src["stat_compensation"])
                if src.get("stat_rate"):
                    out["grid_power"].append(src["stat_rate"])
                # Legacy HA flow_from / flow_to schema
                for flow in src.get("flow_from") or []:
                    if isinstance(flow, dict):
                        if flow.get("stat_energy_from"):
                            out["grid_from"].append(flow["stat_energy_from"])
                        if flow.get("stat_cost"):
                            out["grid_cost"].append(flow["stat_cost"])
                for flow in src.get("flow_to") or []:
                    if isinstance(flow, dict):
                        if flow.get("stat_energy_to"):
                            out["grid_to"].append(flow["stat_energy_to"])
                        if flow.get("stat_compensation"):
                            out["grid_comp"].append(flow["stat_compensation"])
            elif src_type == "solar":
                if src.get("stat_energy_from"):
                    out["solar"].append(src["stat_energy_from"])
                if src.get("stat_rate"):
                    out["solar_power"].append(src["stat_rate"])
            elif src_type == "gas":
                if src.get("stat_energy_from"):
                    out["gas"].append(src["stat_energy_from"])
                if src.get("stat_cost"):
                    out["gas_cost"].append(src["stat_cost"])
            elif src_type == "water":
                if src.get("stat_energy_from"):
                    out["water"].append(src["stat_energy_from"])
                if src.get("stat_cost"):
                    out["water_cost"].append(src["stat_cost"])

        for dev in data.get("device_consumption") or []:
            if isinstance(dev, dict) and dev.get("stat_consumption"):
                out["devices"].append(dev["stat_consumption"])

    out["fossil_pct"] = _find_fossil_sensor(hass)
    return out


async def _async_query_statistics(
    hass: Any,
    stat_ids: set[str],
    start_utc: datetime,
    end_utc: datetime,
    stat_period: str,
    stat_cache: dict[tuple[Any, ...], tuple[float, dict[str, list[dict[str, Any]]]]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Query HA Recorder statistics_during_period with a short TTL cache."""
    clean_ids = {sid for sid in stat_ids if isinstance(sid, str) and sid}
    if not clean_ids:
        return {}

    now_mono = time.monotonic()
    cache_key = (tuple(sorted(clean_ids)), stat_period, int(start_utc.timestamp()))
    if stat_cache is not None and cache_key in stat_cache:
        cached_at, cached_val = stat_cache[cache_key]
        if now_mono - cached_at < STAT_CACHE_TTL:
            return cached_val

    try:
        from homeassistant.components.recorder import get_instance  # noqa: PLC0415
        from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
            statistics_during_period,
        )

        recorder = get_instance(hass)
        result: dict[str, list[dict[str, Any]]] = await recorder.async_add_executor_job(
            statistics_during_period,
            hass,
            start_utc,
            end_utc,
            clean_ids,
            stat_period,
            None,
            {"change", "mean"},
        )
        # Early in the day (00:00-01:00) hourly stats may not have compiled yet; fall back to 5minute.
        if stat_period == "hour":
            missing = {sid for sid in clean_ids if not result.get(sid)}
            if missing and (end_utc - start_utc) <= timedelta(hours=26):
                short = await recorder.async_add_executor_job(
                    statistics_during_period,
                    hass,
                    start_utc,
                    end_utc,
                    missing,
                    "5minute",
                    None,
                    {"change", "mean"},
                )
                for sid, rows in short.items():
                    if rows:
                        result[sid] = rows
    except Exception:  # noqa: BLE001
        _LOGGER.debug("Recorder statistics query unavailable", exc_info=True)
        return {}

    if stat_cache is not None:
        if len(stat_cache) >= 32:
            stat_cache.clear()
        stat_cache[cache_key] = (now_mono, result)
    return result


def _sum_change(
    stats_map: dict[str, list[dict[str, Any]]],
    stat_ids: list[str],
    allow_negative: bool = False,
) -> float | None:
    """Sum recorder 'change' rows across one or more statistic IDs."""
    total = 0.0
    found = False
    for sid in stat_ids:
        rows = stats_map.get(sid)
        if not rows:
            continue
        for row in rows:
            chg = row.get("change")
            if isinstance(chg, (int, float)):
                total += float(chg)
                found = True
    if not found:
        return None
    if not allow_negative and total < 0.0:
        total = 0.0
    return total


def _compute_low_carbon_kwh(
    hass: Any,
    stats_map: dict[str, list[dict[str, Any]]],
    grid_from_ids: list[str],
    fossil_id: str | None,
) -> float | None:
    """Compute low-carbon grid import (kWh) matching HA's Energy Dashboard weighting."""
    if not grid_from_ids or not fossil_id:
        return None

    fossil_rows = stats_map.get(fossil_id) or []
    fossil_by_start: dict[Any, float] = {}
    for row in fossil_rows:
        mean = row.get("mean")
        if isinstance(mean, (int, float)):
            fossil_by_start[row.get("start")] = float(mean)

    fallback_fossil: float | None = None
    if fossil_by_start:
        fallback_fossil = sum(fossil_by_start.values()) / len(fossil_by_start)
    else:
        fallback_fossil = _float_state(hass, fossil_id)

    if fallback_fossil is None:
        return None

    low_carbon = 0.0
    found = False
    for sid in grid_from_ids:
        for row in stats_map.get(sid) or []:
            chg = row.get("change")
            if not isinstance(chg, (int, float)):
                continue
            found = True
            if chg <= 0:
                continue
            fp = fossil_by_start.get(row.get("start"), fallback_fossil)
            low_share = max(0.0, min(1.0, 1.0 - (fp / 100.0)))
            low_carbon += float(chg) * low_share

    if not found:
        return None
    return round(low_carbon, 2)


def _serialize_entity(
    hass: Any,
    entities: Any,
    entity_id: str,
    include_media: bool = False,
    include_light: bool = False,
    allow_hidden: bool = False,
) -> dict[str, Any] | None:
    """Serialize one entity into a compact, bounded representation."""
    entry = entities.async_get(entity_id)
    if entry and (entry.disabled_by or (entry.hidden_by and not allow_hidden)):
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


def _apply_cumulative_delta(
    obj: dict[str, Any],
    hass: Any,
    stats_map: dict[str, list[dict[str, Any]]],
    scope_label: str = "day",
) -> dict[str, Any]:
    """Replace a cumulative sensor's raw lifetime total with its recorder period delta."""
    eid = obj["id"]
    if not _is_cumulative_sensor(hass, eid):
        obj["scope"] = "live"
        return obj

    obj["scope"] = scope_label
    delta = _sum_change(stats_map, [eid], allow_negative=False)
    if delta is not None:
        # Keep unavailable sensors as None when they produced 0 recorded change today.
        if obj["state"] is None and delta <= 0.0:
            return obj
        obj["state"] = _format_period_value(delta, obj.get("unit"))
    elif obj["state"] is not None:
        # Sensor is online with no recorded change rows yet in this period (e.g. 0 today).
        if stats_map:
            obj["state"] = _format_period_value(0.0, obj.get("unit"))
    return obj


def _resolve_sources(override: str | None, ha_defaults: list[str]) -> list[str]:
    """Use an explicit profile sensor override when set, else native HA Energy sources."""
    if override:
        return [override]
    return list(ha_defaults)


def _is_sub_phase_or_tariff(entity_id: str) -> bool:
    """Filter out per-phase / per-tariff / cost sub-sensors when auto-discovering primary meters."""
    low = entity_id.lower()
    noise_tokens = (
        "_fase_",
        "_phase_",
        "_l1",
        "_l2",
        "_l3",
        "_tarief_",
        "_tariff_",
        "_cost",
        "_compensation",
        "_voltage",
        "_spanning",
        "_current",
        "_stroom",
    )
    return any(tok in low for tok in noise_tokens)


def _find_device_power_sensor(
    hass: Any,
    entities: Any,
    ref_entity_ids: list[str],
) -> str | None:
    """Generically find a live power (W) sensor belonging to the same HA device as an energy source."""
    ref_devices: set[str] = set()
    for eid in ref_entity_ids:
        entry = entities.async_get(eid)
        if entry and entry.device_id:
            ref_devices.add(entry.device_id)
    if not ref_devices:
        return None

    candidates: list[tuple[int, str]] = []
    for entry in entities.entities.values():
        if entry.device_id not in ref_devices or not _is_primary_entity(entry):
            continue
        if not entry.entity_id.startswith("sensor."):
            continue
        state = hass.states.get(entry.entity_id)
        if not state:
            continue
        dc = state.attributes.get("device_class")
        unit = state.attributes.get("unit_of_measurement")
        if dc == "power" or unit in ("W", "kW"):
            penalty = 1 if _is_sub_phase_or_tariff(entry.entity_id) else 0
            candidates.append((penalty, entry.entity_id))
    candidates.sort()
    return candidates[0][1] if candidates else None


def _discover_all_energy_devices(
    hass: Any,
    entities: Any,
    ha_sources: dict[str, Any],
    configured_devices: list[str],
) -> list[str]:
    """Generically collect all primary energy/power/gas/water meters across HA devices."""
    ordered: list[str] = []
    seen: set[str] = set()
    covered_devices: set[str] = set()

    def _add(eid: str) -> None:
        if not eid or eid in seen or not eid.startswith("sensor."):
            return
        entry = entities.async_get(eid)
        if entry and (entry.disabled_by or entry.hidden_by):
            return
        seen.add(eid)
        ordered.append(eid)
        if entry and entry.device_id:
            covered_devices.add(entry.device_id)

    for eid in configured_devices:
        _add(eid)
    for eid in ha_sources.get("devices") or []:
        _add(eid)

    # Scan all primary power/energy/gas/water sensors generically across HA devices.
    per_device: dict[str, list[tuple[int, int, str]]] = {}
    standalone: list[tuple[int, int, str]] = []

    for entry in entities.entities.values():
        eid = entry.entity_id
        if eid in seen or not eid.startswith("sensor.") or not _is_primary_entity(entry):
            continue
        if _is_sub_phase_or_tariff(eid):
            continue
        state = hass.states.get(eid)
        if not state:
            continue
        dc = state.attributes.get("device_class")
        unit = state.attributes.get("unit_of_measurement")
        if dc not in ("power", "energy", "gas", "water") and unit not in ("W", "kW", "kWh", "m³", "m3"):
            continue
        # Rank live power (0) above gas/water (1) above energy kWh (2), and available above unavailable.
        avail_rank = 0 if state.state not in ("unavailable", "unknown", "") else 1
        if dc == "power" or unit in ("W", "kW"):
            kind_rank = 0
        elif dc in ("gas", "water") or unit in ("m³", "m3"):
            kind_rank = 1
        else:
            kind_rank = 2
        item = (avail_rank, kind_rank, eid)
        if entry.device_id:
            per_device.setdefault(entry.device_id, []).append(item)
        else:
            standalone.append(item)

    extra: list[tuple[int, int, str]] = []
    for dev_id, items in per_device.items():
        items.sort()
        # Pick best live power sensor (and also keep gas/water if on same smart meter device).
        picked_power = False
        picked_other = False
        for it in items:
            _, kind_rank, _ = it
            if kind_rank == 0 and not picked_power:
                extra.append(it)
                picked_power = True
            elif kind_rank == 1 and not picked_other:
                extra.append(it)
                picked_other = True
            elif not picked_power and not picked_other and dev_id not in covered_devices:
                extra.append(it)
                picked_other = True
    extra.extend(standalone)
    extra.sort(key=lambda t: (t[0], t[1], t[2]))

    for _, _, eid in extra:
        if len(ordered) >= MAX_ENERGY_DEVICES:
            break
        _add(eid)

    return ordered[:MAX_ENERGY_DEVICES]


async def _async_build_energy(
    hass: Any,
    entities: Any,
    profile: dict[str, Any],
    period: str = "day",
    stat_cache: dict[tuple[Any, ...], tuple[float, dict[str, list[dict[str, Any]]]]] | None = None,
    now_local: datetime | None = None,
) -> dict[str, Any]:
    """Build circles (today for cumulative / live for W), HA Energy distribution, and devices."""
    cfg = profile.get("energy") or {}
    layout = cfg.get("layout", "auto")
    if layout not in ENERGY_LAYOUTS:
        layout = "auto"

    ha_sources = await _async_get_ha_energy_sources(hass)

    grid_from_ids = _resolve_sources(cfg.get("grid_today"), ha_sources["grid_from"])
    grid_to_ids = _resolve_sources(cfg.get("return_today"), ha_sources["grid_to"])
    solar_ids = _resolve_sources(cfg.get("solar_today"), ha_sources["solar"])
    gas_ids = _resolve_sources(cfg.get("gas_today"), ha_sources["gas"])
    water_ids = _resolve_sources(cfg.get("water_today"), ha_sources["water"])
    fossil_id = cfg.get("fossil_pct") or ha_sources["fossil_pct"]

    if cfg.get("cost_today"):
        cost_ids = [cfg["cost_today"]]
        comp_ids: list[str] = []
    else:
        cost_ids = list(ha_sources["grid_cost"]) + list(ha_sources["gas_cost"]) + list(ha_sources["water_cost"])
        comp_ids = list(ha_sources["grid_comp"])

    circle_ids = list(cfg.get("circles") or [])[:MAX_ENERGY_CIRCLES]
    stat_ids_cfg = list(cfg.get("stats") or [])[:MAX_ENERGY_STATS]
    ring_eids = [
        (r.get("entity_id") if isinstance(r, dict) else r)
        for r in (cfg.get("rings") or [])[:MAX_SECONDARY_RINGS]
        if (isinstance(r, dict) and r.get("entity_id")) or isinstance(r, str)
    ]
    bar_eids = [
        (b.get("entity_id") if isinstance(b, dict) else b)
        for b in (cfg.get("bars") or [])[:MAX_ENERGY_BARS]
        if (isinstance(b, dict) and b.get("entity_id")) or isinstance(b, str)
    ]
    raw_devices = list(cfg.get("devices") or [])
    device_ids = _discover_all_energy_devices(hass, entities, ha_sources, raw_devices)

    today_needed = {
        eid
        for eid in (circle_ids + stat_ids_cfg + ring_eids + bar_eids)
        if isinstance(eid, str) and _is_cumulative_sensor(hass, eid)
    }
    today_needed.update(grid_from_ids + grid_to_ids + gas_ids + water_ids + cost_ids + comp_ids)
    period_needed = set(
        grid_from_ids + grid_to_ids + solar_ids + gas_ids + water_ids + cost_ids + comp_ids
    )
    if fossil_id:
        period_needed.add(fossil_id)
    for eid in device_ids:
        if _is_cumulative_sensor(hass, eid):
            period_needed.add(eid)

    if period == "day":
        start_utc, end_utc, stat_period = _period_window("day", now_local)
        combined_stats = await _async_query_statistics(
            hass, today_needed | period_needed, start_utc, end_utc, stat_period, stat_cache
        )
        today_stats = combined_stats
        period_stats = combined_stats
    else:
        day_start, day_end, day_gran = _period_window("day", now_local)
        per_start, per_end, per_gran = _period_window(period, now_local)
        today_stats = (
            await _async_query_statistics(hass, today_needed, day_start, day_end, day_gran, stat_cache)
            if today_needed
            else {}
        )
        period_stats = await _async_query_statistics(
            hass, period_needed, per_start, per_end, per_gran, stat_cache
        )

    circles = []
    for entity_id in circle_ids:
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            circles.append(_apply_cumulative_delta(obj, hass, today_stats, "day"))

    stats = []
    for entity_id in stat_ids_cfg:
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            stats.append(_apply_cumulative_delta(obj, hass, today_stats, "day"))

    raw_favs = [f for f in (cfg.get("favorites") or []) if f in device_ids][:MAX_ENERGY_FAVORITES]
    favorites = set(raw_favs if "favorites" in cfg else device_ids[:MAX_ENERGY_FAVORITES])
    devices = []
    for entity_id in device_ids:
        obj = _serialize_entity(hass, entities, entity_id)
        if obj:
            obj = _apply_cumulative_delta(obj, hass, period_stats, period)
            obj["favorite"] = entity_id in favorites
            devices.append(obj)

    grid_power_id = (
        cfg.get("grid_power")
        or (ha_sources["grid_power"][0] if ha_sources["grid_power"] else None)
        or _find_device_power_sensor(hass, entities, grid_from_ids)
    )
    solar_power_id = (
        cfg.get("solar_power")
        or (ha_sources["solar_power"][0] if ha_sources["solar_power"] else None)
        or _find_device_power_sensor(hass, entities, solar_ids)
    )

    grid_w = _float_state(hass, grid_power_id)
    solar_w = _float_state(hass, solar_power_id)
    if grid_w is not None and solar_w is not None:
        home_w: float | None = max(0.0, round(grid_w + solar_w, 1))
    elif grid_w is not None:
        home_w = max(0.0, round(grid_w, 1))
    else:
        home_w = None

    grid_kwh = _sum_change(period_stats, grid_from_ids)
    return_kwh = _sum_change(period_stats, grid_to_ids)
    solar_kwh = _sum_change(period_stats, solar_ids)
    gas_m3 = _sum_change(period_stats, gas_ids)
    water_m3 = _sum_change(period_stats, water_ids)

    # If a configured HA source exists but had 0 change during the period (e.g. solar at night), report 0.0.
    if grid_to_ids and return_kwh is None and period_stats:
        return_kwh = 0.0
    if solar_ids and solar_kwh is None and period_stats:
        solar_kwh = 0.0

    # Fall back to direct state only when recorder is unavailable (e.g. tests or non-cumulative helper).
    if grid_kwh is None and cfg.get("grid_today") and not _is_cumulative_sensor(hass, cfg["grid_today"]):
        grid_kwh = _float_state(hass, cfg["grid_today"])
    if return_kwh is None and cfg.get("return_today") and not _is_cumulative_sensor(hass, cfg["return_today"]):
        return_kwh = _float_state(hass, cfg["return_today"])
    if solar_kwh is None and cfg.get("solar_today") and not _is_cumulative_sensor(hass, cfg["solar_today"]):
        solar_kwh = _float_state(hass, cfg["solar_today"])
    if gas_m3 is None and cfg.get("gas_today") and not _is_cumulative_sensor(hass, cfg["gas_today"]):
        gas_m3 = _float_state(hass, cfg["gas_today"])
    if water_m3 is None and cfg.get("water_today") and not _is_cumulative_sensor(hass, cfg["water_today"]):
        water_m3 = _float_state(hass, cfg["water_today"])

    cost_pos = _sum_change(period_stats, cost_ids, allow_negative=True)
    comp_val = _sum_change(period_stats, comp_ids, allow_negative=True) if comp_ids else None
    if cost_pos is not None:
        cost_eur: float | None = round(cost_pos - (comp_val or 0.0), 2)
    elif cfg.get("cost_today") and not _is_cumulative_sensor(hass, cfg["cost_today"]):
        cost_eur = _float_state(hass, cfg["cost_today"])
    else:
        cost_eur = None

    solar_to_grid_kwh: float | None = None
    solar_to_home_kwh: float | None = None
    home_kwh: float | None = None
    if grid_kwh is not None or solar_kwh is not None:
        g_in = grid_kwh or 0.0
        g_out = return_kwh or 0.0
        s_tot = solar_kwh or 0.0
        s_to_grid = min(s_tot, g_out)
        s_to_home = max(0.0, s_tot - s_to_grid)
        solar_to_grid_kwh = round(s_to_grid, 2)
        solar_to_home_kwh = round(s_to_home, 2)
        home_kwh = round(max(0.0, g_in + s_to_home), 2)

    low_carbon_kwh = _compute_low_carbon_kwh(hass, period_stats, grid_from_ids, fossil_id)

    # Auto-populate HomeWizard-style circles from HA Energy when user has not selected custom circles.
    if not circles and (home_w is not None or home_kwh is not None or gas_m3 is not None):
        circles.append(
            {
                "id": grid_power_id or "energy.home_w",
                "name": "Stroomverbruik",
                "state": f"{int(round(home_w))}" if home_w is not None else None,
                "unit": "W",
                "scope": "live",
            }
        )
        if solar_w is not None:
            circles.append(
                {
                    "id": solar_power_id or "energy.solar_w",
                    "name": "Opwek",
                    "state": f"{int(round(solar_w))}",
                    "unit": "W",
                    "scope": "live",
                }
            )
        else:
            circles.append(
                {
                    "id": "energy.home_kwh",
                    "name": "Stroom vandaag",
                    "state": _format_period_value(home_kwh, "kWh") if home_kwh is not None else None,
                    "unit": "kWh",
                    "scope": "day",
                }
            )
        circles.append(
            {
                "id": gas_ids[0] if gas_ids else "energy.gas_m3",
                "name": "Gas",
                "state": _format_period_value(gas_m3, "m³") if gas_m3 is not None else None,
                "unit": "m³",
                "scope": "day",
            }
        )
        if water_m3 is not None or water_ids:
            circles.append(
                {
                    "id": water_ids[0] if water_ids else "energy.water_m3",
                    "name": "Water",
                    "state": _format_period_value(water_m3, "m³") if water_m3 is not None else None,
                    "unit": "m³",
                    "scope": "day",
                }
            )
        else:
            circles.append(
                {
                    "id": "energy.cost_eur",
                    "name": "Kosten",
                    "state": f"{cost_eur:.2f}" if cost_eur is not None else None,
                    "unit": "€",
                    "scope": "day",
                }
            )

    today_grid_kwh = _sum_change(today_stats, grid_from_ids)
    today_return_kwh = _sum_change(today_stats, grid_to_ids)
    if grid_to_ids and today_return_kwh is None and today_stats:
        today_return_kwh = 0.0
    today_solar_kwh = _sum_change(today_stats, solar_ids)
    today_gas_m3 = _sum_change(today_stats, gas_ids)
    today_water_m3 = _sum_change(today_stats, water_ids)
    today_grid_cost_raw = _sum_change(today_stats, list(ha_sources["grid_cost"]), allow_negative=True)
    today_gas_cost_raw = _sum_change(today_stats, list(ha_sources["gas_cost"]), allow_negative=True)
    today_comp_val = _sum_change(today_stats, comp_ids, allow_negative=True) if comp_ids else None

    # Optional user-configured fallback prices (€/kWh, €/m³) when HA/HomeWizard lacks live cost sensors.
    try:
        fb_grid_price = float(cfg["grid_price_eur"]) if cfg.get("grid_price_eur") not in (None, "") else None
    except (TypeError, ValueError):
        fb_grid_price = None
    try:
        fb_gas_price = float(cfg["gas_price_eur"]) if cfg.get("gas_price_eur") not in (None, "") else None
    except (TypeError, ValueError):
        fb_gas_price = None

    today_grid_cost_eur = (
        round(today_grid_cost_raw - (today_comp_val or 0.0), 2)
        if today_grid_cost_raw is not None
        else (round(today_grid_kwh * fb_grid_price, 2) if (today_grid_kwh is not None and fb_grid_price is not None and fb_grid_price > 0) else None)
    )
    today_gas_cost_eur = (
        round(today_gas_cost_raw, 2)
        if today_gas_cost_raw is not None
        else (round(today_gas_m3 * fb_gas_price, 2) if (today_gas_m3 is not None and fb_gas_price is not None and fb_gas_price > 0) else None)
    )
    today_cost_pos = _sum_change(today_stats, cost_ids, allow_negative=True)
    if today_cost_pos is not None:
        today_cost_eur: float | None = round(today_cost_pos - (today_comp_val or 0.0), 2)
    elif today_grid_cost_eur is not None or today_gas_cost_eur is not None:
        today_cost_eur = round((today_grid_cost_eur or 0.0) + (today_gas_cost_eur or 0.0), 2)
    else:
        today_cost_eur = None

    today_low_carbon_kwh = _compute_low_carbon_kwh(hass, today_stats, grid_from_ids, fossil_id)

    hero, solar_ring, rings, bars = _build_ambient_energy_gauges(
        hass,
        entities,
        cfg,
        today_stats,
        grid_power_id,
        solar_power_id,
        grid_w,
        solar_w,
        home_w,
        today_grid_kwh,
        today_return_kwh,
        today_gas_m3,
        today_water_m3,
        today_cost_eur,
        ha_sources=ha_sources,
        today_solar_kwh=today_solar_kwh,
        today_low_carbon_kwh=today_low_carbon_kwh,
        today_grid_cost_eur=today_grid_cost_eur,
        today_gas_cost_eur=today_gas_cost_eur,
    )

    flow = {
        "period": period,
        "grid_w": round(grid_w, 1) if grid_w is not None else None,
        "solar_w": round(solar_w, 1) if solar_w is not None else None,
        "home_w": home_w,
        "grid_kwh": round(grid_kwh, 2) if grid_kwh is not None else None,
        "return_kwh": round(return_kwh, 2) if return_kwh is not None else None,
        "solar_kwh": round(solar_kwh, 2) if solar_kwh is not None else None,
        "solar_to_home_kwh": solar_to_home_kwh,
        "solar_to_grid_kwh": solar_to_grid_kwh,
        "home_kwh": home_kwh,
        "low_carbon_kwh": low_carbon_kwh,
        "gas_m3": round(gas_m3, 2) if gas_m3 is not None else None,
        "water_m3": round(water_m3, 2) if water_m3 is not None else None,
        "cost_eur": cost_eur,
    }
    return {
        "layout": layout,
        "hero": hero,
        "solar_ring": solar_ring,
        "rings": rings,
        "bars": bars,
        "circles": circles,
        "stats": stats,
        "devices": devices,
        "flow": flow,
    }


def _build_energy_sync(hass: Any, entities: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Synchronous energy projection fallback without recorder statistics."""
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

    sync_devices = list(cfg.get("devices") or [])[:MAX_ENERGY_DEVICES]
    favorites = set((cfg.get("favorites") or [])[:MAX_ENERGY_FAVORITES])
    devices = []
    for entity_id in sync_devices:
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

    today_grid_kwh = _float_state(hass, cfg.get("grid_today"))
    today_return_kwh = _float_state(hass, cfg.get("return_today"))
    today_gas_m3 = _float_state(hass, cfg.get("gas_today"))
    today_water_m3 = _float_state(hass, cfg.get("water_today"))
    today_cost_eur = _float_state(hass, cfg.get("cost_today"))
    hero, solar_ring, rings, bars = _build_ambient_energy_gauges(
        hass,
        entities,
        cfg,
        {},
        cfg.get("grid_power"),
        cfg.get("solar_power"),
        grid_w,
        solar_w,
        home_w,
        today_grid_kwh,
        today_return_kwh,
        today_gas_m3,
        today_water_m3,
        today_cost_eur,
    )

    return {
        "layout": layout,
        "hero": hero,
        "solar_ring": solar_ring,
        "rings": rings,
        "bars": bars,
        "circles": circles,
        "stats": stats,
        "devices": devices,
        "flow": {
            "period": "day",
            "grid_w": round(grid_w, 1) if grid_w is not None else None,
            "solar_w": round(solar_w, 1) if solar_w is not None else None,
            "home_w": home_w,
            "grid_kwh": today_grid_kwh,
            "return_kwh": today_return_kwh,
            "solar_kwh": _float_state(hass, cfg.get("solar_today")),
            "solar_to_home_kwh": None,
            "solar_to_grid_kwh": None,
            "home_kwh": None,
            "low_carbon_kwh": None,
            "gas_m3": today_gas_m3,
            "water_m3": today_water_m3,
            "cost_eur": today_cost_eur,
        },
    }


def validate_scoped_action(
    hass: Any,
    profile: dict[str, Any],
    entity_id: str,
    action: str,
    value: Any = None,
    rgb: Any = None,
    target_area: str | None = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Verify that the entity belongs to the active area (profile or chosen room) and action is allowlisted."""
    if "." not in entity_id:
        return None
    domain = entity_id.split(".", 1)[0]
    entities = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)

    if domain == "media_player":
        if action not in ALLOWED_MEDIA_ACTIONS:
            return None
        mp_entry = entities.async_get(entity_id)
        if mp_entry and (mp_entry.disabled_by or mp_entry.hidden_by):
            return None
        if not hass.states.get(entity_id) and entity_id != profile.get("media_player"):
            return None
        service_data: dict[str, Any] = {"entity_id": entity_id}
        if action == "volume_set":
            if not isinstance(value, (int, float)) or not (0 <= value <= 100):
                return None
            service_data["volume_level"] = round(float(value) / 100.0, 2)
        elif action == "volume_mute":
            service_data["is_volume_muted"] = bool(value)
        return domain, action, service_data

    entry = entities.async_get(entity_id)
    if not entry or entry.disabled_by or entry.hidden_by:
        return None
    allowed_area = profile["area"]
    if target_area:
        areas = area_registry.async_get(hass)
        if not areas.async_get_area(target_area):
            return None
        allowed_area = target_area
    if _effective_area(entry, devices) != allowed_area:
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


def _classify_room_entity(hass: Any, entity_id: str) -> str:
    """Classify a room entity into lights, switches, scenes, energy, media_players, outlets, sensors, or devices."""
    domain = entity_id.split(".", 1)[0]
    if domain == "light":
        return "lights"
    if domain == "scene":
        return "scenes"
    if domain == "media_player":
        return "media_players"
    st = hass.states.get(entity_id)
    attrs = (st.attributes if st else {}) or {}
    dc = str(attrs.get("device_class") or "").lower()
    unit = str(attrs.get("unit_of_measurement") or "").strip()
    low = entity_id.lower()
    if domain == "switch":
        if dc == "outlet" or any(tok in low for tok in ("plug", "socket", "stopcontact", "stekker", "outlet")):
            return "outlets"
        return "switches"
    if domain == "sensor":
        if dc in ("power", "energy", "gas", "water", "voltage", "current", "monetary") or unit in (
            "W", "kW", "kWh", "Wh", "m³", "m3", "L", "l", "V", "A", "€", "EUR"
        ):
            return "energy"
        return "sensors"
    if domain == "binary_sensor":
        return "sensors"
    return "devices"


def _attach_media_art(hass: Any, entity_id: str, obj: dict[str, Any], art_urls: dict[str, str] | None) -> None:
    """Attach a cover art proxy key to a serialized media_player dict when available."""
    if art_urls is None:
        return
    st = hass.states.get(entity_id)
    pic = (st.attributes or {}).get("entity_picture") if st else None
    if isinstance(pic, str) and pic:
        art_ref = pic if pic.startswith(("http://", "https://")) else f"entity:{entity_id}"
        ak = register_art(art_urls, art_ref)
        if ak:
            obj["art"] = ak


def _project_room(
    hass: Any,
    profile: dict[str, Any],
    art_urls: dict[str, str] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Project a display profile's area entities categorized cleanly into Home groups."""
    entities = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)
    areas = area_registry.async_get(hass)
    area = areas.async_get_area(profile["area"])

    media_id = profile.get("media_player")
    media_obj = _serialize_entity(hass, entities, media_id, include_media=True) if media_id else None
    if media_obj:
        _attach_media_art(hass, media_id, media_obj, art_urls)

    result: dict[str, Any] = {
        "name": profile["name"],
        "area": area.name if area else profile["area"],
        "display": normalize_display_settings(profile.get("display")),
        "media_player": media_obj,
        "media": build_media_summary(hass, entities, profile, art_urls=art_urls),
        "widgets": [],
        "scenes": [],
        "lights": [],
        "switches": [],
        "energy_sensors": [],
        "room_media": [],
        "outlets": [],
        "sensors": [],
        "devices": [],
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
            hass,
            entities,
            entry.entity_id,
            include_media=(domain == "media_player"),
            include_light=(domain == "light"),
        )
        if obj:
            if domain == "media_player":
                _attach_media_art(hass, entry.entity_id, obj, art_urls)
            candidates.append((domain, obj))

    candidates.sort(key=lambda pair: (pair[1]["state"] is None, pair[1]["name"].lower(), pair[1]["id"]))
    for _domain, obj in candidates:
        if len(used) >= MAX_ENTITIES:
            break
        cat = _classify_room_entity(hass, obj["id"])
        if cat == "energy":
            result["energy_sensors"].append(obj)
        elif cat == "media_players":
            result["room_media"].append(obj)
        elif cat == "outlets":
            result["outlets"].append(obj)
        elif cat == "sensors":
            result["sensors"].append(obj)
        else:
            result[cat].append(obj)
        used.add(obj["id"])

    return entities, result


async def async_build_dashboard(
    hass: Any,
    profile: dict[str, Any],
    period: str = "day",
    stat_cache: dict[tuple[Any, ...], tuple[float, dict[str, list[dict[str, Any]]]]] | None = None,
    now_local: datetime | None = None,
    art_urls: dict[str, str] | None = None,
    calendar_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Project room entities plus HA Recorder-backed energy, ambient clock/weather/agenda, security, and assist."""
    from .features import (  # noqa: PLC0415
        async_build_ambient_context,
        build_assist_config,
        build_security_status,
    )

    entities, result = _project_room(hass, profile, art_urls=art_urls)
    result["energy"] = await _async_build_energy(
        hass,
        entities,
        profile,
        period=period if period in ENERGY_PERIODS else "day",
        stat_cache=stat_cache,
        now_local=now_local,
    )
    result["ambient"] = await async_build_ambient_context(
        hass, profile, calendar_cache=calendar_cache, now_local=now_local
    )
    sec = build_security_status(hass, profile)
    result["security"] = {"panel": sec["panel"], "open_count": sec["open_count"]}
    result["assist"] = build_assist_config(hass, profile)
    return result


def _iter_areas(areas_reg: Any) -> list[Any]:
    """Return all registered Home Assistant areas across HA versions and test stubs."""
    if hasattr(areas_reg, "async_list_areas"):
        return list(areas_reg.async_list_areas())
    raw = getattr(areas_reg, "areas", None)
    if isinstance(raw, dict):
        return list(raw.values())
    return list(getattr(areas_reg, "entities", {}).values())


def _iter_floors(hass: Any) -> list[Any]:
    """Return all registered Home Assistant floors if floor_registry is available."""
    try:
        from homeassistant.helpers import floor_registry  # noqa: PLC0415

        reg = floor_registry.async_get(hass)
        if hasattr(reg, "async_list_floors"):
            return list(reg.async_list_floors())
        raw = getattr(reg, "floors", None)
        if isinstance(raw, dict):
            return list(raw.values())
        return list(getattr(reg, "entities", {}).values())
    except Exception:  # noqa: BLE001
        return []


def build_floors_and_rooms(hass: Any) -> dict[str, Any]:
    """Build a floor-first list of all HA Areas with live temperature, humidity, and lights-on counts."""
    areas_reg = area_registry.async_get(hass)
    devices = device_registry.async_get(hass)
    entities = entity_registry.async_get(hass)

    all_areas = _iter_areas(areas_reg)
    all_floors = _iter_floors(hass)

    # Pre-scan primary entities per area once in O(N) for instant response.
    area_stats: dict[str, dict[str, Any]] = {}
    for a in all_areas:
        area_stats[a.id] = {
            "lights_on": 0,
            "lights_total": 0,
            "temp": None,
            "humidity": None,
            "entities": 0,
        }

    for entry in entities.entities.values():
        if not _is_primary_entity(entry):
            continue
        aid = _effective_area(entry, devices)
        if not aid or aid not in area_stats:
            continue
        st = hass.states.get(entry.entity_id)
        bucket = area_stats[aid]
        bucket["entities"] += 1
        domain = entry.entity_id.split(".", 1)[0]
        if domain == "light":
            bucket["lights_total"] += 1
            if st and st.state == "on":
                bucket["lights_on"] += 1
        elif domain == "sensor" and st and st.state not in ("unavailable", "unknown", ""):
            dc = (st.attributes or {}).get("device_class")
            unit = (st.attributes or {}).get("unit_of_measurement")
            if bucket["temp"] is None and (dc == "temperature" or unit in ("°C", "°F")):
                bucket["temp"] = f"{st.state} {unit or '°C'}"
            elif bucket["humidity"] is None and (dc == "humidity"):
                bucket["humidity"] = f"{st.state} {unit or '%'}"

    floors_by_id: dict[str, dict[str, Any]] = {}
    for fl in all_floors:
        fid = getattr(fl, "floor_id", None) or getattr(fl, "id", None)
        if not fid:
            continue
        lvl = getattr(fl, "level", None)
        floors_by_id[fid] = {
            "id": fid,
            "name": getattr(fl, "name", fid),
            "level": int(lvl) if isinstance(lvl, (int, float)) else 0,
            "has_level": isinstance(lvl, (int, float)),
            "lights_on": 0,
            "rooms": [],
        }

    unassigned_rooms: list[dict[str, Any]] = []
    for a in sorted(all_areas, key=lambda item: item.name.lower()):
        st = area_stats[a.id]
        room_obj = {
            "id": a.id,
            "name": a.name,
            "lights_on": st["lights_on"],
            "lights_total": st["lights_total"],
            "temp": st["temp"],
            "humidity": st["humidity"],
            "entities": st["entities"],
        }
        fid = getattr(a, "floor_id", None)
        if fid and fid in floors_by_id:
            floors_by_id[fid]["rooms"].append(room_obj)
            floors_by_id[fid]["lights_on"] += st["lights_on"]
        else:
            unassigned_rooms.append(room_obj)

    ordered_floors = [f for f in floors_by_id.values() if f["rooms"]]
    ordered_floors.sort(
        key=lambda f: (not f["has_level"], f["level"] < 0, f["level"], f["name"].lower())
    )
    if unassigned_rooms:
        ordered_floors.append(
            {
                "id": "__other__",
                "name": "Overig" if ordered_floors else "Alle ruimtes",
                "level": -1,
                "has_level": False,
                "lights_on": sum(r["lights_on"] for r in unassigned_rooms),
                "rooms": unassigned_rooms,
            }
        )

    out_floors = [
        {
            "id": f["id"],
            "name": f["name"],
            "level": f["level"],
            "lights_on": f["lights_on"],
            "rooms": f["rooms"][:12],
        }
        for f in ordered_floors[:8]
    ]
    return {"floors": out_floors}


def build_room_detail(
    hass: Any,
    area_id: str,
    art_urls: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    """Project a single HA Area with the exact same layout as Home (widgets, media, scenes, lights, switches, devices)."""
    areas = area_registry.async_get(hass)
    area = areas.async_get_area(area_id)
    if not area:
        return None
    entities = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)

    result: dict[str, Any] = {
        "area_id": area_id,
        "area": area.name,
        "media_player": None,
        "widgets": [],
        "scenes": [],
        "lights": [],
        "switches": [],
        "energy_sensors": [],
        "room_media": [],
        "outlets": [],
        "sensors": [],
        "devices": [],
    }
    used: set[str] = set()
    candidates: list[tuple[str, dict[str, Any]]] = []
    temp_widget: dict[str, Any] | None = None
    hum_widget: dict[str, Any] | None = None
    first_mp: dict[str, Any] | None = None

    for entry in entities.entities.values():
        if not _is_primary_entity(entry):
            continue
        if _effective_area(entry, devices) != area_id:
            continue
        domain = entry.entity_id.split(".", 1)[0]
        if domain == "media_player" and first_mp is None:
            mp_obj = _serialize_entity(hass, entities, entry.entity_id, include_media=True)
            if mp_obj:
                _attach_media_art(hass, entry.entity_id, mp_obj, art_urls)
                first_mp = mp_obj
                used.add(entry.entity_id)
                continue
        if domain == "sensor":
            st = hass.states.get(entry.entity_id)
            dc = (st.attributes or {}).get("device_class") if st else None
            if dc == "temperature" and temp_widget is None:
                obj = _serialize_entity(hass, entities, entry.entity_id)
                if obj and obj["state"] is not None:
                    temp_widget = obj
                    used.add(entry.entity_id)
                    continue
            if dc == "humidity" and hum_widget is None:
                obj = _serialize_entity(hass, entities, entry.entity_id)
                if obj and obj["state"] is not None:
                    hum_widget = obj
                    used.add(entry.entity_id)
                    continue
        obj = _serialize_entity(
            hass,
            entities,
            entry.entity_id,
            include_media=(domain == "media_player"),
            include_light=(domain == "light"),
        )
        if obj:
            if domain == "media_player":
                _attach_media_art(hass, entry.entity_id, obj, art_urls)
            candidates.append((domain, obj))

    if first_mp:
        result["media_player"] = first_mp
    if temp_widget:
        result["widgets"].append(temp_widget)
    if hum_widget:
        result["widgets"].append(hum_widget)

    candidates.sort(key=lambda pair: (pair[1]["state"] is None, pair[1]["name"].lower(), pair[1]["id"]))
    for _domain, obj in candidates:
        if len(used) >= 48:
            break
        if obj["id"] in used:
            continue
        cat = _classify_room_entity(hass, obj["id"])
        if cat == "energy":
            result["energy_sensors"].append(obj)
        elif cat == "media_players":
            result["room_media"].append(obj)
        elif cat == "outlets":
            result["outlets"].append(obj)
        elif cat == "sensors":
            result["sensors"].append(obj)
        else:
            result[cat].append(obj)
        used.add(obj["id"])

    return result


def build_dashboard(hass: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Synchronous dashboard projection helper (without recorder statistics)."""
    from .features import (  # noqa: PLC0415
        build_assist_config,
        build_security_status,
        build_weather_summary,
        format_dutch_clock,
    )

    entities, result = _project_room(hass, profile)
    result["energy"] = _build_energy_sync(hass, entities, profile)
    clk = format_dutch_clock()
    result["ambient"] = {
        "time": clk["time"],
        "date": clk["date"],
        "weather": build_weather_summary(hass, profile),
        "agenda": [],
    }
    sec = build_security_status(hass, profile)
    result["security"] = {"panel": sec["panel"], "open_count": sec["open_count"]}
    result["assist"] = build_assist_config(hass, profile)
    return result
