"""GitHub Releases OTA firmware checker, SHA-256 verifier, and local LAN proxy for Home Control Center."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Any

import aiohttp
from aiohttp import web
from homeassistant.components.http import HomeAssistantView

_LOGGER = logging.getLogger(__name__)

DEFAULT_OTA_REPO = "rhmhendriks/home-control"
MAX_FIRMWARE_BYTES = 4 * 1024 * 1024  # 4 MiB (matches dual-OTA ota_0/ota_1 slot size)
ESP_IMAGE_MAGIC = 0xE9
RELEASE_CACHE_TTL = 600.0  # 10 minutes
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def parse_semver(version: str | None) -> tuple[int, int, int]:
    """Parse 'v0.2.0' / '0.2.0-dirty' into a comparable (major, minor, patch) tuple."""
    if not version:
        return (0, 0, 0)
    clean = str(version).strip().lstrip("vV").split("-", 1)[0]
    parts = clean.split(".")
    nums: list[int] = []
    for p in parts[:3]:
        try:
            nums.append(int(p))
        except ValueError:
            nums.append(0)
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def is_newer_version(candidate: str | None, current_ver: str | None) -> bool:
    """Return True if candidate semver is strictly newer than current_ver."""
    if not candidate:
        return False
    cand = parse_semver(candidate)
    if cand == (0, 0, 0):
        return False
    if not current_ver:
        return True
    return cand > parse_semver(current_ver)


def normalize_ota_settings(raw: Any) -> dict[str, Any]:
    """Sanitize OTA configuration stored in the config entry."""
    src = raw if isinstance(raw, dict) else {}
    repo = str(src.get("repo") or DEFAULT_OTA_REPO).strip()
    if not REPO_RE.match(repo):
        repo = DEFAULT_OTA_REPO
    return {
        "repo": repo,
        "auto_update": bool(src.get("auto_update", False)),
    }


def extract_sha256_text(text: str) -> str | None:
    """Extract a 64-char hex SHA-256 digest from standard sha256sum output or bare hex."""
    for token in (text or "").strip().split():
        if SHA256_RE.match(token):
            return token.lower()
    return None


def validate_esp_firmware(blob: bytes, expected_sha256: str | None = None) -> tuple[str | None, str | None]:
    """Verify size bounds, ESP32 image magic byte (0xE9), and optional SHA-256 digest."""
    if not blob or len(blob) < 65536:
        return None, "Firmware-bestand is te klein of leeg."
    if len(blob) > MAX_FIRMWARE_BYTES:
        return None, "Firmware-bestand is groter dan het 4 MB OTA-slot."
    if blob[0] != ESP_IMAGE_MAGIC:
        return None, "Ongeldig ESP32 firmware-bestand (magic byte 0xE9 ontbreekt)."
    computed = hashlib.sha256(blob).hexdigest().lower()
    if expected_sha256 and computed != expected_sha256.lower():
        return None, f"SHA-256 controle mislukt (verwacht {expected_sha256[:12]}…, kreeg {computed[:12]}…)."
    return computed, None


def _http_session(hass: Any) -> aiohttp.ClientSession | None:
    """Return Home Assistant's managed aiohttp client session when available."""
    try:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession  # noqa: PLC0415

        return async_get_clientsession(hass)
    except Exception:  # noqa: BLE001
        return None


