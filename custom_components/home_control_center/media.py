"""Generic Home Assistant media player discovery, Radio Browser, and Spotify catalog helpers."""

from __future__ import annotations

import logging
import time
from typing import Any

_LOGGER = logging.getLogger(__name__)

MAX_MEDIA_PLAYERS = 16
MAX_MEDIA_CATALOG = 24
MAX_RADIO_FAVORITES = 24
RADIO_CACHE_TTL = 600.0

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


def serialize_media_player(
    hass: Any,
    entities: Any,
    entity_id: str,
    is_default: bool = False,
) -> dict[str, Any] | None:
    """Serialize one media_player entity into a compact display payload."""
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

    obj: dict[str, Any] = {
        "id": entity_id,
        "name": str(name)[:96],
        "state": val,
        "unit": None,
        "muted": muted,
        "is_default": is_default,
    }
    if isinstance(title, str) and title:
        obj["title"] = title[:96]
    if isinstance(artist, str) and artist:
        obj["artist"] = artist[:96]
    if isinstance(volume, (int, float)) and 0.0 <= volume <= 1.0:
        obj["volume"] = int(round(volume * 100))
    return obj


def build_media_summary(hass: Any, entities: Any, profile: dict[str, Any]) -> dict[str, Any]:
    """Build compact list of available media players, active lockscreen session, and Spotify status."""
    default_id = profile.get("media_player")
    spotify_id = _find_spotify_entity(entities)

    spotify_ready = False
    spotify_message = "Spotify-integratie niet ingesteld in Home Assistant."
    if spotify_id:
        sp_state = hass.states.get(spotify_id)
        if sp_state and sp_state.state not in ("unavailable", "unknown"):
            spotify_ready = True
            spotify_message = "Verbonden"
        else:
            spotify_message = "Spotify niet verbonden in HA — meld opnieuw aan bij de Spotify-integratie."

    candidates: list[tuple[tuple[int, int, str], dict[str, Any]]] = []
    seen: set[str] = set()

    def _consider(eid: str) -> None:
        if eid in seen:
            return
        seen.add(eid)
        entry = entities.async_get(eid)
        if entry and (entry.disabled_by or entry.hidden_by):
            return
        is_default = eid == default_id
        # Hide virtual unavailable Spotify source entity from speaker picker unless it is the default.
        if eid == spotify_id and not is_default:
            sp = hass.states.get(eid)
            if not sp or sp.state in ("unavailable", "unknown"):
                return
        obj = serialize_media_player(hass, entities, eid, is_default=is_default)
        if not obj:
            return
        if obj["state"] is None and not is_default:
            return
        active_rank = 0 if obj["state"] in ("playing", "paused") else 1
        default_rank = 0 if is_default else 1
        candidates.append(((default_rank, active_rank, obj["name"].lower()), obj))

    if default_id:
        _consider(default_id)

    for entry in entities.entities.values():
        if entry.entity_id.startswith("media_player."):
            _consider(entry.entity_id)

    # Also check states in case a media_player has no registry entry.
    if hasattr(hass.states, "async_all"):
        try:
            for st in hass.states.async_all("media_player"):
                _consider(st.entity_id)
        except Exception:  # noqa: BLE001
            pass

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
    }


