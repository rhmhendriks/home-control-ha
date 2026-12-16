"""Unit tests for Home Control Center HA dashboard projection and scoped actions."""

from __future__ import annotations

from dataclasses import dataclass, field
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

    api_spec = importlib.util.spec_from_file_location("hcc_test_pkg.api", comp_dir / "api.py")
    api_mod = importlib.util.module_from_spec(api_spec)
    sys.modules["hcc_test_pkg.api"] = api_mod
    api_spec.loader.exec_module(api_mod)
    return api_mod


api = _load_api_module()


@dataclass
class FakeArea:
    id: str
    name: str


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

        # Available devices sorted before unavailable devices even if alphabetically later.
        self.assertEqual([d["id"] for d in result["devices"]], ["binary_sensor.deur", "sensor.offline"])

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


if __name__ == "__main__":
    unittest.main()