async def async_check_github_release(
    hass: Any,
    bridge: Any,
    force: bool = False,
) -> dict[str, Any]:
    """Query GitHub Releases API for the latest firmware release and its home_control.bin asset."""
    ota_cfg = normalize_ota_settings(bridge.entry.data.get("ota"))
    repo = ota_cfg["repo"]
    now = time.monotonic()
    cached = bridge.ota_release_cache
    if not force and cached and cached.get("repo") == repo and (now - cached.get("fetched_mono", 0.0)) < RELEASE_CACHE_TTL:
        return cached

    session = _http_session(hass)
    if session is None:
        return {
            "repo": repo,
            "ok": False,
            "error": "HTTP-client niet beschikbaar.",
            "fetched_mono": now,
        }

    url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "HomeControlCenter-HA/0.2.0",
    }
    try:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=12)) as resp:
            if resp.status == 404:
                info = {
                    "repo": repo,
                    "ok": False,
                    "error": f"Geen publieke releases gevonden op {repo}.",
                    "fetched_mono": now,
                }
                bridge.ota_release_cache = info
                return info
            if resp.status != 200:
                info = {
                    "repo": repo,
                    "ok": False,
                    "error": f"GitHub API gaf HTTP {resp.status}.",
                    "fetched_mono": now,
                }
                bridge.ota_release_cache = info
                return info
            data = await resp.json()
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("GitHub release check failed for %s: %s", repo, exc)
        return {
            "repo": repo,
            "ok": False,
            "error": f"Kan GitHub niet bereiken ({type(exc).__name__}).",
            "fetched_mono": now,
        }

    bin_asset = None
    sha_asset = None
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        aname = str(asset.get("name") or "")
        if aname == "home_control.bin" or (aname.endswith(".bin") and not bin_asset):
            bin_asset = asset
        elif aname in ("home_control.bin.sha256", "SHA256SUMS", "sha256.txt") or aname.endswith(".sha256"):
            sha_asset = asset

    expected_sha = None
    if sha_asset and sha_asset.get("browser_download_url"):
        try:
            async with session.get(
                sha_asset["browser_download_url"],
                headers={"User-Agent": "HomeControlCenter-HA/0.2.0"},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as sresp:
                if sresp.status == 200:
                    expected_sha = extract_sha256_text(await sresp.text())
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Optional SHA-256 asset fetch failed", exc_info=True)

    info = {
        "repo": repo,
        "ok": True,
        "version": str(data.get("tag_name") or "").strip(),
        "title": str(data.get("name") or data.get("tag_name") or "").strip(),
        "notes": str(data.get("body") or "")[:1500],
        "html_url": str(data.get("html_url") or ""),
        "published_at": str(data.get("published_at") or ""),
        "has_binary": bool(bin_asset and bin_asset.get("browser_download_url")),
        "bin_url": str(bin_asset.get("browser_download_url") or "") if bin_asset else "",
        "bin_size": int(bin_asset.get("size") or 0) if bin_asset else 0,
        "sha256": expected_sha,
        "fetched_mono": now,
        "fetched_at": int(time.time()),
    }
    bridge.ota_release_cache = info
    return info


async def async_fetch_release_binary(
    hass: Any,
    bridge: Any,
    force_check: bool = False,
) -> tuple[dict[str, Any] | None, str | None]:
    """Download and SHA-256 verify the latest home_control.bin from GitHub into bridge.ota_binaries."""
    rel = await async_check_github_release(hass, bridge, force=force_check)
    if not rel.get("ok"):
        return None, rel.get("error") or "Release ophalen mislukt."
    if not rel.get("has_binary") or not rel.get("bin_url"):
        return None, f"Release {rel.get('version')} bevat geen home_control.bin bestand."

    version = rel["version"]
    expected_sha = rel.get("sha256")
    # Reuse already verified binary in memory if same version & sha.
    for cached_sha, entry in bridge.ota_binaries.items():
        if entry.get("version") == version and (not expected_sha or cached_sha == expected_sha):
            return entry, None

    session = _http_session(hass)
    if session is None:
        return None, "HTTP-client niet beschikbaar."

    try:
        async with session.get(
            rel["bin_url"],
            headers={"User-Agent": "HomeControlCenter-HA/0.2.0"},
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            if resp.status != 200:
                return None, f"Downloaden van home_control.bin mislukt (HTTP {resp.status})."
            raw = bytearray()
            async for chunk in resp.content.iter_chunked(32768):
                raw.extend(chunk)
                if len(raw) > MAX_FIRMWARE_BYTES:
                    return None, "Firmware-bestand overschrijdt de limiet van 4 MB."
            blob = bytes(raw)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("Firmware download failed: %s", exc)
        return None, f"Download mislukt ({type(exc).__name__})."

    computed_sha, err = validate_esp_firmware(blob, expected_sha256=expected_sha)
    if err or not computed_sha:
        return None, err or "Firmware-verificatie mislukt."

    # Keep at most 2 cached binaries (~4 MiB RAM max) to keep HA lightweight.
    if len(bridge.ota_binaries) >= 2:
        bridge.ota_binaries.clear()
    meta = {
        "version": version,
        "sha256": computed_sha,
        "size": len(blob),
        "blob": blob,
        "source": "github",
    }
    bridge.ota_binaries[computed_sha] = meta
    _LOGGER.info("Verified OTA firmware %s (%d bytes, sha256=%s)", version, len(blob), computed_sha[:12])
    return meta, None


def queue_ota_for_profile(bridge: Any, profile_id: str, fw_meta: dict[str, Any]) -> dict[str, Any]:
    """Mark a display profile as pending OTA update to fw_meta."""
    job = {
        "version": fw_meta["version"],
        "sha256": fw_meta["sha256"],
        "size": fw_meta["size"],
        "status": "queued",
        "progress": 0,
        "message": f"Update {fw_meta['version']} staat klaar — scherm haalt dit binnen 5s op.",
        "updated_at": int(time.time()),
    }
    bridge.pending_ota[profile_id] = job
    return job


def update_ota_progress(bridge: Any, profile_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Record live OTA status/progress reported by the ESP32-P4 display."""
    status = str(data.get("status") or "").strip()
    if status not in ("downloading", "verifying", "rebooting", "done", "failed"):
        status = "downloading"
    try:
        progress = max(0, min(100, int(data.get("progress", 0))))
    except (TypeError, ValueError):
        progress = 0
    msg = str(data.get("message") or "")[:140]
    cur = dict(bridge.pending_ota.get(profile_id) or {})
    cur["status"] = status
    cur["progress"] = progress
    if msg:
        cur["message"] = msg
    cur["updated_at"] = int(time.time())
    if status == "failed":
        # Prevent infinite retry loop of a failed version.
        cur["failed_version"] = cur.get("version")
    bridge.pending_ota[profile_id] = cur
    return cur


def build_ota_available(bridge: Any, current_fw: str | None) -> dict[str, Any]:
    """Summarize cached GitHub Release availability for display on the panel's Meer page."""
    rel = bridge.ota_release_cache
    if not rel or not rel.get("ok") or not rel.get("version"):
        return {"latest": None, "has_update": False}
    latest = str(rel["version"])
    has_update = bool(rel.get("has_binary") and is_newer_version(latest, current_fw))
    return {"latest": latest, "has_update": has_update}


def build_display_ota_directive(bridge: Any, profile_id: str, current_fw: str | None) -> dict[str, Any] | None:
    """Return an OTA directive for the dashboard JSON if an update should start on this display."""
    job = bridge.pending_ota.get(profile_id)
    if not job:
        return None
    target_ver = job.get("version")
    sha = job.get("sha256")
    if not target_ver or not sha:
        return None

    # Auto-complete once the display boots with the target version!
    if current_fw and parse_semver(current_fw) == parse_semver(target_ver) and parse_semver(target_ver) != (0, 0, 0):
        job["status"] = "done"
        job["progress"] = 100
        job["message"] = f"Bijgewerkt naar {target_ver}."
        job["updated_at"] = int(time.time())
        return None

    if job.get("status") in ("done", "failed"):
        return None
    if sha not in bridge.ota_binaries:
        return None

    return {
        "version": target_ver,
        "sha256": sha,
        "size": int(job.get("size") or 0),
        "url": f"/api/home_control_center/ota/firmware.bin?sha={sha}",
    }


def _is_admin(request: web.Request) -> bool:
    user = request.get("hass_user") if hasattr(request, "get") else None
    return bool(user and getattr(user, "is_admin", False))


class OtaBinaryView(HomeAssistantView):
    """Stream the SHA-256 verified ESP32-P4 firmware binary over LAN to an authenticated display."""

    url = "/api/home_control_center/ota/firmware.bin"
    name = "api:home_control_center:ota:binary"
    requires_auth = False

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        bridge = current(self.hass)
        auth = bridge.authenticate(request) if bridge else None
        if not auth:
            return json_no_store({"error": "unauthorized"}, 401)
        sha = request.query.get("sha", "") if hasattr(request, "query") else ""
        if not SHA256_RE.match(sha):
            return json_no_store({"error": "invalid_sha"}, 400)
        entry = bridge.ota_binaries.get(sha.lower())
        if not entry or not entry.get("blob"):
            return json_no_store({"error": "not_found"}, 404)
        blob: bytes = entry["blob"]
        return web.Response(
            body=blob,
            status=200,
            content_type="application/octet-stream",
            headers={
                "Cache-Control": "no-store",
                "X-HCC-SHA256": sha.lower(),
                "X-HCC-Version": str(entry.get("version") or ""),
            },
        )


class AdminOtaView(HomeAssistantView):
    """Admin endpoints to check GitHub Releases, save OTA settings, and trigger OTA updates."""

    url = "/api/home_control_center/admin/ota"
    name = "api:home_control_center:admin:ota"
    requires_auth = True

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def get(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        if not _is_admin(request):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        force = (request.query.get("force") == "1") if hasattr(request, "query") else False
        rel = await async_check_github_release(self.hass, bridge, force=force)
        ota_cfg = normalize_ota_settings(bridge.entry.data.get("ota"))
        return json_no_store(
            {
                "settings": ota_cfg,
                "release": rel,
                "jobs": {
                    pid: {
                        "version": j.get("version"),
                        "status": j.get("status"),
                        "progress": j.get("progress", 0),
                        "message": j.get("message", ""),
                    }
                    for pid, j in bridge.pending_ota.items()
                },
            }
        )

    async def post(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store, read_json_body  # noqa: PLC0415

        if not _is_admin(request):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)
        data = await read_json_body(request)
        if not data:
            return json_no_store({"error": "invalid_request"}, 400)

        action = data.get("action")
        if action == "save_settings":
            new_cfg = normalize_ota_settings(data)
            self.hass.config_entries.async_update_entry(
                bridge.entry, data={**bridge.entry.data, "ota": new_cfg}
            )
            bridge.ota_release_cache = None
            rel = await async_check_github_release(self.hass, bridge, force=True)
            return json_no_store({"ok": True, "settings": new_cfg, "release": rel})

        if action in ("trigger", "trigger_all"):
            fw_meta, err = await async_fetch_release_binary(self.hass, bridge, force_check=True)
            if err or not fw_meta:
                return json_no_store({"error": "ota_unavailable", "message": err or "Firmware niet beschikbaar."}, 400)
            targets: list[str] = []
            if action == "trigger_all":
                targets = [pid for pid, prof in bridge.profiles.items() if prof.get("token_hash")]
            else:
                pid = data.get("profile_id")
                if not isinstance(pid, str) or pid not in bridge.profiles:
                    return json_no_store({"error": "not_found"}, 404)
                targets = [pid]
            for pid in targets:
                queue_ota_for_profile(bridge, pid, fw_meta)
            return json_no_store({"ok": True, "version": fw_meta["version"], "targets": targets})

        if action == "cancel":
            pid = data.get("profile_id")
            if isinstance(pid, str):
                bridge.pending_ota.pop(pid, None)
            return json_no_store({"ok": True})

        return json_no_store({"error": "unknown_action"}, 400)


class AdminOtaUploadView(HomeAssistantView):
    """Allow an admin to upload a local home_control.bin directly in the HA Sidebar for LAN OTA."""

    url = "/api/home_control_center/admin/ota/upload"
    name = "api:home_control_center:admin:ota:upload"
    requires_auth = True

    def __init__(self, hass: Any) -> None:
        self.hass = hass

    async def post(self, request: web.Request) -> web.Response:
        from .api import current, json_no_store  # noqa: PLC0415

        if not _is_admin(request):
            return json_no_store({"error": "forbidden"}, 403)
        bridge = current(self.hass)
        if not bridge:
            return json_no_store({"error": "not_ready"}, 503)

        profile_id = request.query.get("profile_id", "") if hasattr(request, "query") else ""
        version = str(request.query.get("version", "custom") if hasattr(request, "query") else "custom").strip()[:24] or "custom"
        if profile_id not in bridge.profiles:
            return json_no_store({"error": "not_found", "message": "Onbekend schermprofiel."}, 404)

        raw = bytearray()
        async for chunk in request.content.iter_chunked(32768):
            raw.extend(chunk)
            if len(raw) > MAX_FIRMWARE_BYTES:
                return json_no_store({"error": "too_large", "message": "Bestand groter dan 4 MB."}, 413)
        blob = bytes(raw)
        computed_sha, err = validate_esp_firmware(blob)
        if err or not computed_sha:
            return json_no_store({"error": "invalid_firmware", "message": err or "Ongeldig bestand."}, 400)

        if len(bridge.ota_binaries) >= 2:
            bridge.ota_binaries.clear()
        fw_meta = {
            "version": version,
            "sha256": computed_sha,
            "size": len(blob),
            "blob": blob,
            "source": "upload",
        }
        bridge.ota_binaries[computed_sha] = fw_meta
        job = queue_ota_for_profile(bridge, profile_id, fw_meta)
        return json_no_store({"ok": True, "sha256": computed_sha, "size": len(blob), "job": job})