def toggle_radio_favorite(
    profile: dict[str, Any],
    media_id: str,
    name: str | None = None,
    media_type: str | None = None,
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
        favs.append(
            {
                "id": media_id[:192],
                "name": (name or media_id)[:96],
                "type": (media_type or "music")[:48],
            }
        )
    return {**profile, "radio_favorites": favs}


async def _async_browse_radio_browser(
    hass: Any,
    radio_cache: dict[str, tuple[float, list[dict[str, Any]]]],
) -> tuple[bool, str, list[dict[str, Any]]]:
    """Browse stations from Home Assistant's built-in Radio Browser media source."""
    country = str(getattr(getattr(hass, "config", None), "country", None) or "NL").upper()
    cache_key = f"radio:{country}"
    now_mono = time.monotonic()
    if cache_key in radio_cache:
        ts, items = radio_cache[cache_key]
        if now_mono - ts < RADIO_CACHE_TTL:
            return True, f"Radio Browser ({country})", items

    try:
        from homeassistant.components import media_source  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False, "Radio Browser-integratie niet beschikbaar in Home Assistant.", []

    uris_to_try = [
        f"media-source://radio_browser/country/{country}",
        "media-source://radio_browser/popular",
        "media-source://radio_browser",
    ]
    stations: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()

    for uri in uris_to_try:
        try:
            browsed = await media_source.async_browse_media(hass, uri)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Radio Browser browse failed for %s", uri, exc_info=True)
            continue
        children = getattr(browsed, "children", None) or []
        for child in children:
            if not getattr(child, "can_play", False):
                continue
            cid = str(getattr(child, "media_content_id", "") or "")
            title = str(getattr(child, "title", "") or "").strip()
            ctype = str(getattr(child, "media_content_type", "") or "music")
            if not cid or not title or cid in seen_ids or title.lower() in seen_names:
                continue
            seen_ids.add(cid)
            seen_names.add(title.lower())
            stations.append({"id": cid[:192], "name": title[:96], "type": ctype[:48]})
            if len(stations) >= 40:
                break
        if stations:
            break

    if not stations:
        return False, "Geen zenders ontvangen van Radio Browser in Home Assistant.", []

    radio_cache[cache_key] = (now_mono, stations)
    return True, f"Radio Browser ({country})", stations


async def _async_browse_spotify(hass: Any, entities: Any) -> tuple[bool, str, list[dict[str, Any]]]:
    """Browse user playlists from Home Assistant's Spotify integration."""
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
            if not cid or not title or cid in seen:
                continue
            seen.add(cid)
            items.append({"id": cid[:192], "name": title[:96], "type": ctype[:48], "favorite": False})
            if len(items) >= MAX_MEDIA_CATALOG:
                break
        if items:
            break

    if not items:
        return True, "Geen Spotify-afspeellijsten gevonden.", []
    return True, "Spotify", items


async def async_get_media_catalog(
    hass: Any,
    entities: Any,
    profile: dict[str, Any],
    source: str,
    filter_mode: str,
    radio_cache: dict[str, tuple[float, list[dict[str, Any]]]],
) -> dict[str, Any]:
    """Return playable Radio Browser or Spotify items for the Media page and source popup."""
    if source == "spotify":
        ready, msg, items = await _async_browse_spotify(hass, entities)
        return {"source": "spotify", "filter": "all", "ready": ready, "message": msg, "items": items}

    fav_list = [
        item
        for item in (profile.get("radio_favorites") or [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    ]
    fav_ids = {item["id"] for item in fav_list}

    if filter_mode == "favorites":
        items = [
            {
                "id": item["id"][:192],
                "name": str(item.get("name") or item["id"])[:96],
                "type": str(item.get("type") or "music")[:48],
                "favorite": True,
            }
            for item in fav_list[:MAX_MEDIA_CATALOG]
        ]
        msg = (
            f"{len(items)} favoriete zender(s)"
            if items
            else "Nog geen favorieten — tik op ☆ bij 'Alles' om zenders toe te voegen."
        )
        return {"source": "radio", "filter": "favorites", "ready": True, "message": msg, "items": items}

    ready, msg, catalog = await _async_browse_radio_browser(hass, radio_cache)
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    # Favorites first, then Radio Browser popular/country stations.
    for item in fav_list:
        seen.add(item["id"])
        merged.append(
            {
                "id": item["id"][:192],
                "name": str(item.get("name") or item["id"])[:96],
                "type": str(item.get("type") or "music")[:48],
                "favorite": True,
            }
        )
    for st in catalog:
        if st["id"] in seen:
            continue
        seen.add(st["id"])
        merged.append({**st, "favorite": st["id"] in fav_ids})
        if len(merged) >= MAX_MEDIA_CATALOG:
            break
    return {"source": "radio", "filter": "all", "ready": ready, "message": msg, "items": merged}


async def async_play_media(
    hass: Any,
    entities: Any,
    target_player_id: str,
    media_id: str,
    media_type: str | None = None,
) -> bool:
    """Start playback of a Radio Browser or Spotify item on the chosen media_player."""
    if not target_player_id.startswith("media_player.") or not media_id:
        return False
    entry = entities.async_get(target_player_id)
    if entry and (entry.disabled_by or entry.hidden_by):
        return False
    target_state = hass.states.get(target_player_id)
    if not target_state:
        return False

    is_spotify_uri = media_id.startswith("spotify:") or media_id.startswith("media-source://spotify")
    spotify_id = _find_spotify_entity(entities) if is_spotify_uri else None

    if is_spotify_uri and spotify_id and target_player_id != spotify_id:
        sp_state = hass.states.get(spotify_id)
        if sp_state and sp_state.state not in ("unavailable", "unknown"):
            sources = sp_state.attributes.get("source_list") or []
            target_name = getattr(target_state, "name", "") or ""
            matched = next(
                (src for src in sources if str(src).lower() == str(target_name).lower()),
                None,
            )
            if matched:
                await hass.services.async_call(
                    "media_player",
                    "select_source",
                    {"entity_id": spotify_id, "source": matched},
                    blocking=True,
                )
                await hass.services.async_call(
                    "media_player",
                    "play_media",
                    {
                        "entity_id": spotify_id,
                        "media_content_id": media_id,
                        "media_content_type": media_type or "playlist",
                    },
                    blocking=True,
                )
                return True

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
    return True
