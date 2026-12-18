"""Unit tests for Home Control Center HA dashboard projection and scoped actions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import types
import unittest


def _load_api_module():
    """Load api.py with lightweight Home Assistant stubs for host unit testing."""
    ha_pkg = types.ModuleType("homeassistant")
    ha_components = types.ModuleType("homeassistant.components")
    ha_http = types.ModuleType("homeassistant.components.http")
    ha_helpers = types.ModuleType("homeassistant.helpers")

    class _View:
        pass

    ha_http.HomeAssistantView = _View

    for reg_name in ("area_registry", "device_registry", "entity_registry"):
        mod = types.ModuleType(f"homeassistant.helpers.{reg_name}")
        mod.async_get = lambda hass, key=reg_name: getattr(hass, key)
        setattr(ha_helpers, reg_name, mod)
        sys.modules[f"homeassistant.helpers.{reg_name}"] = mod

    aiohttp_mod = types.ModuleType("aiohttp")
    aiohttp_web = types.ModuleType("aiohttp.web")
    aiohttp_web.Response = object
    aiohttp_web.Request = object
    aiohttp_web.json_response = lambda data, status=200, headers=None: (status, data, headers)
    aiohttp_mod.web = aiohttp_web

    sys.modules["aiohttp"] = aiohttp_mod
    sys.modules["aiohttp.web"] = aiohttp_web
    sys.modules["homeassistant"] = ha_pkg
    sys.modules["homeassistant.components"] = ha_components
    sys.modules["homeassistant.components.http"] = ha_http
    sys.modules["homeassistant.helpers"] = ha_helpers

    comp_dir = (
        Path(__file__).resolve().parents[1]
        / "custom_components/home_control_center"
    )
    pkg = types.ModuleType("hcc_test_pkg")
    pkg.__path__ = [str(comp_dir)]
    sys.modules["hcc_test_pkg"] = pkg

    sec_spec = importlib.util.spec_from_file_location("hcc_test_pkg.security", comp_dir / "security.py")
    sec_mod = importlib.util.module_from_spec(sec_spec)
    sys.modules["hcc_test_pkg.security"] = sec_mod
    sec_spec.loader.exec_module(sec_mod)

    med_spec = importlib.util.spec_from_file_location("hcc_test_pkg.media", comp_dir / "media.py")
    med_mod = importlib.util.module_from_spec(med_spec)
    sys.modules["hcc_test_pkg.media"] = med_mod
    med_spec.loader.exec_module(med_mod)

    api_spec = importlib.util.spec_from_file_location("hcc_test_pkg.api", comp_dir / "api.py")
    api_mod = importlib.util.module_from_spec(api_spec)
    sys.modules["hcc_test_pkg.api"] = api_mod
    api_spec.loader.exec_module(api_mod)

    admin_spec = importlib.util.spec_from_file_location("hcc_test_pkg.admin", comp_dir / "admin.py")
    admin_mod = importlib.util.module_from_spec(admin_spec)
    sys.modules["hcc_test_pkg.admin"] = admin_mod
    admin_spec.loader.exec_module(admin_mod)

    ota_spec = importlib.util.spec_from_file_location("hcc_test_pkg.ota", comp_dir / "ota.py")
    ota_mod = importlib.util.module_from_spec(ota_spec)
    sys.modules["hcc_test_pkg.ota"] = ota_mod
    ota_spec.loader.exec_module(ota_mod)

    feat_spec = importlib.util.spec_from_file_location("hcc_test_pkg.features", comp_dir / "features.py")
    feat_mod = importlib.util.module_from_spec(feat_spec)
    sys.modules["hcc_test_pkg.features"] = feat_mod
    feat_spec.loader.exec_module(feat_mod)
    return api_mod


api = _load_api_module()


@dataclass
class FakeArea:
    id: str
    name: str
    floor_id: str | None = None


@dataclass
class FakeFloor:
    floor_id: str
    name: str
    level: int | None = None


@dataclass
class FakeDevice:
    id: str
    area_id: str | None = None


@dataclass
class FakeEntityEntry:
    entity_id: str
    area_id: str | None = None
    device_id: str | None = None
    name: str | None = None
    original_name: str | None = None
    disabled_by: str | None = None
    hidden_by: str | None = None
    entity_category: str | None = None


@dataclass
class FakeState:
    entity_id: str
    state: str
    name: str
    attributes: dict = field(default_factory=dict)


class FakeRegistry:
    def __init__(self, items: dict) -> None:
        self.entities = items

    def get(self, key: str):
        return self.entities.get(key)

    def async_get(self, key: str):
        return self.entities.get(key)

    def async_get_area(self, key: str):
        return self.entities.get(key)


class FakeHass:
    def __init__(self, areas, devices, entities, states) -> None:
        self.area_registry = FakeRegistry(areas)
        self.device_registry = FakeRegistry(devices)
        self.entity_registry = FakeRegistry(entities)
        self.states = FakeRegistry(states)


class DashboardAndActionTests(unittest.TestCase):
    """Verify room scoping, light capabilities, scenes, widgets, and action checks."""

    def setUp(self) -> None:
        areas = {"living": FakeArea("living", "Woonkamer"), "kitchen": FakeArea("kitchen", "Keuken")}
        devices = {
            "dev_living": FakeDevice("dev_living", "living"),
            "dev_kitchen": FakeDevice("dev_kitchen", "kitchen"),
        }
        entities = {
            "light.plafond": FakeEntityEntry("light.plafond", device_id="dev_living"),
            "light.keuken": FakeEntityEntry("light.keuken", device_id="dev_kitchen"),
            "light.override": FakeEntityEntry("light.override", area_id="living", device_id="dev_kitchen"),
            "switch.koffie": FakeEntityEntry("switch.koffie", device_id="dev_living"),
            "scene.filmavond": FakeEntityEntry("scene.filmavond", device_id="dev_living"),
            "sensor.temp": FakeEntityEntry("sensor.temp", device_id="dev_living"),
            "sensor.hum": FakeEntityEntry("sensor.hum", device_id="dev_living"),
            "sensor.rssi": FakeEntityEntry("sensor.rssi", device_id="dev_living", entity_category="diagnostic"),
            "binary_sensor.deur": FakeEntityEntry("binary_sensor.deur", device_id="dev_living"),
            "sensor.offline": FakeEntityEntry("sensor.offline", device_id="dev_living"),
            "light.hidden": FakeEntityEntry("light.hidden", device_id="dev_living", hidden_by="user"),
            "media_player.nest": FakeEntityEntry("media_player.nest", device_id="dev_living"),
        }
        states = {
            "light.plafond": FakeState(
                "light.plafond",
                "on",
                "Plafondlamp",
                {
                    "supported_color_modes": ["color_temp", "hs"],
                    "color_mode": "color_temp",
                    "brightness": 153,
                    "color_temp_kelvin": 3000,
                    "min_color_temp_kelvin": 2000,
                    "max_color_temp_kelvin": 6500,
                    "rgb_color": [255, 180, 110],
                },
            ),
            "light.keuken": FakeState("light.keuken", "off", "Keukenlamp", {"supported_color_modes": ["onoff"]}),
            "light.override": FakeState("light.override", "off", "Leeslamp", {"supported_color_modes": ["onoff"]}),
            "switch.koffie": FakeState("switch.koffie", "off", "Koffie"),
            "scene.filmavond": FakeState("scene.filmavond", "unknown", "Filmavond"),
            "sensor.temp": FakeState("sensor.temp", "21.5", "Temperatuur", {"unit_of_measurement": "°C"}),
            "sensor.hum": FakeState("sensor.hum", "48", "Luchtvochtigheid", {"unit_of_measurement": "%"}),
            "sensor.rssi": FakeState("sensor.rssi", "-62", "WiFi Signaal", {"unit_of_measurement": "dBm"}),
            "binary_sensor.deur": FakeState("binary_sensor.deur", "off", "Voordeur"),
            "sensor.offline": FakeState("sensor.offline", "unavailable", "A-Offline Sensor"),
            "light.hidden": FakeState("light.hidden", "on", "Verborgen"),
            "media_player.nest": FakeState(
                "media_player.nest",
                "playing",
                "Nest Mini",
                {"media_title": "NPO Radio 2", "media_artist": "Live", "volume_level": 0.45},
            ),
        }
        self.hass = FakeHass(areas, devices, entities, states)
        self.profile = {
            "name": "Woonkamer paneel",
            "area": "living",
            "media_player": "media_player.nest",
            "widgets": ["sensor.temp", "sensor.hum"],
        }

    def test_dashboard_groups_and_light_capabilities(self) -> None:
        result = api.build_dashboard(self.hass, self.profile)
        self.assertEqual(result["name"], "Woonkamer paneel")
        self.assertEqual(result["area"], "Woonkamer")
        self.assertEqual([w["id"] for w in result["widgets"]], ["sensor.temp", "sensor.hum"])
        self.assertEqual([s["id"] for s in result["scenes"]], ["scene.filmavond"])
        self.assertEqual([l["id"] for l in result["lights"]], ["light.override", "light.plafond"])

        plafond = result["lights"][1]
        self.assertTrue(plafond["can_dim"])
        self.assertTrue(plafond["can_ct"])
        self.assertTrue(plafond["can_color"])
        self.assertEqual(plafond["brightness"], 60)
        self.assertEqual(plafond["kelvin"], 3000)
        self.assertEqual(plafond["min_kelvin"], 2000)
        self.assertEqual(plafond["max_kelvin"], 6500)
        self.assertEqual(plafond["rgb"], [255, 180, 110])
        self.assertFalse(plafond["color_active"])

        leeslamp = result["lights"][0]
        self.assertFalse(leeslamp["can_dim"])
        self.assertFalse(leeslamp["can_ct"])
        self.assertFalse(leeslamp["can_color"])

        # Available sensors sorted before unavailable sensors even if alphabetically later.
        self.assertEqual([d["id"] for d in result["sensors"]], ["binary_sensor.deur", "sensor.offline"])

    def test_scoped_light_and_scene_actions(self) -> None:
        self.assertEqual(
            api.validate_scoped_action(self.hass, self.profile, "light.plafond", "set_brightness", 75),
            ("light", "turn_on", {"entity_id": "light.plafond", "brightness_pct": 75}),
        )
        # Kelvin clamped to per-entity bounds (2000..6500)
        self.assertEqual(
            api.validate_scoped_action(self.hass, self.profile, "light.plafond", "set_kelvin", 1500),
            ("light", "turn_on", {"entity_id": "light.plafond", "color_temp_kelvin": 2000}),
        )
        self.assertEqual(
            api.validate_scoped_action(self.hass, self.profile, "light.plafond", "set_rgb", None, [255, 100, 50]),
            ("light", "turn_on", {"entity_id": "light.plafond", "rgb_color": [255, 100, 50]}),
        )
        # Switch-only light rejects unsupported dim/color actions
        self.assertIsNone(
            api.validate_scoped_action(self.hass, self.profile, "light.override", "set_brightness", 50)
        )
        self.assertIsNone(
            api.validate_scoped_action(self.hass, self.profile, "light.override", "set_rgb", None, [255, 0, 0])
        )
        # Scene activation in room allowed
        self.assertEqual(
            api.validate_scoped_action(self.hass, self.profile, "scene.filmavond", "turn_on"),
            ("scene", "turn_on", {"entity_id": "scene.filmavond"}),
        )
        # Foreign area light still rejected
        self.assertIsNone(
            api.validate_scoped_action(self.hass, self.profile, "light.keuken", "toggle")
        )

    def test_energy_projection_and_favorite_toggle(self) -> None:
        self.hass.entity_registry.entities["sensor.p1_power"] = FakeEntityEntry("sensor.p1_power")
        self.hass.entity_registry.entities["sensor.pv_power"] = FakeEntityEntry("sensor.pv_power")
        self.hass.entity_registry.entities["sensor.plug_1"] = FakeEntityEntry("sensor.plug_1")
        self.hass.entity_registry.entities["sensor.plug_2"] = FakeEntityEntry("sensor.plug_2")
        self.hass.entity_registry.entities["sensor.plug_3"] = FakeEntityEntry("sensor.plug_3")
        self.hass.states.entities["sensor.p1_power"] = FakeState(
            "sensor.p1_power", "592.0", "P1 Net", {"unit_of_measurement": "W"}
        )
        self.hass.states.entities["sensor.pv_power"] = FakeState(
            "sensor.pv_power", "120.0", "Zon", {"unit_of_measurement": "W"}
        )
        self.hass.states.entities["sensor.plug_1"] = FakeState(
            "sensor.plug_1", "86", "Koelkast", {"unit_of_measurement": "W"}
        )
        self.hass.states.entities["sensor.plug_2"] = FakeState(
            "sensor.plug_2", "140", "Vaatwasser", {"unit_of_measurement": "W"}
        )
        self.hass.states.entities["sensor.plug_3"] = FakeState(
            "sensor.plug_3", "55", "TV", {"unit_of_measurement": "W"}
        )
        profile = {
            **self.profile,
            "energy": {
                "layout": "grid_3",
                "circles": ["sensor.p1_power", "sensor.pv_power"],
                "stats": [],
                "devices": ["sensor.plug_1", "sensor.plug_2", "sensor.plug_3"],
                "favorites": ["sensor.plug_1", "sensor.plug_2"],
                "grid_power": "sensor.p1_power",
                "solar_power": "sensor.pv_power",
            },
        }
        dash = api.build_dashboard(self.hass, profile)
        energy = dash["energy"]
        self.assertEqual(energy["layout"], "grid_3")
        self.assertEqual([c["id"] for c in energy["circles"]], ["sensor.p1_power", "sensor.pv_power"])
        self.assertEqual(energy["flow"]["grid_w"], 592.0)
        self.assertEqual(energy["flow"]["solar_w"], 120.0)
        self.assertEqual(energy["flow"]["home_w"], 712.0)
        self.assertEqual([d["favorite"] for d in energy["devices"]], [True, True, False])

        # Toggling plug_3 replaces oldest favorite (plug_1 -> [plug_2, plug_3]).
        updated = api.toggle_energy_favorite(profile, "sensor.plug_3")
        self.assertIsNotNone(updated)
        self.assertEqual(updated["energy"]["favorites"], ["sensor.plug_2", "sensor.plug_3"])
        # Toggling plug_2 removes it -> [plug_3].
        updated2 = api.toggle_energy_favorite(updated, "sensor.plug_2")
        self.assertEqual(updated2["energy"]["favorites"], ["sensor.plug_3"])
        # Unknown sensor must be rejected.
        self.assertIsNone(api.toggle_energy_favorite(profile, "sensor.unknown"))

    def test_async_energy_dashboard_and_recorder_statistics(self) -> None:
        """Verify HA Energy auto-discovery, today circle deltas, low-carbon math, and periods."""
        # Register cumulative + live sensors (no hardcoded IDs in integration).
        for eid in (
            "sensor.grid_import",
            "sensor.grid_export",
            "sensor.grid_cost",
            "sensor.grid_comp",
            "sensor.solar_yield",
            "sensor.gas_total",
            "sensor.gas_cost",
            "sensor.water_total",
            "sensor.p1_live_w",
            "sensor.heater_live_w",
            "sensor.device_a_kwh",
            "sensor.grid_fossil_fuel_percentage",
        ):
            self.hass.entity_registry.entities[eid] = FakeEntityEntry(eid)

        self.hass.states.entities["sensor.grid_import"] = FakeState(
            "sensor.grid_import", "33389.18", "Net totaal",
            {"unit_of_measurement": "kWh", "state_class": "total_increasing"},
        )
        self.hass.states.entities["sensor.grid_export"] = FakeState(
            "sensor.grid_export", "4200.0", "Teruglevering totaal",
            {"unit_of_measurement": "kWh", "state_class": "total_increasing"},
        )
        self.hass.states.entities["sensor.solar_yield"] = FakeState(
            "sensor.solar_yield", "unavailable", "Zon totaal",
            {"unit_of_measurement": "kWh", "state_class": "total_increasing"},
        )
        self.hass.states.entities["sensor.gas_total"] = FakeState(
            "sensor.gas_total", "10866.19", "Gas",
            {"unit_of_measurement": "m³", "state_class": "total_increasing"},
        )
        self.hass.states.entities["sensor.water_total"] = FakeState(
            "sensor.water_total", "unavailable", "Water",
            {"unit_of_measurement": "m³", "state_class": "total_increasing"},
        )
        self.hass.states.entities["sensor.p1_live_w"] = FakeState(
            "sensor.p1_live_w", "642", "Stroom",
            {"unit_of_measurement": "W", "state_class": "measurement"},
        )
        self.hass.states.entities["sensor.heater_live_w"] = FakeState(
            "sensor.heater_live_w", "1450", "Verwarmer",
            {"unit_of_measurement": "W", "state_class": "measurement"},
        )
        self.hass.states.entities["sensor.device_a_kwh"] = FakeState(
            "sensor.device_a_kwh", "995.4", "Warmtepomp",
            {"unit_of_measurement": "kWh", "state_class": "total_increasing"},
        )
        self.hass.states.entities["sensor.grid_fossil_fuel_percentage"] = FakeState(
            "sensor.grid_fossil_fuel_percentage", "40.0", "Fossiel %",
            {"unit_of_measurement": "%", "state_class": "measurement"},
        )

        # Stub HA Energy Manager + Recorder Statistics modules.
        energy_mod = types.ModuleType("homeassistant.components.energy")
        energy_data = types.ModuleType("homeassistant.components.energy.data")

        class _FakeManager:
            data = {
                "energy_sources": [
                    {
                        "type": "grid",
                        "stat_energy_from": "sensor.grid_import",
                        "stat_energy_to": "sensor.grid_export",
                        "stat_cost": "sensor.grid_cost",
                        "stat_compensation": "sensor.grid_comp",
                    },
                    {"type": "solar", "stat_energy_from": "sensor.solar_yield"},
                    {"type": "gas", "stat_energy_from": "sensor.gas_total", "stat_cost": "sensor.gas_cost"},
                ],
                "device_consumption": [{"stat_consumption": "sensor.device_a_kwh"}],
            }

        async def _fake_get_manager(_hass):
            return _FakeManager()

        energy_data.async_get_manager = _fake_get_manager

        recorder_mod = types.ModuleType("homeassistant.components.recorder")
        recorder_stats = types.ModuleType("homeassistant.components.recorder.statistics")
        calls = []

        class _FakeRecorder:
            async def async_add_executor_job(self, func, *args):
                return func(*args)

        def _fake_stats(_hass, start_utc, end_utc, stat_ids, stat_period, _units, _types):
            calls.append((stat_period, int(start_utc.timestamp())))
            sample = {
                "sensor.grid_import": [
                    {"start": 1000, "change": 6.0},
                    {"start": 2000, "change": 5.6},
                ],
                "sensor.grid_export": [{"start": 1000, "change": 1.0}],
                "sensor.solar_yield": [{"start": 1000, "change": 3.0}],
                "sensor.gas_total": [{"start": 1000, "change": 0.594}],
                "sensor.grid_cost": [{"start": 1000, "change": 3.10}],
                "sensor.gas_cost": [{"start": 1000, "change": 0.85}],
                "sensor.grid_comp": [{"start": 1000, "change": 0.25}],
                "sensor.device_a_kwh": [{"start": 1000, "change": 4.2}],
                "sensor.grid_fossil_fuel_percentage": [
                    {"start": 1000, "mean": 30.0},  # 70% low-carbon -> 4.2 kWh
                    {"start": 2000, "mean": 40.0},  # 60% low-carbon -> 3.36 kWh -> total 7.56 kWh
                ],
            }
            return {k: v for k, v in sample.items() if k in stat_ids}

        recorder_mod.get_instance = lambda _hass: _FakeRecorder()
        recorder_stats.statistics_during_period = _fake_stats

        sys.modules["homeassistant.components.energy"] = energy_mod
        sys.modules["homeassistant.components.energy.data"] = energy_data
        sys.modules["homeassistant.components.recorder"] = recorder_mod
        sys.modules["homeassistant.components.recorder.statistics"] = recorder_stats
        try:
            profile = {
                **self.profile,
                "energy": {
                    "layout": "grid_2",
                    "circles": [
                        "sensor.gas_total",
                        "sensor.p1_live_w",
                        "sensor.heater_live_w",
                        "sensor.water_total",
                    ],
                    "grid_power": "sensor.p1_live_w",
                },
            }
            cache: dict = {}
            now = datetime(2026, 12, 16, 16, 30, tzinfo=timezone.utc)
            dash = asyncio.run(
                api.async_build_dashboard(self.hass, profile, period="day", stat_cache=cache, now_local=now)
            )
            energy = dash["energy"]
            circles = {c["id"]: c for c in energy["circles"]}
            # Cumulative gas shows today's delta instead of lifetime 10866.19 m³
            self.assertEqual(circles["sensor.gas_total"]["state"], "0.59")
            self.assertEqual(circles["sensor.gas_total"]["scope"], "day")
            # Live power stays live
            self.assertEqual(circles["sensor.p1_live_w"]["state"], "642")
            self.assertEqual(circles["sensor.p1_live_w"]["scope"], "live")
            self.assertEqual(circles["sensor.heater_live_w"]["state"], "1450")
            # Unavailable water sensor with no stats stays None
            self.assertIsNone(circles["sensor.water_total"]["state"])

            # HA Energy device_consumption + auto-discovered power/gas/water meters
            dev_ids = [d["id"] for d in energy["devices"]]
            self.assertIn("sensor.device_a_kwh", dev_ids)
            self.assertIn("sensor.p1_live_w", dev_ids)
            self.assertIn("sensor.heater_live_w", dev_ids)
            dev_a = next(d for d in energy["devices"] if d["id"] == "sensor.device_a_kwh")
            self.assertEqual(dev_a["state"], "4.20")
            self.assertTrue(dev_a["favorite"])

            # Flow diagram numbers match HA Energy Dashboard
            flow = energy["flow"]
            self.assertEqual(flow["period"], "day")
            self.assertEqual(flow["grid_kwh"], 11.6)
            self.assertEqual(flow["return_kwh"], 1.0)
            self.assertEqual(flow["solar_kwh"], 3.0)
            self.assertEqual(flow["solar_to_grid_kwh"], 1.0)
            self.assertEqual(flow["solar_to_home_kwh"], 2.0)
            self.assertEqual(flow["home_kwh"], 13.6)
            self.assertEqual(flow["low_carbon_kwh"], 7.56)
            self.assertEqual(flow["gas_m3"], 0.59)
            self.assertEqual(flow["cost_eur"], 3.7)

            # Second poll hits 30s TTL cache (no extra recorder query)
            call_count_before = len(calls)
            asyncio.run(
                api.async_build_dashboard(self.hass, profile, period="day", stat_cache=cache, now_local=now)
            )
            self.assertEqual(len(calls), call_count_before)

            # Switching to month uses 'day' granularity
            dash_month = asyncio.run(
                api.async_build_dashboard(self.hass, profile, period="month", stat_cache=cache, now_local=now)
            )
            self.assertEqual(dash_month["energy"]["flow"]["period"], "month")
            self.assertIn("day", [c[0] for c in calls])

            # Empty circles auto-populate HomeWizard-style circles including live power from same P1 device
            self.hass.entity_registry.entities["sensor.grid_import"].device_id = "dev_p1"
            self.hass.entity_registry.entities["sensor.p1_live_w"].device_id = "dev_p1"
            self.hass.states.entities["sensor.p1_live_w"].attributes["device_class"] = "power"
            profile_auto = {**self.profile, "energy": {}}
            dash_auto = asyncio.run(
                api.async_build_dashboard(self.hass, profile_auto, period="day", stat_cache=cache, now_local=now)
            )
            auto_circles = dash_auto["energy"]["circles"]
            self.assertEqual(len(auto_circles), 4)
            self.assertEqual(auto_circles[0]["state"], "642")
            self.assertEqual(auto_circles[0]["unit"], "W")
            self.assertEqual(auto_circles[0]["scope"], "live")
        finally:
            for mod_name in (
                "homeassistant.components.energy",
                "homeassistant.components.energy.data",
                "homeassistant.components.recorder",
                "homeassistant.components.recorder.statistics",
            ):
                sys.modules.pop(mod_name, None)

    def test_media_summary_radio_favorites_and_multi_speaker_actions(self) -> None:
        """Verify lockscreen active media, speaker listing, Radio Browser favorites, and actions."""
        media_mod = sys.modules["hcc_test_pkg.media"]
        self.hass.entity_registry.entities["media_player.soundbar"] = FakeEntityEntry("media_player.soundbar")
        self.hass.states.entities["media_player.soundbar"] = FakeState(
            "media_player.soundbar", "idle", "Soundbar", {"volume_level": 0.3}
        )
        dash = api.build_dashboard(self.hass, self.profile)
        media = dash["media"]
        self.assertEqual(media["default_player"], "media_player.nest")
        self.assertIsNotNone(media["active_player"])
        self.assertEqual(media["active_player"]["id"], "media_player.nest")
        self.assertEqual([p["id"] for p in media["players"]], ["media_player.nest", "media_player.soundbar"])

        # Actions allowed on any enabled media_player (including mute, stop, next)
        self.assertEqual(
            api.validate_scoped_action(self.hass, self.profile, "media_player.soundbar", "volume_mute", 1),
            ("media_player", "volume_mute", {"entity_id": "media_player.soundbar", "is_volume_muted": True}),
        )
        self.assertEqual(
            api.validate_scoped_action(self.hass, self.profile, "media_player.soundbar", "media_stop"),
            ("media_player", "media_stop", {"entity_id": "media_player.soundbar"}),
        )

        # Radio favorites toggle + server-side pagination + logo only on favorites
        radio_cache = {
            "radio:NL": (
                9999999999.0,
                [
                    {
                        "id": f"media-source://radio_browser/{n}",
                        "name": f"NL Zender {n}",
                        "type": "music",
                        "thumb": f"https://example.com/logo{n}.png",
                    }
                    for n in range(1, 26)
                ],
            )
        }
        art_urls_rad: dict[str, str] = {}
        page2 = asyncio.run(
            media_mod.async_get_media_catalog(
                self.hass,
                self.hass.entity_registry,
                self.profile,
                "radio",
                "all",
                radio_cache,
                country="NL",
                art_urls=art_urls_rad,
                page=2,
                page_size=10,
            )
        )
        self.assertEqual(page2["page"], 2)
        self.assertEqual(page2["total_pages"], 3)
        self.assertEqual(page2["total_items"], 25)
        self.assertEqual(len(page2["items"]), 10)
        # Full country list intentionally omits logos
        self.assertNotIn("art", page2["items"][0])

        # Search across all country stations via ?q=
        searched = asyncio.run(
            media_mod.async_get_media_catalog(
                self.hass,
                self.hass.entity_registry,
                self.profile,
                "radio",
                "all",
                radio_cache,
                country="NL",
                query="zender 2",
                page=1,
                page_size=10,
            )
        )
        # Matches "NL Zender 2" and "NL Zender 20..25" -> 7 matches
        self.assertEqual(searched["total_items"], 7)
        self.assertEqual(searched["query"], "zender 2")

        # Starring a station looks up its logo from radio_cache and serves art in favorites
        found_thumb = media_mod.lookup_cached_radio_thumb(radio_cache, "media-source://radio_browser/1")
        self.assertEqual(found_thumb, "https://example.com/logo1.png")
        updated = media_mod.toggle_radio_favorite(
            self.profile, "media-source://radio_browser/1", "NL Zender 1", "music", art_ref=found_thumb
        )
        self.assertEqual(len(updated["radio_favorites"]), 1)
        cat = asyncio.run(
            media_mod.async_get_media_catalog(
                self.hass,
                self.hass.entity_registry,
                updated,
                "radio",
                "favorites",
                radio_cache,
                art_urls=art_urls_rad,
            )
        )
        self.assertEqual(len(cat["items"]), 1)
        self.assertEqual(cat["items"][0]["name"], "NL Zender 1")
        self.assertTrue(cat["items"][0]["favorite"])
        self.assertIn("art", cat["items"][0])

        # Toggling again removes favorite
        removed = media_mod.toggle_radio_favorite(updated, "media-source://radio_browser/1")
        self.assertEqual(removed["radio_favorites"], [])

        # Spotify URI normalization + Spotify Connect select_source & art key registration
        self.assertEqual(
            media_mod._normalize_spotify_uri("spotify://entry123/spotify:playlist:abc123"),
            "spotify:playlist:abc123",
        )
        art_urls: dict[str, str] = {}
        key = media_mod.register_art(art_urls, "https://example.com/cover.jpg")
        self.assertIsNotNone(key)
        self.assertEqual(art_urls[key], "https://example.com/cover.jpg")

        # Verify Spotify Connect playback selects source and calls play_media with clean URI
        self.hass.entity_registry.entities["media_player.spotify_user"] = FakeEntityEntry("media_player.spotify_user")
        self.hass.states.entities["media_player.spotify_user"] = FakeState(
            "media_player.spotify_user", "idle", "Spotify", {"source_list": ["Soundbar", "Laptop"]}
        )
        service_calls = []

        class _FakeServices:
            def has_service(self, _d, _s):
                return False

            async def async_call(self, domain, service, data, blocking=False):
                service_calls.append((domain, service, data))

        self.hass.services = _FakeServices()
        ok, err = asyncio.run(
            media_mod.async_play_media(
                self.hass,
                self.hass.entity_registry,
                "media_player.soundbar",
                "spotify://entry123/spotify:playlist:xyz",
                "playlist",
            )
        )
        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual(service_calls[0], ("media_player", "select_source", {"entity_id": "media_player.spotify_user", "source": "Soundbar"}))
        self.assertEqual(
            service_calls[1],
            ("media_player", "play_media", {"entity_id": "media_player.spotify_user", "media_content_id": "spotify:playlist:xyz", "media_content_type": "playlist"}),
        )

        # Verify Spotcast v6 plays Spotify onto a Google Cast speaker not in Spotify Connect source_list
        self.hass.entity_registry.entities["media_player.cast_living"] = FakeEntityEntry("media_player.cast_living")
        self.hass.states.entities["media_player.cast_living"] = FakeState(
            "media_player.cast_living", "off", "Chromecast Woonkamer", {}
        )
        cast_calls = []

        class _FakeSpotcastServices:
            def has_service(self, domain, service):
                return (domain, service) == ("spotcast", "play_media")

            async def async_call(self, domain, service, data, blocking=False):
                cast_calls.append((domain, service, data))

        self.hass.services = _FakeSpotcastServices()
        ok2, err2 = asyncio.run(
            media_mod.async_play_media(
                self.hass,
                self.hass.entity_registry,
                "media_player.cast_living",
                "spotify://entry123/spotify:playlist:cast123",
                "playlist",
            )
        )
        self.assertTrue(ok2)
        self.assertIsNone(err2)
        self.assertEqual(
            cast_calls,
            [
                (
                    "spotcast",
                    "play_media",
                    {
                        "media_player": {"entity_id": "media_player.cast_living"},
                        "spotify_uri": "spotify:playlist:cast123",
                    },
                )
            ],
        )

    def test_homewizard_hero_export_solar_rings_and_admin_config(self) -> None:
        """Verify hero export color switch, optional solar ring, 5 rings with goals, and admin sanitization."""
        admin_mod = sys.modules["hcc_test_pkg.admin"]
        self.hass.entity_registry.entities["sensor.p1_net"] = FakeEntityEntry("sensor.p1_net")
        self.hass.entity_registry.entities["sensor.solar_inv"] = FakeEntityEntry("sensor.solar_inv")
        self.hass.entity_registry.entities["sensor.water_l"] = FakeEntityEntry("sensor.water_l")
        self.hass.entity_registry.entities["sensor.gas_m3"] = FakeEntityEntry("sensor.gas_m3")
        self.hass.entity_registry.entities["sensor.cost_eur"] = FakeEntityEntry("sensor.cost_eur")

        # Exporting -1250 W on grid, generating 2.1 kW on inverter
        self.hass.states.entities["sensor.p1_net"] = FakeState(
            "sensor.p1_net", "-1250", "P1 Net", {"unit_of_measurement": "W"}
        )
        self.hass.states.entities["sensor.solar_inv"] = FakeState(
            "sensor.solar_inv", "2.1", "Omvormer", {"unit_of_measurement": "kW"}
        )
        self.hass.states.entities["sensor.water_l"] = FakeState(
            "sensor.water_l", "315", "Watermeter", {"unit_of_measurement": "L"}
        )
        self.hass.states.entities["sensor.gas_m3"] = FakeState(
            "sensor.gas_m3", "8.4", "Gasmeter", {"unit_of_measurement": "m³"}
        )
        self.hass.states.entities["sensor.cost_eur"] = FakeState(
            "sensor.cost_eur", "12.67", "Kosten", {"unit_of_measurement": "€"}
        )

        # Validate admin save preserves token_hash and normalizes all fields
        existing = {**self.profile, "token_hash": "super-secret-hash"}
        saved, err = admin_mod.validate_admin_profile_payload(
            self.hass,
            {
                "name": "Woonkamer paneel",
                "area": "living",
                "media_player": "media_player.nest",
                "widgets": ["sensor.temp"],
                "display": {"rotation": 90, "brightness": 85, "idle_timeout_s": 120},
                "energy": {
                    "layout": "hero_center",
                    "hero": {
                        "entity_id": "sensor.p1_net",
                        "goal": 5000,
                        "import_color": "#a855f7",
                        "export_color": "#22c55e",
                    },
                    "solar": {
                        "enabled": True,
                        "entity_id": "sensor.solar_inv",
                        "goal": 3000,
                        "color": "#f59e0b",
                    },
                    "rings": [
                        {"entity_id": "sensor.water_l", "label": "Water", "goal": 500, "color": "#38bdf8"},
                        {"entity_id": "sensor.gas_m3", "label": "Gas", "goal": 10, "color": "#f43f5e"},
                    ],
                    "bars": [
                        {"entity_id": "sensor.cost_eur", "label": "Kosten", "goal": 20, "color": "#e2e8f0"},
                    ],
                },
            },
            existing=existing,
        )
        self.assertIsNone(err)
        self.assertEqual(saved["token_hash"], "super-secret-hash")
        self.assertEqual(saved["display"], {"rotation": 90, "brightness": 85, "idle_timeout_s": 120, "timezone": "Europe/Amsterdam"})

        dash = api.build_dashboard(self.hass, saved)
        self.assertEqual(dash["display"], {"rotation": 90, "brightness": 85, "idle_timeout_s": 120, "timezone": "Europe/Amsterdam"})
        energy = dash["energy"]
        self.assertEqual(energy["layout"], "hero_center")
        # Hero turns green on export (-1250 W / 5000 W = 25%)
        self.assertTrue(energy["hero"]["exporting"])
        self.assertEqual(energy["hero"]["state"], "1250")
        self.assertEqual(energy["hero"]["color"], "#22C55E")
        self.assertEqual(energy["hero"]["progress"], 25)
        # Solar kW auto-converted to W (2.1 kW = 2100 W / 3000 W = 70%)
        self.assertTrue(energy["solar_ring"]["enabled"])
        self.assertEqual(energy["solar_ring"]["state"], "2100")
        self.assertEqual(energy["solar_ring"]["unit"], "W")
        self.assertEqual(energy["solar_ring"]["progress"], 70)
        # Secondary rings & bars compute progress vs goals
        self.assertEqual(len(energy["rings"]), 2)
        self.assertEqual(energy["rings"][0]["progress"], 63)  # 315 / 500
        self.assertEqual(energy["rings"][1]["progress"], 84)  # 8.4 / 10
        self.assertEqual(len(energy["bars"]), 1)
        self.assertEqual(energy["bars"][0]["progress"], 63)

        # Display-originated settings sync validation
        synced = api.update_display_settings(saved, {"rotation": 270, "brightness": 60})
        self.assertEqual(synced["display"], {"rotation": 270, "brightness": 60, "idle_timeout_s": 120, "timezone": "Europe/Amsterdam"})
        self.assertIsNone(api.update_display_settings(saved, {"rotation": 45}))

        # Admin config payload must never leak token_hash
        class _FakeBridge:
            profiles = {"p1": saved}
            last_seen = {}
            stat_cache = {}

        cfg = asyncio.run(admin_mod.async_build_admin_config(self.hass, _FakeBridge()))
        self.assertEqual(len(cfg["profiles"]), 1)
        self.assertTrue(cfg["profiles"][0]["paired"])
        self.assertNotIn("token_hash", cfg["profiles"][0])

    def test_ota_semver_verification_and_directives(self) -> None:
        """Verify OTA semver checks, ESP32 magic/SHA-256 validation, and auto-completion."""
        ota_mod = sys.modules["hcc_test_pkg.ota"]
        self.assertTrue(ota_mod.is_newer_version("v0.2.1", "v0.2.0"))
        self.assertFalse(ota_mod.is_newer_version("v0.2.0", "v0.2.0-dirty"))
        self.assertEqual(
            ota_mod.extract_sha256_text("a" * 64 + "  home_control.bin\n"),
            "a" * 64,
        )

        # Reject invalid magic byte
        sha, err = ota_mod.validate_esp_firmware(b"\x00" * 70000)
        self.assertIsNone(sha)
        self.assertIn("0xE9", err)

        # Valid magic byte + SHA-256 check
        good_blob = bytes([0xE9]) + b"\x11" * 70000
        sha_ok, err_ok = ota_mod.validate_esp_firmware(good_blob)
        self.assertIsNone(err_ok)
        self.assertEqual(len(sha_ok), 64)
        _, err_bad_sha = ota_mod.validate_esp_firmware(good_blob, expected_sha256="0" * 64)
        self.assertIsNotNone(err_bad_sha)

        # Queued OTA directive + auto-complete once display reports target version
        class _FakeOtaBridge:
            ota_binaries = {sha_ok: {"version": "v0.2.1", "sha256": sha_ok, "size": len(good_blob), "blob": good_blob}}
            pending_ota = {}

        b = _FakeOtaBridge()
        ota_mod.queue_ota_for_profile(b, "p1", b.ota_binaries[sha_ok])
        directive = ota_mod.build_display_ota_directive(b, "p1", "v0.2.0")
        self.assertIsNotNone(directive)
        self.assertEqual(directive["version"], "v0.2.1")
        self.assertEqual(directive["sha256"], sha_ok)

        # Once display boots into v0.2.1, directive clears and job marks done
        done_dir = ota_mod.build_display_ota_directive(b, "p1", "v0.2.1")
        self.assertIsNone(done_dir)
        self.assertEqual(b.pending_ota["p1"]["status"], "done")

        # Availability summary for display's Meer page
        b.ota_release_cache = {"ok": True, "version": "v0.2.1", "has_binary": True}
        self.assertEqual(ota_mod.build_ota_available(b, "v0.2.0"), {"latest": "v0.2.1", "has_update": True})
        self.assertEqual(ota_mod.build_ota_available(b, "v0.2.1"), {"latest": "v0.2.1", "has_update": False})

    def test_floors_rooms_and_room_scoped_controls(self) -> None:
        """Verify HA Floor/Area grouping, live room summaries, room detail projection, and area-scoped actions."""
        floor_mod = types.ModuleType("homeassistant.helpers.floor_registry")
        floors = {
            "f_ground": FakeFloor("f_ground", "Begane grond", 0),
            "f_first": FakeFloor("f_first", "Eerste verdieping", 1),
        }
        floor_reg = FakeRegistry(floors)
        floor_mod.async_get = lambda _hass: floor_reg
        sys.modules["homeassistant.helpers.floor_registry"] = floor_mod
        try:
            self.hass.area_registry.entities["living"].floor_id = "f_ground"
            self.hass.area_registry.entities["kitchen"].floor_id = "f_ground"
            self.hass.area_registry.entities["bedroom"] = FakeArea("bedroom", "Slaapkamer", "f_first")
            self.hass.area_registry.entities["garden"] = FakeArea("garden", "Tuin", None)
            self.hass.states.entities["sensor.temp"].attributes["device_class"] = "temperature"
            self.hass.states.entities["sensor.hum"].attributes["device_class"] = "humidity"

            listing = api.build_floors_and_rooms(self.hass)
            names = [f["name"] for f in listing["floors"]]
            self.assertEqual(names, ["Begane grond", "Eerste verdieping", "Overig"])
            ground = listing["floors"][0]
            self.assertEqual(ground["level"], 0)
            self.assertEqual(ground["lights_on"], 1)  # light.plafond is on
            living_sum = next(r for r in ground["rooms"] if r["id"] == "living")
            self.assertEqual(living_sum["temp"], "21.5 °C")
            self.assertEqual(living_sum["humidity"], "48 %")
            self.assertEqual(living_sum["lights_on"], 1)

            # Room detail mirrors Home layout (auto widgets + media + scenes + lights + switches + devices)
            detail = api.build_room_detail(self.hass, "living")
            self.assertIsNotNone(detail)
            self.assertEqual(detail["area"], "Woonkamer")
            self.assertEqual(detail["media_player"]["id"], "media_player.nest")
            self.assertEqual([w["id"] for w in detail["widgets"]], ["sensor.temp", "sensor.hum"])
            self.assertEqual([l["id"] for l in detail["lights"]], ["light.override", "light.plafond"])

            # Action targeting another room (kitchen) succeeds when target_area="kitchen" is explicit
            self.assertEqual(
                api.validate_scoped_action(
                    self.hass, self.profile, "light.keuken", "toggle", target_area="kitchen"
                ),
                ("light", "toggle", {"entity_id": "light.keuken"}),
            )
            # Still rejected if entity is NOT in the specified target_area
            self.assertIsNone(
                api.validate_scoped_action(
                    self.hass, self.profile, "light.plafond", "toggle", target_area="kitchen"
                )
            )
        finally:
            sys.modules.pop("homeassistant.helpers.floor_registry", None)

    def test_bundled_features_ambient_security_cameras_and_assist(self) -> None:
        """Verify Weather/Clock/Agenda, Security/Alarm PIN actions, Cameras, and Assist conversation proxy."""
        feat = sys.modules["hcc_test_pkg.features"]

        # Clock & Dutch date
        clk = feat.format_dutch_clock(datetime(2026, 12, 18, 15, 45, tzinfo=timezone.utc))
        self.assertEqual(clk["time"], "15:45")
        self.assertEqual(clk["date"], "vrijdag 18 december")

        # Weather auto-discovery + Dutch translation
        self.hass.entity_registry.entities["weather.home"] = FakeEntityEntry("weather.home")
        self.hass.states.entities["weather.home"] = FakeState(
            "weather.home", "partlycloudy", "Thuis", {"temperature": 8.4, "temperature_unit": "°C", "humidity": 76}
        )
        w = feat.build_weather_summary(self.hass, self.profile)
        self.assertEqual(w["condition_nl"], "Half bewolkt")
        self.assertEqual(w["temp"], 8.4)

        # Agenda selection reserves a slot for earliest upcoming timed event
        picked = feat.select_ambient_agenda(
            [
                {"summary": "Hele dag 1", "all_day": True, "start": ""},
                {"summary": "Hele dag 2", "all_day": True, "start": ""},
                {"summary": "Hele dag 3", "all_day": True, "start": ""},
                {"summary": "Tandarts", "all_day": False, "start": "16:30"},
            ],
            max_events=3,
        )
        self.assertEqual([e["summary"] for e in picked], ["Hele dag 1", "Hele dag 2", "Tandarts"])

        # Security panel + open door sensor + allowlisted alarm action with PIN
        self.hass.entity_registry.entities["alarm_control_panel.home"] = FakeEntityEntry("alarm_control_panel.home")
        self.hass.states.entities["alarm_control_panel.home"] = FakeState(
            "alarm_control_panel.home",
            "disarmed",
            "Huisalarm",
            {"supported_features": 7, "code_format": "number", "code_arm_required": True},
        )
        self.hass.states.entities["binary_sensor.deur"] = FakeState(
            "binary_sensor.deur", "on", "Voordeur", {"device_class": "door"}
        )
        sec = feat.build_security_status(self.hass, self.profile)
        self.assertEqual(sec["panel"]["state"], "disarmed")
        self.assertEqual(sec["panel"]["modes"], ["armed_home", "armed_away", "armed_night"])
        self.assertEqual(sec["open_count"], 1)
        self.assertEqual(
            feat.validate_alarm_action(self.hass, self.profile, "alarm_control_panel.home", "alarm_arm_night", "1234"),
            ("alarm_control_panel", "alarm_arm_night", {"entity_id": "alarm_control_panel.home", "code": "1234"}),
        )
        self.assertIsNone(
            feat.validate_alarm_action(self.hass, self.profile, "alarm_control_panel.other", "alarm_disarm", "1234")
        )

        # Cameras auto-discovery
        self.hass.entity_registry.entities["camera.voordeur"] = FakeEntityEntry("camera.voordeur")
        self.hass.states.entities["camera.voordeur"] = FakeState("camera.voordeur", "idle", "Voordeur")
        cams = feat.build_cameras_list(self.hass, self.profile)
        self.assertEqual([c["id"] for c in cams], ["camera.voordeur"])

        # Assist conversation.process proxy
        class _FakeAssistServices:
            def has_service(self, domain, service):
                return (domain, service) == ("conversation", "process")

            async def async_call(self, domain, service, data, blocking=False, return_response=False):
                return {"response": {"response_type": "action_done", "speech": {"plain": {"speech": "Alle lampen zijn uit."}}}}

        self.hass.services = _FakeAssistServices()
        res = asyncio.run(feat.async_run_assist(self.hass, self.profile, "Zet alle lampen uit"))
        self.assertTrue(res["ok"])
        self.assertEqual(res["reply"], "Alle lampen zijn uit.")

    def test_alarm_user_pins_one_time_temporary_and_room_categories(self) -> None:
        """Verify mandatory 6-10 digit PINs, one-time disarm+rearm cycle, temp range, and room categorization."""
        feat = sys.modules["hcc_test_pkg.features"]

        # Reject < 6 or > 10 digit or non-numeric PINs
        self.assertIsNone(feat.create_alarm_user("Te kort", "12345")[0])
        self.assertIsNone(feat.create_alarm_user("Te lang", "12345678901")[0])
        self.assertIsNone(feat.create_alarm_user("Letters", "123abc")[0])

        # Permanent user
        u_perm, err = feat.create_alarm_user("Ronald", "123456", "permanent")
        self.assertIsNone(err)
        self.assertNotIn("pin_hash", feat.sanitize_alarm_users([u_perm])[0])

        # One-time user: disarm -> allowed (disarmed), re-arm -> allowed (used), next disarm -> rejected
        u_once, err = feat.create_alarm_user("Gast", "654321", "once")
        self.assertIsNone(err)
        m1, users_after1, e1 = feat.verify_and_consume_alarm_pin([u_once], "654321", "alarm_disarm")
        self.assertIsNone(e1)
        self.assertEqual(users_after1[0]["once_stage"], "disarmed")
        m2, users_after2, e2 = feat.verify_and_consume_alarm_pin(users_after1, "654321", "alarm_arm_away")
        self.assertIsNone(e2)
        self.assertEqual(users_after2[0]["once_stage"], "used")
        m3, _, e3 = feat.verify_and_consume_alarm_pin(users_after2, "654321", "alarm_disarm")
        self.assertIsNone(m3)
        self.assertIsNotNone(e3)

        # Temporary user: time window enforced
        u_temp, err = feat.create_alarm_user(
            "Monteur", "11223344", "temporary", "2026-12-18T10:00:00+00:00", "2026-12-18T14:00:00+00:00"
        )
        self.assertIsNone(err)
        _, _, err_early = feat.verify_and_consume_alarm_pin(
            [u_temp], "11223344", "alarm_disarm", datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
        )
        self.assertIsNotNone(err_early)
        _, _, err_ok = feat.verify_and_consume_alarm_pin(
            [u_temp], "11223344", "alarm_disarm", datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        )
        self.assertIsNone(err_ok)
        _, _, err_late = feat.verify_and_consume_alarm_pin(
            [u_temp], "11223344", "alarm_disarm", datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
        )
        self.assertIsNotNone(err_late)

        # Room categorization: energy sensors, room media, outlets vs switches, sensors
        self.hass.entity_registry.entities["sensor.plug_w"] = FakeEntityEntry("sensor.plug_w", area_id="living")
        self.hass.states.entities["sensor.plug_w"] = FakeState(
            "sensor.plug_w", "42", "TV vermogen", {"device_class": "power", "unit_of_measurement": "W"}
        )
        self.hass.entity_registry.entities["switch.tv_plug"] = FakeEntityEntry("switch.tv_plug", area_id="living")
        self.hass.states.entities["switch.tv_plug"] = FakeState("switch.tv_plug", "on", "TV stekker", {"device_class": "outlet"})
        dash = api.build_dashboard(self.hass, self.profile)
        self.assertIn("sensor.plug_w", [x["id"] for x in dash["energy_sensors"]])
        self.assertIn("switch.tv_plug", [x["id"] for x in dash["outlets"]])


if __name__ == "__main__":
    unittest.main()
