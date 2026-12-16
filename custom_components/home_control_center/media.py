"""Generic Home Assistant media player discovery, Radio Browser, Spotify, and cover art helpers."""

from __future__ import annotations

import asyncio
import hashlib
from io import BytesIO
import logging
import time
from typing import Any

_LOGGER = logging.getLogger(__name__)

MAX_MEDIA_PLAYERS = 16
MAX_MEDIA_CATALOG = 24
DEFAULT_PAGE_SIZE = 10
MAX_RADIO_FAVORITES = 48
MAX_ART_BYTES = 2 * 1024 * 1024
ART_SIZE = 80
RADIO_CACHE_TTL = 600.0
ART_CACHE_TTL = 900.0

RADIO_COUNTRIES = ("NL", "BE", "DE", "GB", "US", "FR", "POPULAR")

ALLOWED_MEDIA_ACTIONS = {
    "media_play_pause",
    "media_stop",
    "media_previous_track",
    "media_next_track",
    "volume_up",
    "volume_down",
    "volume_set",
    "volume_mute",
}


def register_art(art_urls: dict[str, str] | None, ref: str | None) -> str | None:
    """Register an image URL or entity art reference and return a short 12-char cache key."""
    if art_urls is None or not ref or not isinstance(ref, str):
        return None
    clean = ref.strip()
    if not clean:
        return None
    key = hashlib.sha256(clean.encode("utf-8")).hexdigest()[:12]
    if len(art_urls) >= 160 and key not in art_urls:
        # Evict oldest entry (dict preserves insertion order).
        art_urls.pop(next(iter(art_urls)))
    art_urls[key] = clean
    return key


def _convert_image_to_rgb565(raw: bytes, size: int = ART_SIZE) -> bytes | None:
    """Decode JPEG/PNG/WebP bytes, square-crop to size x size, and pack as little-endian RGB565."""
    try:
        from PIL import Image, ImageOps  # noqa: PLC0415

        with Image.open(BytesIO(raw)) as img:
            rgb = ImageOps.fit(img.convert("RGB"), (size, size), method=Image.Resampling.LANCZOS)
            pixels = rgb.tobytes()
    except Exception:  # noqa: BLE001
        return None

    out = bytearray(size * size * 2)
    j = 0
    for i in range(0, len(pixels), 3):
        r = pixels[i]
        g = pixels[i + 1]
        b = pixels[i + 2]
        val = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out[j] = val & 0xFF
        out[j + 1] = (val >> 8) & 0xFF
        j += 2
    return bytes(out)


async def async_get_cover_art_rgb565(
    hass: Any,
    key: str,
    art_urls: dict[str, str],
    art_cache: dict[str, tuple[float, bytes]],
) -> bytes | None:
    """Fetch and return cached 80x80 RGB565 cover art bytes for a registered art key."""
    ref = art_urls.get(key)
    if not ref:
        return None

    now_mono = time.monotonic()
    if key in art_cache:
        ts, data = art_cache[key]
        if now_mono - ts < ART_CACHE_TTL:
            return data

    raw: bytes | None = None
    if ref.startswith("entity:"):
        entity_id = ref.split(":", 1)[1]
        component = hass.data.get("entity_components", {}).get("media_player") if hasattr(hass, "data") else None
        entity = component.get_entity(entity_id) if component and hasattr(component, "get_entity") else None
        if entity is not None and hasattr(entity, "async_get_media_image"):
            try:
                img_bytes, _mime = await entity.async_get_media_image()
                if img_bytes and len(img_bytes) <= MAX_ART_BYTES:
                    raw = img_bytes
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Entity media image read failed for %s", entity_id, exc_info=True)
    elif ref.startswith(("https://", "http://")):
        try:
            import aiohttp  # noqa: PLC0415
            from homeassistant.helpers.aiohttp_client import async_get_clientsession  # noqa: PLC0415

            session = async_get_clientsession(hass)
            async with session.get(ref, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status == 200:
                    data = await resp.content.read(MAX_ART_BYTES + 1)
                    if 0 < len(data) <= MAX_ART_BYTES:
                        raw = data
        except Exception:  # noqa: BLE001
            _LOGGER.warning("External cover art fetch failed for %s", ref, exc_info=True)

    if not raw:
        return None

    if hasattr(hass, "async_add_executor_job"):
        rgb565 = await hass.async_add_executor_job(_convert_image_to_rgb565, raw, ART_SIZE)
    else:
        rgb565 = _convert_image_to_rgb565(raw, ART_SIZE)
    if not rgb565:
        return None

    if len(art_cache) >= 64:
        art_cache.pop(next(iter(art_cache)))
    art_cache[key] = (now_mono, rgb565)
    return rgb565


def _find_spotify_entity(entities: Any) -> str | None:
    """Locate the first enabled Spotify media_player entity without hardcoding IDs."""
    for entry in entities.entities.values():
        if not entry.entity_id.startswith("media_player."):
            continue
        if entry.disabled_by or entry.hidden_by:
            continue
        if getattr(entry, "platform", None) == "spotify" or "spotify" in entry.entity_id:
            return entry.entity_id
    return None


def _spotify_sources(hass: Any, spotify_id: str | None) -> list[str]:
    """Return available Spotify Connect playback sources from the Spotify entity."""
    if not spotify_id:
        return []
    st = hass.states.get(spotify_id)
    if not st or st.state in ("unavailable", "unknown"):
        return []
    raw = st.attributes.get("source_list") or []
    return [str(s) for s in raw if isinstance(s, str) and s.strip()]


def _has_spotcast(hass: Any) -> bool:
    """Return True if Spotcast (v6 play_media or legacy start) is available in HA."""
    services = getattr(hass, "services", None)
    if not services or not hasattr(services, "has_service"):
        return False
    return bool(
        services.has_service("spotcast", "play_media")
        or services.has_service("spotcast", "start")
    )


def serialize_media_player(
    hass: Any,
    entities: Any,
    entity_id: str,
    is_default: bool = False,
    art_urls: dict[str, str] | None = None,
    spotify_sources_lower: set[str] | None = None,
    spotcast_available: bool = False,
) -> dict[str, Any] | None:
    """Serialize one media_player entity into a compact display payload with optional art key."""
    entry = entities.async_get(entity_id)
    if entry and (entry.disabled_by or entry.hidden_by):
        return None
    state = hass.states.get(entity_id)
    if not state:
        return None
    val = state.state if state.state not in ("unavailable", "unknown") else None
    name = (
        state.name
        if getattr(state, "name", None)
        else (entry.name or entry.original_name or entity_id if entry else entity_id)
    )
    attrs = state.attributes or {}
    title = attrs.get("media_title")
    artist = attrs.get("media_artist") or attrs.get("media_channel") or attrs.get("app_name")
    volume = attrs.get("volume_level")
    muted = bool(attrs.get("is_volume_muted", False))
    platform = getattr(entry, "platform", None) if entry else None

    obj: dict[str, Any] = {
        "id": entity_id,
        "name": str(name)[:96],
        "state": val,
        "unit": None,
        "muted": muted,
        "is_default": is_default,
        "spotify_capable": bool(
            (spotify_sources_lower and str(name).lower() in spotify_sources_lower)
            or (spotcast_available and platform in ("cast", "spotcast"))
        ),
    }
    if isinstance(title, str) and title:
        obj["title"] = title[:96]
    if isinstance(artist, str) and artist:
        obj["artist"] = artist[:96]
    if isinstance(volume, (int, float)) and 0.0 <= volume <= 1.0:
        obj["volume"] = int(round(volume * 100))

    pic = attrs.get("entity_picture") or attrs.get("entity_picture_local")
    if isinstance(pic, str) and pic:
        art_ref = pic if pic.startswith(("http://", "https://")) else f"entity:{entity_id}"
        art_key = register_art(art_urls, art_ref)
        if art_key:
            obj["art"] = art_key
    return obj


def build_media_summary(
    hass: Any,
    entities: Any,
    profile: dict[str, Any],
    art_urls: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build compact list of available speakers (incl. Spotify Connect), active media, and Spotify status."""
    default_id = profile.get("media_player")
    spotify_id = _find_spotify_entity(entities)
    sp_sources = _spotify_sources(hass, spotify_id)
    sp_sources_lower = {s.lower() for s in sp_sources}
    spotcast_ok = _has_spotcast(hass)

    spotify_ready = False
    spotify_message = "Spotify-integratie niet ingesteld in Home Assistant."
    if spotify_id:
        sp_state = hass.states.get(spotify_id)
        if sp_state and sp_state.state not in ("unavailable", "unknown"):
            spotify_ready = True
            spotify_message = "Verbonden"
        else:
            spotify_message = "Spotify niet verbonden in HA — meld opnieuw aan bij de Spotify-integratie."

    candidates: list[tuple[tuple[int, int, int, str], dict[str, Any]]] = []
    seen: set[str] = set()
    seen_names_lower: set[str] = set()

    def _consider(eid: str) -> None:
        if eid in seen:
            return
        seen.add(eid)
        entry = entities.async_get(eid)
        if entry and (entry.disabled_by or entry.hidden_by):
            return
        is_default = eid == default_id
        if eid == spotify_id and not is_default:
            sp = hass.states.get(eid)
            if not sp or sp.state in ("unavailable", "unknown"):
                return
        obj = serialize_media_player(
            hass,
            entities,
            eid,
            is_default=is_default,
            art_urls=art_urls,
            spotify_sources_lower=sp_sources_lower,
            spotcast_available=spotcast_ok,
        )
        if not obj:
            return
        if eid == spotify_id:
            obj["spotify_capable"] = True
        if obj["state"] is None and not is_default:
            return
        seen_names_lower.add(obj["name"].lower())
        active_rank = 0 if obj["state"] in ("playing", "paused") else 1
        default_rank = 0 if is_default else 1
        spotify_rank = 0 if obj["spotify_capable"] else 1
        candidates.append(((default_rank, active_rank, spotify_rank, obj["name"].lower()), obj))

    if default_id:
        _consider(default_id)

    for entry in entities.entities.values():
        if entry.entity_id.startswith("media_player."):
            _consider(entry.entity_id)

    if hasattr(hass.states, "async_all"):
        try:
            for st in hass.states.async_all("media_player"):
                _consider(st.entity_id)
        except Exception:  # noqa: BLE001
            pass

    # Add Spotify Connect devices from source_list that aren't already listed as a HA media_player.
    for src_name in sp_sources:
        if src_name.lower() in seen_names_lower:
            continue
        seen_names_lower.add(src_name.lower())
        candidates.append(
            (
                (1, 1, 0, src_name.lower()),
                {
                    "id": f"spotify_source:{src_name[:96]}",
                    "name": src_name[:96],
                    "state": "idle",
                    "unit": None,
                    "muted": False,
                    "is_default": False,
                    "spotify_capable": True,
                },
            )
        )

    candidates.sort(key=lambda pair: pair[0])
    players = [obj for _, obj in candidates[:MAX_MEDIA_PLAYERS]]

    active_player: dict[str, Any] | None = None
    for p in players:
        if p["is_default"] and p["state"] in ("playing", "paused"):
            active_player = p
            break
    if active_player is None:
        for p in players:
            if p["state"] in ("playing", "paused"):
                active_player = p
                break

    return {
        "default_player": default_id,
        "active_player": active_player,
        "players": players,
        "spotify_ready": spotify_ready,
        "spotify_message": spotify_message,
        "spotify_sources": sp_sources[:8],
    }


def toggle_radio_favorite(
    profile: dict[str, Any],
    media_id: str,
    name: str | None = None,
    media_type: str | None = None,
    art_ref: str | None = None,
) -> dict[str, Any]:
    """Add or remove a Radio Browser station from a display profile's favorites."""
    favs = [
        dict(item)
        for item in (profile.get("radio_favorites") or [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]
    existing = next((i for i, item in enumerate(favs) if item["id"] == media_id), None)
    if existing is not None:
        favs.pop(existing)
    else:
        if len(favs) >= MAX_RADIO_FAVORITES:
            favs.pop(0)
        entry: dict[str, Any] = {
            "id": media_id[:192],
            "name": (name or media_id)[:96],
            "type": (media_type or "music")[:48],
        }
        if art_ref:
            entry["thumb"] = art_ref[:256]
        favs.append(entry)
    return {**profile, "radio_favorites": favs}


async def _async_browse_radio_browser(
    hass: Any,
    country: str,
    radio_cache: dict[str, tuple[float, list[dict[str, Any]]]],
) -> tuple[bool, str, list[dict[str, Any]]]:
    """Fetch ALL working stations for a country (default NL) from HA's Radio Browser."""
    code = country.upper() if country and country.upper() in RADIO_COUNTRIES else "NL"
    cache_key = f"radio:{code}"
    now_mono = time.monotonic()
    if cache_key in radio_cache:
        ts, cached_items = radio_cache[cache_key]
        if now_mono - ts < RADIO_CACHE_TTL:
            label = "Populair" if code == "POPULAR" else f"Radio Browser ({code})"
            return True, label, cached_items

    stations: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()

    # Path 1: Direct HA Radio Browser integration client (entry.runtime_data), full country list.
    try:
        entries = (
            hass.config_entries.async_entries("radio_browser")
            if hasattr(hass, "config_entries") and hasattr(hass.config_entries, "async_entries")
            else []
        )
        radios_client = None
        for entry in entries:
            rd = getattr(entry, "runtime_data", None)
            if rd is not None and hasattr(rd, "stations"):
                radios_client = rd
                break
        if radios_client is None and hasattr(hass, "data"):
            rb_data = hass.data.get("radio_browser")
            if hasattr(rb_data, "stations"):
                radios_client = rb_data
            elif isinstance(rb_data, dict):
                for val in rb_data.values():
                    if hasattr(val, "stations"):
                        radios_client = val
                        break

        if radios_client is not None:
            from radios import FilterBy, Order  # noqa: PLC0415

            kwargs: dict[str, Any] = {
                "hide_broken": True,
                "order": Order.VOTES,
                "reverse": True,
                "limit": 1000 if code != "POPULAR" else 200,
            }
            if code != "POPULAR":
                kwargs["filter_by"] = FilterBy.COUNTRY_CODE_EXACT
                kwargs["filter_term"] = code
            raw_stations = await radios_client.stations(**kwargs)
            for st in raw_stations or []:
                uuid = str(getattr(st, "uuid", "") or "")
                title = str(getattr(st, "name", "") or "").strip()
                if not uuid or not title or title.lower() in seen_names:
                    continue
                cid = f"media-source://radio_browser/{uuid}"
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)
                seen_names.add(title.lower())
                thumb = str(getattr(st, "favicon", "") or "").strip()
                stations.append(
                    {
                        "id": cid[:192],
                        "name": title[:96],
                        "type": "music",
                        "thumb": thumb[:256] if thumb.startswith(("http://", "https://")) else "",
                    }
                )
    except Exception:  # noqa: BLE001
        _LOGGER.warning("Direct Radio Browser client query failed for %s; falling back to media_source", code, exc_info=True)

    # Path 2: Fallback via HA media_source.async_browse_media.
    if not stations:
        try:
            from homeassistant.components import media_source  # noqa: PLC0415

            target_uri = "media-source://radio_browser/popular"
            if code != "POPULAR":
                country_root = await media_source.async_browse_media(
                    hass, "media-source://radio_browser/country"
                )
                for child in getattr(country_root, "children", None) or []:
                    cid = str(getattr(child, "media_content_id", "") or "")
                    if cid.upper().endswith(f"/{code}"):
                        target_uri = cid
                        break
            browsed = await media_source.async_browse_media(hass, target_uri)
            for child in getattr(browsed, "children", None) or []:
                if not getattr(child, "can_play", False):
                    continue
                cid = str(getattr(child, "media_content_id", "") or "")
                title = str(getattr(child, "title", "") or "").strip()
                ctype = str(getattr(child, "media_content_type", "") or "music")
                thumb = str(getattr(child, "thumbnail", "") or "").strip()
                if not cid or not title or cid in seen_ids or title.lower() in seen_names:
                    continue
                seen_ids.add(cid)
                seen_names.add(title.lower())
                stations.append(
                    {
                        "id": cid[:192],
                        "name": title[:96],
                        "type": ctype[:48],
                        "thumb": thumb[:256] if thumb.startswith(("http://", "https://")) else "",
                    }
                )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Radio Browser media_source browse failed for %s", code, exc_info=True)

    if not stations:
        return False, f"Kon geen zenders ophalen voor {code} via Radio Browser.", []

    radio_cache[cache_key] = (now_mono, stations)
    label = "Populair" if code == "POPULAR" else f"Radio Browser ({code})"
    return True, label, stations


def lookup_cached_radio_thumb(
    radio_cache: dict[str, tuple[float, list[dict[str, Any]]]],
    media_id: str,
) -> str | None:
    """Find a station's logo URL from the in-memory Radio Browser cache when starring a favorite."""
    for _ts, stations in radio_cache.values():
        for st in stations:
            if st.get("id") == media_id and st.get("thumb"):
                return str(st["thumb"])
    return None


async def _async_browse_spotify(
    hass: Any,
    entities: Any,
    art_urls: dict[str, str] | None = None,
) -> tuple[bool, str, list[dict[str, Any]]]:
    """Browse user playlists from Home Assistant's Spotify integration including cover art."""
    spotify_id = _find_spotify_entity(entities)
    if not spotify_id:
        return False, "Spotify-integratie niet ingesteld in Home Assistant.", []

    state = hass.states.get(spotify_id)
    if not state or state.state in ("unavailable", "unknown"):
        return False, "Spotify niet verbonden in HA — meld opnieuw aan bij de Spotify-integratie.", []

    component = hass.data.get("entity_components", {}).get("media_player") if hasattr(hass, "data") else None
    entity = component.get_entity(spotify_id) if component and hasattr(component, "get_entity") else None
    if entity is None or not hasattr(entity, "async_browse_media"):
        return False, "Spotify-bibliotheek kon niet worden uitgelezen.", []

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    browse_targets = [
        ("current_user_playlists", "current_user_playlists"),
        ("current_user_recently_played", "current_user_recently_played"),
        (None, None),
    ]
    for content_type, content_id in browse_targets:
        try:
            if content_type is None:
                browsed = await entity.async_browse_media()
            else:
                browsed = await entity.async_browse_media(content_type, content_id)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Spotify browse failed for %s", content_id, exc_info=True)
            continue
        for child in getattr(browsed, "children", None) or []:
            if not getattr(child, "can_play", False):
                continue
            cid = str(getattr(child, "media_content_id", "") or "")
            title = str(getattr(child, "title", "") or "").strip()
            ctype = str(getattr(child, "media_content_type", "") or "playlist")
            thumb = str(getattr(child, "thumbnail", "") or "").strip()
            if not cid or not title or cid in seen:
                continue
            seen.add(cid)
            item_obj: dict[str, Any] = {
                "id": cid[:192],
                "name": title[:96],
                "type": ctype[:48],
                "favorite": False,
                "thumb": thumb[:256] if thumb.startswith(("http://", "https://")) else "",
            }
            items.append(item_obj)
        if items:
            break

    if not items:
        return True, "Geen Spotify-afspeellijsten gevonden.", []
    return True, f"Spotify · {len(items)} afspeellijsten", items


def _paginate(items: list[dict[str, Any]], page: int, page_size: int) -> tuple[int, int, int, list[dict[str, Any]]]:
    """Slice a list into a 1-based page and return (page, total_pages, total_items, page_slice)."""
    ps = max(1, min(MAX_MEDIA_CATALOG, page_size))
    total_items = len(items)
    total_pages = max(1, (total_items + ps - 1) // ps)
    cur_page = max(1, min(total_pages, page))
    start = (cur_page - 1) * ps
    return cur_page, total_pages, total_items, items[start : start + ps]


async def async_get_media_catalog(
    hass: Any,
    entities: Any,
    profile: dict[str, Any],
    source: str,
    filter_mode: str,
    radio_cache: dict[str, tuple[float, list[dict[str, Any]]]],
    country: str = "NL",
    art_urls: dict[str, str] | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    query: str = "",
) -> dict[str, Any]:
    """Return paginated Radio Browser (no logos for full country list, logos for favorites) or Spotify items."""
    q_clean = query.strip()[:64] if isinstance(query, str) else ""
    q_low = q_clean.lower()

    if source == "spotify":
        ready, msg, all_items = await _async_browse_spotify(hass, entities, art_urls=art_urls)
        if q_low:
            all_items = [it for it in all_items if q_low in it["name"].lower()]
        cur_p, tot_p, tot_n, page_slice = _paginate(all_items, page, page_size)
        out_items = []
        for it in page_slice:
            obj: dict[str, Any] = {
                "id": it["id"],
                "name": it["name"],
                "type": it["type"],
                "favorite": False,
            }
            if it.get("thumb"):
                ak = register_art(art_urls, it["thumb"])
                if ak:
                    obj["art"] = ak
            out_items.append(obj)
        return {
            "source": "spotify",
            "filter": "all",
            "country": "NL",
            "query": q_clean,
            "page": cur_p,
            "page_size": max(1, min(MAX_MEDIA_CATALOG, page_size)),
            "total_pages": tot_p,
            "total_items": tot_n,
            "ready": ready,
            "message": msg,
            "items": out_items,
        }

    code = country.upper() if country and country.upper() in RADIO_COUNTRIES else "NL"
    fav_list = [
        item
        for item in (profile.get("radio_favorites") or [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]
    fav_ids = {item["id"] for item in fav_list}

    if filter_mode == "favorites":
        filtered_favs = (
            [f for f in fav_list if q_low in str(f.get("name", "")).lower()] if q_low else fav_list
        )
        cur_p, tot_p, tot_n, page_slice = _paginate(filtered_favs, page, page_size)
        items = []
        for item in page_slice:
            out_it: dict[str, Any] = {
                "id": item["id"][:192],
                "name": str(item.get("name") or item["id"])[:96],
                "type": str(item.get("type") or "music")[:48],
                "favorite": True,
            }
            if item.get("thumb"):
                ak = register_art(art_urls, item["thumb"])
                if ak:
                    out_it["art"] = ak
            items.append(out_it)
        msg = (
            f"{tot_n} favoriete zender(s)"
            if tot_n
            else "Nog geen favorieten — tik op ☆ bij 'Zenders' om zenders toe te voegen."
        )
        return {
            "source": "radio",
            "filter": "favorites",
            "country": code,
            "query": q_clean,
            "page": cur_p,
            "page_size": max(1, min(MAX_MEDIA_CATALOG, page_size)),
            "total_pages": tot_p,
            "total_items": tot_n,
            "ready": True,
            "message": msg,
            "items": items,
        }

    # Full country station list: server-side searched & paginated, intentionally omitting logos.
    ready, label, catalog = await _async_browse_radio_browser(hass, code, radio_cache)
    filtered = [st for st in catalog if q_low in st["name"].lower()] if q_low else catalog
    cur_p, tot_p, tot_n, page_slice = _paginate(filtered, page, page_size)
    out_stations = [
        {
            "id": st["id"],
            "name": st["name"],
            "type": st["type"],
            "favorite": st["id"] in fav_ids,
        }
        for st in page_slice
    ]
    if q_clean:
        msg = f"{label} · {tot_n} resultaten voor '{q_clean}'"
    else:
        msg = f"{label} · {tot_n} zenders" if ready and tot_n else label
    return {
        "source": "radio",
        "filter": "all",
        "country": code,
        "query": q_clean,
        "page": cur_p,
        "page_size": max(1, min(MAX_MEDIA_CATALOG, page_size)),
        "total_pages": tot_p,
        "total_items": tot_n,
        "ready": ready,
        "message": msg,
        "items": out_stations,
    }


def _normalize_spotify_uri(media_id: str) -> str:
    """Convert HA spotify://<entry_id>/spotify:playlist:... into clean spotify:playlist:... URI."""
    if media_id.startswith("spotify://"):
        parts = media_id.split("/", 3)
        if len(parts) == 4 and parts[3].startswith("spotify:"):
            return parts[3]
    return media_id


async def async_play_media(
    hass: Any,
    entities: Any,
    target_player_id: str,
    media_id: str,
    media_type: str | None = None,
) -> tuple[bool, str | None]:
    """Start playback of a Radio Browser or Spotify item on the chosen speaker."""
    if not target_player_id or not media_id:
        return False, "Ongeldige speler of mediabron."

    is_spotify_uri = (
        media_id.startswith("spotify:")
        or media_id.startswith("spotify://")
        or media_id.startswith("media-source://spotify")
    )

    if is_spotify_uri:
        spotify_id = _find_spotify_entity(entities)
        if not spotify_id:
            return False, "Spotify-integratie niet gevonden in Home Assistant."
        sp_state = hass.states.get(spotify_id)
        if not sp_state or sp_state.state in ("unavailable", "unknown"):
            return False, "Spotify is niet verbonden in Home Assistant."

        sources = _spotify_sources(hass, spotify_id)
        clean_uri = _normalize_spotify_uri(media_id)
        desired_source: str | None = None

        if target_player_id.startswith("spotify_source:"):
            wanted = target_player_id.split(":", 1)[1]
            desired_source = next((s for s in sources if s.lower() == wanted.lower()), None)
        elif target_player_id == spotify_id:
            cur_src = sp_state.attributes.get("source")
            if isinstance(cur_src, str) and cur_src in sources:
                desired_source = cur_src
            elif sources:
                desired_source = sources[0]
        else:
            target_state = hass.states.get(target_player_id)
            target_name = getattr(target_state, "name", "") if target_state else ""
            if target_name:
                desired_source = next(
                    (s for s in sources if s.lower() == str(target_name).lower()),
                    None,
                )
                if not desired_source:
                    desired_source = next(
                        (
                            s
                            for s in sources
                            if str(target_name).lower() in s.lower()
                            or s.lower() in str(target_name).lower()
                        ),
                        None,
                    )

        if desired_source:
            await hass.services.async_call(
                "media_player",
                "select_source",
                {"entity_id": spotify_id, "source": desired_source},
                blocking=True,
            )
            await asyncio.sleep(0.45)
            await hass.services.async_call(
                "media_player",
                "play_media",
                {
                    "entity_id": spotify_id,
                    "media_content_id": clean_uri,
                    "media_content_type": media_type or "playlist",
                },
                blocking=True,
            )
            return True, None

        # Spotcast v6 (spotcast.play_media) or legacy Spotcast (spotcast.start) for Google Cast speakers.
        if target_player_id.startswith("media_player.") and hasattr(hass.services, "has_service"):
            if hass.services.has_service("spotcast", "play_media"):
                await hass.services.async_call(
                    "spotcast",
                    "play_media",
                    {
                        "media_player": {"entity_id": target_player_id},
                        "spotify_uri": clean_uri,
                    },
                    blocking=True,
                )
                return True, None
            if hass.services.has_service("spotcast", "start"):
                await hass.services.async_call(
                    "spotcast",
                    "start",
                    {"entity_id": target_player_id, "uri": clean_uri},
                    blocking=True,
                )
                return True, None

        if sources:
            avail = ", ".join(sources[:3])
            return False, f"Kies bij 'Afspelen op' een Spotify-apparaat ({avail})."
        return False, "Open Spotify op een speaker of pc zodat Spotify Connect een doel ziet."

    # Radio Browser or generic media_source playback on a Home Assistant media_player.
    if not target_player_id.startswith("media_player."):
        return False, "Kies een Home Assistant-speaker bij 'Afspelen op' om radio af te spelen."
    entry = entities.async_get(target_player_id)
    if entry and (entry.disabled_by or entry.hidden_by):
        return False, "Gekozen mediaspeler is uitgeschakeld."
    if not hass.states.get(target_player_id):
        return False, "Gekozen mediaspeler is niet beschikbaar."

    await hass.services.async_call(
        "media_player",
        "play_media",
        {
            "entity_id": target_player_id,
            "media_content_id": media_id,
            "media_content_type": media_type or "music",
        },
        blocking=True,
    )
    return True, None
