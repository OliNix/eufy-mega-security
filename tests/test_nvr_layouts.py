"""Exercise the shipped NVR Layout camera, its storage, selects and client method against synthetic HA boundaries.

Trusted integration AST is loaded without a Home Assistant installation. These
fixtures own the entity registry, streams, storage and gateway answers, never a
gateway or an NVR. Nothing here qualifies a layout or a page on hardware.
"""
from __future__ import annotations

import ast
import asyncio
import json
from math import ceil
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).parents[1] / "custom_components/eufy_event_gateway"
CONST = {}
exec(compile(ast.Module(body=[n for n in ast.parse((ROOT / "const.py").read_text()).body
                              if isinstance(n, ast.Assign) and any(getattr(t, "id", "").startswith("NVR_LAYOUT") for t in n.targets)],
                        type_ignores=[]), str(ROOT / "const.py"), "exec"), CONST)


class GatewayError(Exception):
    """Represent the client's fixed failure boundary, with the status it may carry."""

    def __init__(self, message, *, status=None, code=None):
        super().__init__(message)
        self.status, self.code = status, code


class StationEntity:
    """Own only the coordinator binding the real station base entity provides."""

    def __init__(self, coordinator, serial):
        self.coordinator, self.serial = coordinator, serial

    @property
    def station(self):
        return self.coordinator.stations.get(self.serial, {})

    @property
    def available(self):
        return bool(self.station)


class Camera:
    """Own the stream options and stream the real Camera base provides."""

    def __init__(self):
        self.stream_options = {}
        self.stream = None

    async def async_create_stream(self):
        """Hand back the cached stream unchanged, or a new one from stream_source, as HA does."""
        if self.stream is None:
            source = await self.stream_source()
            if not source:
                return None
            self.stream = SimpleNamespace(source=source, outputs=dict, available=True,
                                          dynamic_stream_settings=SimpleNamespace(preload_stream=False))
        return self.stream


class RestoreEntity:
    """Stand in for HA's restore boundary with one optional saved value."""

    saved = None

    async def async_added_to_hass(self):
        self.removers = []

    async def async_get_last_extra_data(self):
        return None if self.saved is None else SimpleNamespace(as_dict=lambda: self.saved)

    def async_on_remove(self, remover):
        self.removers.append(remover)


class Extra:
    """Keep what the entity asks HA to save."""

    def __init__(self, value):
        self.value = value


class Registry:
    """Map entity ids to registry entries the way HA's entity registry does."""

    def __init__(self, entries):
        self.entries = entries

    def async_get(self, entity_id):
        return self.entries.get(entity_id)

    def async_get_entity_id(self, domain, platform, unique_id):
        return next((entity_id for entity_id, entry in self.entries.items()
                     if (entry.domain, entry.platform, entry.unique_id) == (domain, platform, unique_id)), None)


def entry(unique_id, platform="fixture", domain="camera"):
    return SimpleNamespace(unique_id=unique_id, platform=platform, domain=domain)


class Storage:
    """Stand in for HA's Store: one JSON record per key, on a shared synthetic disk, written on save."""

    def __init__(self, disk):
        self.disk = disk

    def __call__(self, hass, version, key):
        disk = self.disk

        class Store:
            async def async_load(self):
                value = disk.get(key)
                if isinstance(value, Exception):
                    raise value
                return None if value is None else json.loads(value)

            async def async_save(self, data):
                disk[key] = json.dumps(data)

            async def async_remove(self):
                disk.pop(key, None)
        Store.version = version
        return Store()


def layouts(disk=None):
    """Compile the real layout storage module against a synthetic disk."""
    tree = ast.parse((ROOT / "nvr_layouts.py").read_text())
    body = [n for n in tree.body if not isinstance(n, ast.Import)
            and not (isinstance(n, ast.ImportFrom) and n.module != "__future__")
            and not (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_LOGGER")]
    env = {**CONST, "DOMAIN": "fixture", "ceil": ceil, "Any": object, "HomeAssistant": object, "HomeAssistantError": GatewayError,
           "Store": Storage({} if disk is None else disk), "_LOGGER": SimpleNamespace(warning=lambda *args: None)}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(ROOT / "nvr_layouts.py"), "exec"), env)
    return env


def namespace(registry):
    """Compile the real Layout camera, its legacy restore check and the platform's discovery."""
    tree = ast.parse((ROOT / "camera.py").read_text())
    names = {"EufyGatewayLayoutCamera", "_legacy_layout_choice", "_layout_lens", "_end_viewers", "async_setup_entry", "_live_talkback_camera",
             "_shared_lens_profile", "_async_renew_nvr_view_source"}
    shared = layouts()

    def features(value=0):
        return value
    features.STREAM = 2
    env = {"EufyStationEntity": StationEntity, "Camera": Camera, "RestoreEntity": RestoreEntity, "RestoredExtraData": Extra,
           "CameraEntityFeature": features, "GatewayClientError": GatewayError, "HomeAssistantError": GatewayError,
           "CONF_USE_WALLCLOCK_AS_TIMESTAMPS": "wallclock", "Path": Path, "DOMAIN": "fixture", "asyncio": asyncio,
           **CONST, **{name: shared[name] for name in ("empty_layout_choice", "layout_choice", "layout_pages")},
           "callback": lambda fn: fn, "Any": object,
           "er": SimpleNamespace(async_get=lambda hass: registry), "_LOGGER": SimpleNamespace(debug=lambda *args: None),
           "async_track_time_interval": lambda *args: (lambda: None), "STREAM_SOURCE_REFRESH_INTERVAL": None,
           "STREAM_URL_RENEWAL_TIMEOUT": 10}
    exec(compile(ast.Module(body=[n for n in tree.body if getattr(n, "name", None) in names], type_ignores=[]),
                 str(ROOT / "camera.py"), "exec"), env)
    return env


def answer(layout="stacked_2", cells=(("cam1", None, 1), ("s4", "movable", 2)), page=1, pages=1, url="http://gateway/api/stations/nvr/live-layout-native.annexb?layout=x"):
    """A gateway answer for one page: these cameras in their squares, the page's other cells blank."""
    sizes = {"single": (1920, 1080, 1, 1), "stacked_2": (1920, 2160, 2, 1), "grid_2x2": (3840, 2160, 2, 2), "grid_3x3": (3840, 2160, 3, 3)}
    width, height, rows, columns = sizes[layout]
    per = rows * columns
    placed = [((square - 1) % per, camera, lens, square) for camera, lens, square in cells]
    return {"url": url, "layout": layout, "width": width, "height": height, "rows": rows, "columns": columns,
            "page": page, "pages": pages, "blanks": [index for index in range(per) if index not in {cell[0] for cell in placed}],
            "cells": [{"camera": camera, "lens": lens, "square": square, "row": index // columns, "column": index % columns,
                       "x": 0, "y": index * 1080, "width": 1920, "height": 1080}
                      for index, camera, lens, square in placed]}


def stream(outputs=None):
    """A Home Assistant stream that keeps what the camera does to it; removing its last output stops it, as HA's does."""
    kept = {} if outputs is None else outputs
    value = SimpleNamespace(source=None, outputs=lambda: kept, available=True, stop=AsyncMock(), sources=[], removed=[],
                            update_source=None, dynamic_stream_settings=SimpleNamespace(preload_stream=False))

    async def remove_provider(output):
        for name, kept_output in list(kept.items()):
            if kept_output is output:
                value.removed.append(name)
                del kept[name]
        if not kept:
            await value.stop()
    value.remove_provider = remove_provider
    return value


def watched(outputs=None):
    value = stream({"hls": object()} if outputs is None else outputs)
    value.update_source = value.sources.append
    return value


class LayoutCameraTests(unittest.IsolatedAsyncioTestCase):
    """One optional Layout camera per NVR: squares, blanks and pages, kept in storage, replaced for every viewer."""

    def setUp(self):
        self.registry = Registry({"camera.cam1": entry("cam1_camera"), "camera.s4": entry("s4_camera"), "camera.cam2": entry("cam2_camera"),
                                  "camera.doorbell": entry("doorbell_camera"),
                                  "camera.elsewhere": entry("far_camera"), "camera.nvr_multi_view": entry("nvr_multiview_camera"),
                                  "camera.other_integration": entry("cam1_camera", platform="other")})
        self.env = namespace(self.registry)
        self.client = SimpleNamespace(nvr_layout=AsyncMock(return_value=answer()), nvr_layout_pages_supported=True)
        self.updates, self.saved = [], []

        async def save(station, choice):
            self.saved.append((station, json.loads(json.dumps(choice))))
            self.coordinator.nvr_layouts[station] = choice
        self.coordinator = SimpleNamespace(
            stations={"nvr": {"model": "T8N00", "nvrMultiViewSupported": True}},
            cameras={"cam1": {"stationSerial": "nvr", "nvrLayoutLenses": 1}, "s4": {"stationSerial": "nvr", "nvrLayoutLenses": 2},
                     "cam2": {"stationSerial": "nvr", "nvrLayoutLenses": 1}, "doorbell": {"stationSerial": "nvr", "nvrLayoutLenses": 0},
                     "far": {"stationSerial": "other-nvr", "nvrLayoutLenses": 1}},
            last_update_success=True, client=self.client, nvr_layouts={}, nvr_layout_cameras={},
            async_save_nvr_layout=save, async_update_listeners=lambda: self.updates.append(True))
        self.tasks = []

    def entity(self, **kwargs):
        camera = self.env["EufyGatewayLayoutCamera"](self.coordinator, "nvr", **kwargs)
        camera.hass, camera.entity_id = SimpleNamespace(async_create_task=self.tasks.append), "camera.nvr_layout"
        camera.async_write_ha_state = lambda: None
        return camera

    async def run_tasks(self):
        while self.tasks:
            await self.tasks.pop(0)

    async def test_entity_is_optional_native_and_streams_only_once_cameras_are_chosen(self):
        camera = self.entity()
        self.assertEqual(camera._attr_unique_id, "nvr_layout_camera")
        self.assertEqual(camera._attr_translation_key, "nvr_layout")
        self.assertFalse(camera._attr_entity_registry_enabled_default)
        self.assertEqual(camera.stream_options, {"wallclock": True})
        self.assertTrue(camera.available, "available with nothing chosen, so the action can choose")
        self.assertEqual(camera.supported_features, 0)
        self.assertIsNone(await camera.stream_source())
        self.assertEqual(camera.extra_state_attributes, {})
        self.client.nvr_layout.assert_not_awaited()
        self.client.nvr_layout_pages_supported = False
        self.assertFalse(camera.available, "a gateway that can't page layouts offers none here")
        self.client.nvr_layout_pages_supported = True
        for row in self.coordinator.cameras.values():
            row["nvrLayoutLenses"] = 0
        self.assertFalse(camera.available, "no camera on the NVR can be in a layout: the gateway doesn't offer them")
        self.coordinator.cameras["s4"]["nvrLayoutLenses"] = 2
        self.assertTrue(camera.available)
        self.assertFalse(self.entity(h264_compatibility=True).available, "nothing converts the picture")
        self.coordinator.last_update_success = False
        self.assertFalse(camera.available)

    async def test_action_places_the_cameras_in_order_and_returns_the_page_map_by_entity(self):
        camera = self.entity()
        result = await camera.async_set_nvr_layout(["camera.cam1", "camera.s4"], lenses={"camera.s4": ["movable"]})
        self.client.nvr_layout.assert_awaited_once_with("nvr", "auto", [("cam1", None, 1), ("s4", "movable", 2)], 1)
        self.assertEqual(result, {"layout": "stacked_2", "width": 1920, "height": 2160, "rows": 2, "columns": 1, "page": 1, "pages": 1,
                                  "blanks": [], "cells": [
            {"entity_id": "camera.cam1", "lens": None, "square": 1, "row": 0, "column": 0, "x": 0, "y": 0, "width": 1920, "height": 1080},
            {"entity_id": "camera.s4", "lens": "movable", "square": 2, "row": 1, "column": 0, "x": 0, "y": 1080, "width": 1920, "height": 1080}]})
        self.assertEqual(camera.extra_state_attributes, result, "the same map is on the camera's attributes")
        self.assertNotIn('"camera"', json.dumps(result), "cells name entities, never serials")
        self.assertEqual(self.saved, [("nvr", {"layout": "auto", "squares": [["cam1", None, 1], ["s4", "movable", 2]], "page": 1})],
                         "kept in storage by serial, on disk before the action returns")
        self.assertEqual(camera.supported_features, 2)
        self.assertTrue(self.updates, "the selects hear the change")
        self.client.nvr_layout.reset_mock()
        self.assertEqual(await camera.stream_source(), answer()["url"])
        self.client.nvr_layout.assert_awaited_once_with("nvr", "auto", [("cam1", None, 1), ("s4", "movable", 2)], 1)

    async def test_action_takes_blanks_both_lenses_a_layout_and_a_page(self):
        camera = self.entity()
        self.client.nvr_layout.return_value = answer("grid_2x2", (("cam2", None, 6),), page=2, pages=2)
        result = await camera.async_set_nvr_layout(["camera.s4", "blank", "camera.cam1", "blank", "camera.cam2"],
                                                   layout="grid_2x2", lenses={"camera.s4": ["fixed", "movable"]}, page=2)
        self.client.nvr_layout.assert_awaited_once_with(
            "nvr", "grid_2x2", [("s4", "fixed", 1), ("s4", "movable", 2), ("cam1", None, 4), ("cam2", None, 6)], 2)
        self.assertEqual((result["page"], result["pages"], result["blanks"]), (2, 2, [0, 2, 3]))
        self.assertEqual(self.saved[-1][1]["squares"], [["s4", "fixed", 1], ["s4", "movable", 2], ["cam1", None, 4], ["cam2", None, 6]])
        await camera.async_set_nvr_layout(["camera.s4"])
        self.assertEqual(self.saved[-1][1], {"layout": "grid_2x2", "squares": [["s4", "fixed", 1]], "page": 1},
                         "an S4 shows its fixed lens when none is given; the layout is kept and the page is 1")

    async def test_action_refuses_before_asking_the_gateway(self):
        camera = self.entity()
        for cameras, kwargs in ((["camera.elsewhere"], {}), (["camera.nvr_multi_view"], {}), (["camera.missing"], {}),
                                (["camera.other_integration"], {}), (["camera.cam1"], {"lenses": {"camera.s4": "fixed"}}),
                                (["camera.doorbell"], {}), (["camera.cam1"], {"lenses": {"camera.cam1": "movable"}}),
                                (["camera.cam1", "camera.cam1"], {}), (["blank", "blank"], {}),
                                (["camera.cam1", "camera.cam2"], {"page": 2}), (["camera.cam1"] + ["blank"] * 128, {})):
            with self.assertRaises(GatewayError, msg=cameras):
                await camera.async_set_nvr_layout(cameras, **kwargs)
        self.client.nvr_layout.assert_not_awaited()
        self.assertEqual(self.saved, [])

    async def test_a_gateway_refusal_keeps_the_choice_and_says_why(self):
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1"])
        self.client.nvr_layout.side_effect = GatewayError("The NVR has no free call for the layout", status=409)
        with self.assertRaisesRegex(GatewayError, "no free call"):
            await camera.async_set_nvr_layout(["camera.cam1", "camera.s4"])
        self.assertEqual(self.coordinator.nvr_layouts["nvr"]["squares"], [["cam1", None, 1]])
        self.assertEqual(len(self.saved), 1)

    async def test_a_new_choice_or_page_moves_every_viewer_on_the_call_and_a_recording_refuses(self):
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1", "camera.cam2"], layout="single")
        running = watched()
        camera.stream = running
        await camera.async_set_nvr_layout(["camera.cam1", "camera.cam2"], layout="single")
        self.assertEqual(running.sources, [], "the same choice keeps the running view as it is")
        self.client.nvr_layout.return_value = answer("single", (("cam2", None, 2),), page=2, pages=2)
        result = await camera.async_set_page(2)
        self.assertEqual(self.client.nvr_layout.await_args.args, ("nvr", "single", [("cam1", None, 1), ("cam2", None, 2)], 2))
        self.assertEqual(running.sources, [], "a page change moves the gateway's view on its call; the stream carries on")
        self.assertEqual((result["page"], self.saved[-1][1]["page"]), (2, 2))
        with self.assertRaises(GatewayError):
            await camera.async_set_page(3)
        self.client.nvr_layout.return_value = answer(url="new-choice")
        camera._picture_size = (1920, 1080)
        await camera.async_set_nvr_layout(["camera.cam1", "camera.s4"])
        self.assertEqual(running.sources, [], "the gateway moved the open view, so the running stream carries on without a restart")
        self.assertEqual(running.source, "new-choice", "and keeps the new choice's URL for its next start")
        self.assertIs(camera.stream, running)
        self.assertEqual(camera._picture_size, (1920, 1080), "the gateway moves its view, so the size it showed stays the baseline")
        await camera.async_apply_choice({"layout": "auto", "squares": [], "page": 1})
        running.stop.assert_awaited_once()
        self.assertEqual(running.removed, ["hls"], "its players are answered as it stops")
        self.assertIsNone(camera.stream, "no camera chosen: the stream stops")
        self.assertEqual((camera.supported_features, camera.extra_state_attributes), (0, {}))
        await camera.async_set_nvr_layout(["camera.cam1", "camera.cam2"], layout="single")
        recording = watched({"recorder": object()})
        camera.stream = recording
        for change in (camera.async_set_page(2), camera.async_set_nvr_layout(["camera.s4"])):
            with self.assertRaisesRegex(GatewayError, "recording"):
                await change
        self.assertEqual((recording.sources, recording.stop.await_count), ([], 0))
        self.assertEqual(self.coordinator.nvr_layouts["nvr"]["squares"], [["cam1", None, 1], ["cam2", None, 2]])

    async def test_a_new_choice_on_a_stopped_stream_only_keeps_the_url_for_its_next_start(self):
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1"])
        stopped = watched({})
        camera.stream = stopped
        self.client.nvr_layout.return_value = answer(url="new-choice")
        await camera.async_set_nvr_layout(["camera.cam1", "camera.s4"])
        self.assertEqual(stopped.sources, [], "no restart is asked of a stream with no worker, which would leave it unable to stop")
        self.assertEqual(stopped.source, "new-choice", "its next start opens the new choice")
        self.assertIs(camera.stream, stopped)

    async def test_a_new_picture_size_stops_a_watched_stream_for_its_players_to_open_again(self):
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1"])
        running = watched()
        camera.stream = running
        self.client.nvr_layout.reset_mock()
        self.client.nvr_layout.return_value = answer(url="fresh")
        camera.async_picture_size(1920, 1080)
        camera.async_picture_size(1920, 1080)
        self.assertEqual(self.tasks, [], "the first size a view reports is the baseline, and the same size changes nothing")
        camera.async_picture_size(3840, 2160)
        await self.run_tasks()
        running.stop.assert_awaited_once()
        self.assertEqual(running.removed, ["hls"], "its outputs are removed, which answers a player still waiting on one")
        self.assertEqual(running.sources, [], "it is stopped, never restarted on a new URL, whose restart a stop can be taken for")
        self.client.nvr_layout.assert_not_awaited()
        self.assertIs(camera.stream, running, "the next player starts it again, on a fresh URL")
        idle = stream()
        camera.stream = idle
        camera.async_picture_size(1920, 1080)
        self.assertEqual(self.tasks, [], "an unwatched stream starts at whatever size it joins")

        # A recording can't open again, so it carries on across the change on a fresh URL.
        recording = watched({"hls": object(), "recorder": object()})
        camera.stream = recording
        camera.async_picture_size(3840, 2160)
        await self.run_tasks()
        self.assertEqual((recording.sources, recording.stop.await_count), (["fresh"], 0))

        # A preloaded stream keeps its worker when stopped, so the worker restarts too, after the stop.
        preloaded = watched()
        preloaded.dynamic_stream_settings.preload_stream = True
        steps = []
        preloaded.stop.side_effect = lambda: steps.append("stop")
        preloaded.update_source = lambda url: steps.append(url)
        camera.stream = preloaded
        camera.async_picture_size(1920, 1080)
        await self.run_tasks()
        self.assertEqual(steps, ["stop", "fresh"], "its players open again and get the new size's init")
        self.client.nvr_layout.side_effect = GatewayError("Gateway returned HTTP 500", status=500)
        camera.async_picture_size(3840, 2160)
        await self.run_tasks()
        self.assertEqual(steps, ["stop", "fresh"], "with no URL a preloaded stream is kept as it is")

    async def test_a_camera_the_nvr_cant_show_now_keeps_its_square_and_shows_blank(self):
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1", "blank", "camera.cam2"], layout="single", page=2)
        self.assertEqual(self.saved[-1][1]["page"], 2, "the empty page between is left out, so square 3 is on page 2")
        self.coordinator.cameras["cam2"]["nvrLayoutLenses"] = 0
        self.client.nvr_layout.reset_mock()
        await camera.stream_source()
        self.client.nvr_layout.assert_awaited_once_with("nvr", "single", [("cam1", None, 1)], 1)
        self.assertEqual(self.coordinator.nvr_layouts["nvr"]["squares"], [["cam1", None, 1], ["cam2", None, 3]], "the choice is kept")
        self.coordinator.cameras["cam1"]["nvrLayoutLenses"] = 0
        self.client.nvr_layout.reset_mock()
        self.assertIsNone(await camera.stream_source(), "nothing to show")
        self.client.nvr_layout.assert_not_awaited()

    async def test_late_url_refresh_cannot_restore_an_old_cell_map(self):
        """A renewal that overlaps a new layout leaves its old map and URL unused."""
        camera = self.entity()
        old_answer = answer("single", (("cam1", None, 1),))
        self.client.nvr_layout.return_value = old_answer
        await camera.async_set_nvr_layout(["camera.cam1"], layout="single")
        started, finish = asyncio.Event(), asyncio.Event()

        async def respond(_station, layout, _squares, _page):
            """Leave the old request pending until the replacement has committed."""
            if layout == "single":
                started.set()
                await finish.wait()
                return old_answer
            return answer("grid_3x3")

        self.client.nvr_layout.side_effect = respond
        old_source = asyncio.create_task(camera.stream_source())
        await asyncio.wait_for(started.wait(), timeout=1)
        try:
            current = await camera.async_set_nvr_layout(["camera.cam1", "camera.s4"], layout="grid_3x3")
        finally:
            finish.set()
        with self.assertRaisesRegex(GatewayError, "layout changed"):
            await old_source
        self.assertEqual(camera.extra_state_attributes, current)
        self.assertEqual(current["layout"], "grid_3x3")

    async def test_a_url_asked_during_a_change_waits_for_it_and_names_the_new_choice(self):
        """The gateway moves its open view to every request, so a renewal mustn't overtake a change."""
        camera = self.entity()
        self.client.nvr_layout.return_value = answer("single", (("cam1", None, 1),))
        await camera.async_set_nvr_layout(["camera.cam1"], layout="single")
        asked, started, finish = [], asyncio.Event(), asyncio.Event()

        async def respond(_station, layout, _squares, _page):
            """Hold the change at the gateway until the renewal has been asked for."""
            asked.append(layout)
            if layout == "grid_3x3" and not finish.is_set():
                started.set()
                await finish.wait()
            return answer(layout, url=layout) if layout != "single" else answer("single", (("cam1", None, 1),), url="single")

        self.client.nvr_layout.side_effect = respond
        change = asyncio.create_task(camera.async_set_nvr_layout(["camera.cam1", "camera.s4"], layout="grid_3x3"))
        await asyncio.wait_for(started.wait(), timeout=1)
        renewal = asyncio.create_task(camera.stream_source())
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual(asked, ["grid_3x3"], "the renewal waits for the change rather than naming the choice it replaces")
        finish.set()
        await change
        self.assertEqual(await renewal, "grid_3x3")
        self.assertEqual(asked, ["grid_3x3", "grid_3x3"])

    async def test_late_answers_cannot_put_an_old_page_url_or_square_back(self):
        """A renewal, a preloaded stream's restart at a new size or a square numbering that a change overtakes changes nothing."""
        camera = self.entity()
        pages = {1: answer("single", (("cam1", None, 1),), page=1, pages=2, url="page-1"),
                 2: answer("single", (("cam2", None, 2),), page=2, pages=2, url="page-2")}
        self.client.nvr_layout.side_effect = lambda _station, _layout, _squares, page: pages[page]
        await camera.async_set_nvr_layout(["camera.cam1", "camera.cam2"], layout="single")
        running = watched()
        running.source = "current"
        camera.stream = running
        held, started, finish = {}, asyncio.Event(), asyncio.Event()

        async def respond(_station, layout, squares, page):
            """Hold the request named by held until the change has committed; answer the rest at once."""
            if (layout, page) == held.get("request") and not finish.is_set():
                started.set()
                await finish.wait()
                return held["answer"]
            return pages[page] if layout == "single" else answer(url="new-choice")

        async def overtake(late, change, request, stale):
            started.clear()
            finish.clear()
            held.update(request=request, answer=stale)
            task = asyncio.create_task(late)
            await asyncio.wait_for(started.wait(), timeout=1)
            try:
                await change
            finally:
                finish.set()
            return (await asyncio.gather(task, return_exceptions=True))[0]

        self.client.nvr_layout.side_effect = respond
        self.assertIsNone(await overtake(camera._async_refresh_stream_source(None), camera.async_set_page(2), ("single", 1), pages[1]))
        self.assertEqual((camera.extra_state_attributes["page"], camera.layout_choice["page"], self.saved[-1][1]["page"]), (2, 2, 2))
        self.assertEqual(running.source, "current", "the late renewal's page-1 URL isn't stored")

        running.dynamic_stream_settings.preload_stream = True
        camera._picture_size = (1920, 1080)
        camera.async_picture_size(3840, 2160)
        await overtake(self.tasks.pop(0), camera.async_set_nvr_layout(["camera.cam1", "camera.s4"], layout="stacked_2"), ("single", 2),
                       {**pages[2], "url": "stale-size"})
        self.assertEqual((running.sources, running.source, running.stop.await_count), ([], "new-choice", 0),
                         "the late restart doesn't point the stream back at the old choice, which keeps the new choice's URL")
        self.assertEqual(camera.extra_state_attributes["layout"], "stacked_2")
        running.dynamic_stream_settings.preload_stream = False

        camera._choice = {"layout": "single", "squares": [["cam2", None, None]], "page": 1}
        before = len(self.saved)
        late = await overtake(camera.stream_source(), camera.async_set_nvr_layout(["camera.s4"], layout="stacked_2"), ("single", 1),
                       answer("single", (("cam2", None, 7),), url="stale"))
        self.assertRegex(str(late), "layout changed")
        self.assertEqual([entry[0] for entry in self.coordinator.nvr_layouts["nvr"]["squares"]], ["s4"])
        self.assertTrue(all(choice["squares"][0][0] == "s4" for _station, choice in self.saved[before:]),
                        "the late answer numbers no square of the choice it no longer names")

    async def test_a_view_coming_back_to_an_unwatched_stream_gets_a_fresh_url(self):
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1"])
        self.client.nvr_layout.reset_mock()
        self.client.nvr_layout.return_value = {**answer(), "url": "fresh"}
        stream = await camera.async_create_stream()
        self.assertEqual(stream.source, "fresh")
        self.client.nvr_layout.assert_awaited_once_with("nvr", "auto", [("cam1", None, 1)], 1)
        self.client.nvr_layout.reset_mock()
        stream.source = "expired"
        camera._picture_size = (1920, 1080)
        self.assertIs(await camera.async_create_stream(), stream)
        self.assertEqual(stream.source, "fresh", "HA starts its kept stream again with the stored URL, so it's renewed first")
        self.assertIsNone(camera._picture_size, "and the size it joins at is the new baseline")
        self.client.nvr_layout.assert_awaited_once_with("nvr", "auto", [("cam1", None, 1)], 1)
        outputs = {"hls": object()}
        stream.outputs, stream.source = (lambda: outputs), "running"
        self.client.nvr_layout.reset_mock()
        await camera.async_create_stream()
        self.assertEqual(stream.source, "running", "a watched, working view keeps its source; the timer renews it")
        self.client.nvr_layout.assert_not_awaited()
        stream.available = False
        await camera.async_create_stream()
        self.assertEqual(stream.source, "fresh", "a watched view whose worker is down is renewed")
        for kept_outputs, preload in (({"recorder": object()}, False), ({}, True)):
            stream.outputs, stream.source = (lambda: kept_outputs), "kept"
            stream.dynamic_stream_settings.preload_stream = preload
            self.client.nvr_layout.reset_mock()
            await camera.async_create_stream()
            self.assertEqual(stream.source, "kept", "a recording or preload keeps its source")
            self.client.nvr_layout.assert_not_awaited()
        stream.outputs, stream.available, stream.source = dict, True, "old"
        stream.dynamic_stream_settings.preload_stream = False
        self.client.nvr_layout.side_effect = GatewayError("The NVR has no free call for the layout", status=409)
        self.assertIs(await camera.async_create_stream(), stream)
        self.assertEqual(stream.source, "old", "a refusal keeps the previous URL; the gateway refuses the open itself")

    async def test_overlapping_layout_opens_wait_for_the_fresh_url(self):
        """Both viewers receive fresh credentials from one retained layout request."""
        camera = self.entity()
        await camera.async_set_nvr_layout(["camera.cam1"])
        stream = await camera.async_create_stream()
        stream.source = "expired"
        started = asyncio.Event()
        response = asyncio.get_running_loop().create_future()

        async def renew(*args):
            """Hold the credential request until the other viewer attempts to open."""
            started.set()
            return await response

        self.client.nvr_layout.reset_mock()
        self.client.nvr_layout.side_effect = renew
        first = asyncio.create_task(camera.async_create_stream())
        await asyncio.wait_for(started.wait(), timeout=1)
        second = asyncio.create_task(camera.async_create_stream())
        try:
            await asyncio.sleep(0)
            self.assertFalse(second.done())
        finally:
            response.set_result({**answer(), "url": "fresh"})
            streams = await asyncio.gather(first, second)
        self.assertEqual(streams, [stream, stream])
        self.assertEqual(stream.source, "fresh")
        self.client.nvr_layout.assert_awaited_once()

    async def test_setup_takes_the_kept_choice_and_registers_for_the_selects(self):
        self.coordinator.nvr_layouts["nvr"] = {"layout": "grid_3x3", "squares": [["cam1", None, 5]], "page": 1}
        camera = self.entity()
        camera.saved = {"layout": "single", "cells": [["cam2", None]]}
        await camera.async_added_to_hass()
        self.assertEqual(camera.layout_choice, {"layout": "grid_3x3", "squares": [["cam1", None, 5]], "page": 1},
                         "the entry's storage wins; restore data is no longer read")
        self.assertEqual(self.saved, [])
        self.assertIs(self.coordinator.nvr_layout_cameras["nvr"], camera)
        self.client.nvr_layout.return_value = answer("grid_3x3", (("cam1", None, 5),))
        await self.run_tasks()
        self.client.nvr_layout.assert_awaited_once_with("nvr", "grid_3x3", [("cam1", None, 5)], 1)
        self.assertEqual(camera.extra_state_attributes["cells"][0]["square"], 5, "the page's map is filled at setup")
        camera._async_unregister()
        self.assertNotIn("nvr", self.coordinator.nvr_layout_cameras)

    async def test_a_choice_an_earlier_release_restored_is_moved_into_storage_once(self):
        check = self.env["_legacy_layout_choice"]
        self.assertEqual(check({"layout": "grid_2x2", "cells": [["cam1", None], ["s4", "movable"]]}),
                         {"layout": "grid_2x2", "squares": [["cam1", None, None], ["s4", "movable", None]], "page": 1})
        for wrong in (None, [], {"layout": "grid_4x4", "cells": []}, {"layout": "auto"}, {"layout": "auto", "cells": []},
                      {"layout": "auto", "cells": [["cam1"]]}, {"layout": "auto", "cells": [["cam1", "both"]]},
                      {"layout": "auto", "cells": [[1, None]]}, {"layout": "auto", "cells": [["c", None]] * 10},
                      {"layout": "auto", "cells": [["c", None], ["c", None]]}):
            self.assertIsNone(check(wrong), wrong)
        camera = self.entity()
        camera.saved = {"layout": "auto", "cells": [["s4", None], ["cam1", None]]}
        await camera.async_added_to_hass()
        self.assertEqual(self.saved, [("nvr", {"layout": "auto", "squares": [["s4", None, None], ["cam1", None, None]], "page": 1})])
        self.assertIsNone(self.env["layout_choice"]({"layout": "auto", "squares": [["s4", None, None]], "page": 0}))
        self.client.nvr_layout.return_value = answer("stacked_2", (("cam1", None, 1), ("s4", "fixed", 2)))
        await self.run_tasks()
        self.client.nvr_layout.assert_awaited_once_with("nvr", "auto", [("s4", None, None), ("cam1", None, None)], 1)
        self.assertEqual(self.saved[-1], ("nvr", {"layout": "auto", "squares": [["s4", "fixed", 2], ["cam1", None, 1]], "page": 1}),
                         "the gateway numbers them in channel order, as the earlier release showed them, and the squares are kept")

    async def test_entity_actions_answer_cleanly(self):
        camera = self.entity()
        requested = AsyncMock(return_value="/api/hls/token/master_playlist.m3u8")
        self.env.update(async_request_stream=requested, get_url=lambda hass: "http://ha")
        with self.assertRaises(GatewayError):
            await camera.async_get_stream_url()
        await camera.async_set_nvr_layout(["camera.cam1"])
        self.assertEqual((await camera.async_get_stream_url())["url"], "http://ha/api/hls/token/master_playlist.m3u8")
        for action, args in (("async_record_clip", ("/media/x.mp4", 15)), ("async_capture_snapshot", ("/media/x.jpg",)),
                             ("async_play_audio", ("/media/x.aac",))):
            with self.assertRaises(GatewayError):
                await getattr(camera, action)(*args)

    async def test_discovery_adds_one_layout_camera_per_nvr_whose_gateway_offers_layouts(self):
        listeners, added = [], []
        coordinator = SimpleNamespace(cameras={}, stations={"nvr": {"model": "T8N00", "nvrMultiViewSupported": True}},
                                      async_add_listener=lambda fn: listeners.append(fn))
        config = SimpleNamespace(runtime_data=SimpleNamespace(coordinator=coordinator), options={}, async_on_unload=lambda fn: None)
        registered = []

        class Schema:
            def __getattr__(self, name): return lambda *args, **kwargs: name
        self.env.update(er=SimpleNamespace(async_get=lambda hass: SimpleNamespace(async_get_entity_id=lambda *args: None)),
                        CONF_SHORT_HLS_IDLE="short", CONF_FAST_NATIVE_HLS="fast", CONF_H264_COMPATIBILITY="compat",
                        CONF_PLANNED_HLS_HANDOVER="planned", EufyGatewayMultiViewCamera=lambda coordinator, serial, **kwargs: ("multi", serial),
                        EufyGatewayCamera=lambda coordinator, serial, **kwargs: ("camera", serial), WebRTCAnswer=None, WebRTCError=None,
                        async_get_current_platform=lambda: SimpleNamespace(
                            async_register_entity_service=lambda name, schema, method, **kwargs: registered.append((name, schema, method, kwargs))),
                        vol=Schema(), cv=Schema(), CONF_FILENAME="filename", CONF_DURATION="duration",
                        SupportsResponse=SimpleNamespace(ONLY="only", OPTIONAL="optional"))
        await self.env["async_setup_entry"](None, config, added.extend)
        self.assertEqual([entity for entity in added if not isinstance(entity, tuple)], [], "an older gateway reports no layout lenses")
        coordinator.cameras["cam1"] = {"stationSerial": "nvr", "nvrLayoutLenses": 0, "model": "T8416"}
        listeners[0](); listeners[0]()
        layouts_added = [entity for entity in added if not isinstance(entity, tuple)]
        self.assertEqual([entity.serial for entity in layouts_added], ["nvr"], "added once, while not yet admitted, so it can show unavailable")
        action = next(row for row in registered if row[0] == "set_nvr_layout")
        self.assertEqual((action[2], action[3]), ("async_set_nvr_layout", {"supports_response": "optional"}))


class LayoutStorageTests(unittest.IsolatedAsyncioTestCase):
    """Each NVR's choice lives in the entry's own storage, survives reloads and restarts, and never breaks setup."""

    async def test_a_choice_is_on_disk_when_saved_and_read_back_by_a_new_store(self):
        disk = {}
        module = layouts(disk)
        store = module["NvrLayoutStore"](None, "entry")
        await store.async_load()
        self.assertEqual(store.choices, {})
        choice = {"layout": "grid_2x2", "squares": [["s4", "movable", 7], ["cam1", None, 1]], "page": 2}
        await store.async_save("nvr", choice)
        self.assertEqual(json.loads(disk["fixture.nvr_layouts.entry"]), {"stations": {"nvr": choice}}, "written at once")
        await store.async_save("nvr2", {"layout": "auto", "squares": [], "page": 1})
        for _ in ("entry reload", "Home Assistant restart"):
            again = layouts(disk)["NvrLayoutStore"](None, "entry")
            await again.async_load()
            self.assertEqual(again.choices["nvr"], choice, "the same choice comes back from the same storage")
            self.assertEqual(set(again.choices), {"nvr", "nvr2"})
        other = layouts(disk)["NvrLayoutStore"](None, "other-entry")
        await other.async_load()
        self.assertEqual(other.choices, {}, "each entry has its own record")
        await layouts(disk)["async_remove_layout_store"](None, "entry")
        self.assertNotIn("fixture.nvr_layouts.entry", disk, "removed with the entry")

    async def test_a_malformed_record_or_choice_is_ignored_and_never_raises(self):
        disk = {"fixture.nvr_layouts.entry": json.dumps({"stations": {
            "good": {"layout": "auto", "squares": [["cam1", None, 3]], "page": 1},
            "bad_square": {"layout": "auto", "squares": [["cam1", None, 0]], "page": 1},
            "twice": {"layout": "auto", "squares": [["cam1", None, 1], ["cam2", None, 1]], "page": 1},
            "bad_layout": {"layout": "grid_4x4", "squares": [], "page": 1}}})}
        store = layouts(disk)["NvrLayoutStore"](None, "entry")
        await store.async_load()
        self.assertEqual(set(store.choices), {"good"})
        for broken in ('["not a record"]', '{"stations": []}', GatewayError("corrupt")):
            disk["fixture.nvr_layouts.entry"] = broken if isinstance(broken, Exception) else broken
            store = layouts(disk)["NvrLayoutStore"](None, "entry")
            await store.async_load()
            self.assertEqual(store.choices, {})

    def test_pages_count_only_pages_holding_a_camera_as_the_gateway_does(self):
        module = layouts()
        pages = module["layout_pages"]
        check = module["layout_choice"]
        for layout, squares, expected in (("auto", [], 1), ("auto", [1], 1), ("auto", [3], 1), ("auto", [10], 1), ("auto", [1, 10], 2),
                                          ("grid_2x2", [1, 5], 2), ("grid_2x2", [1, 13], 2), ("single", [1, 2, 3], 3),
                                          ("auto", [1, 19, 28], 3)):
            choice = {"layout": layout, "squares": [[f"c{index}", None, square] for index, square in enumerate(squares)], "page": 1}
            self.assertEqual(pages(choice), expected, (layout, squares))
        self.assertEqual(pages({"layout": "single", "squares": [["a", None, 2], ["b", None, None]], "page": 1}), 2,
                         "an unnumbered camera takes the lowest free square")
        self.assertEqual(module["auto_layout"](4), "grid_2x2")
        self.assertIsNone(check({"layout": "auto", "squares": [["c", None, 1]] * 33, "page": 1}))
        self.assertIsNone(check({"layout": "auto", "squares": [["c", "both", 1]], "page": 1}))
        self.assertIsNone(check({"layout": "auto", "squares": [["c", None, 129]], "page": 1}))
        self.assertIsNotNone(check({"layout": "auto", "squares": [["c", None, 128], ["c", "movable", None]], "page": 1}))


class LayoutCleanupTests(unittest.TestCase):
    """The In layout selects an earlier release made are removed once the Layout position selects replace them."""

    def test_only_the_in_layout_selects_are_removed(self):
        tree = ast.parse((ROOT / "__init__.py").read_text())
        node = next(n for n in tree.body if getattr(n, "name", None) == "_remove_nvr_layout_cell_selects")
        removed = []
        registry = Registry({"select.cam1_in_layout": entry("cam1_nvr_layout_cell", platform="fixture", domain="select"),
                             "select.cam1_view": entry("cam1_nvr_view", platform="fixture", domain="select")})
        registry.async_remove = removed.append
        env = {"er": SimpleNamespace(async_get=lambda hass: registry), "DOMAIN": "fixture", "HomeAssistant": object,
               "EufyGatewayCoordinator": object}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(ROOT / "__init__.py"), "exec"), env)
        env["_remove_nvr_layout_cell_selects"](None, SimpleNamespace(cameras={"cam1": {}, "cam2": {}}))
        self.assertEqual(removed, ["select.cam1_in_layout"])


class LayoutEventTests(unittest.TestCase):
    """The gateway's picture size event reaches the NVR's Layout camera, and nothing else."""

    def test_picture_size_goes_to_the_layout_camera(self):
        tree = ast.parse((ROOT / "coordinator.py").read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "EufyGatewayCoordinator")
        method = next(n for n in cls.body if getattr(n, "name", None) == "_apply_event")
        env = {"Any": object, "GatewayClientError": GatewayError}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(ROOT / "coordinator.py"), "exec"), env)
        sizes = []
        camera = SimpleNamespace(async_picture_size=lambda width, height: sizes.append((width, height)))
        coordinator = SimpleNamespace(nvr_layout_cameras={"nvr": camera})
        env["_apply_event"](coordinator, {"type": "nvr-layout-picture", "nvrLayoutPicture": {"station": "nvr", "width": 3840, "height": 2160}})
        for ignored in ({"type": "nvr-layout-picture", "nvrLayoutPicture": {"station": "other", "width": 1, "height": 1}},
                        {"type": "nvr-layout-picture", "nvrLayoutPicture": {"station": "nvr", "width": "3840", "height": 2160}},
                        {"type": "nvr-layout-picture", "nvrLayoutPicture": None}):
            try:
                env["_apply_event"](coordinator, ignored)
            except AttributeError:
                pass
        self.assertEqual(sizes, [(3840, 2160)])


class LayoutSelectTests(unittest.IsolatedAsyncioTestCase):
    """The Layout, Layout page and Layout position selects change the Layout camera's choice through it."""

    def load(self, name):
        tree = ast.parse((ROOT / "select.py").read_text())
        nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in (name, "_nvr_layout_choice")]

        class Base:
            available = True

            def __init__(self, coordinator, serial):
                self.coordinator, self.serial = coordinator, serial

            @property
            def camera(self):
                return self.coordinator.cameras.get(self.serial, {})

        shared = layouts()
        env = {"EufyGatewayEntity": Base, "EufyStationEntity": Base, "SelectEntity": type("Select", (), {"__init__": lambda self: None}),
               "EntityCategory": SimpleNamespace(CONFIG="config"), "HomeAssistantError": GatewayError, "ceil": ceil, "Any": object,
               "EufyGatewayCoordinator": object, **CONST, **{key: shared[key] for key in ("empty_layout_choice", "layout_pages")}}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "select.py", "exec"), env)
        return env[name]

    def setUp(self):
        self.applied, self.pages = [], []
        layouts_kept = {"nvr": {"layout": "auto", "squares": [["cam1", None, 1]], "page": 1}}

        async def apply(choice):
            self.applied.append(json.loads(json.dumps(choice)))
            layouts_kept["nvr"] = choice

        async def page(number):
            self.pages.append(number)
        self.layout_camera = SimpleNamespace(available=True, async_apply_choice=apply, async_set_page=page)
        self.coordinator = SimpleNamespace(
            cameras={"cam1": {"stationSerial": "nvr", "nvrLayoutLenses": 1}, "s4": {"stationSerial": "nvr", "nvrLayoutLenses": 2},
                     "cam2": {"stationSerial": "nvr", "nvrLayoutLenses": 1}, "doorbell": {"stationSerial": "nvr", "nvrLayoutLenses": 0}},
            nvr_layouts=layouts_kept, nvr_layout_cameras={"nvr": self.layout_camera})

    async def test_layout_select_offers_auto_and_each_layout_and_pages_rather_than_refusing(self):
        select = self.load("EufyNvrLayoutSelect")(self.coordinator, "nvr")
        self.assertEqual(select._attr_unique_id, "nvr_nvr_layout")
        self.assertEqual(select._attr_translation_key, "nvr_layout")
        self.assertFalse(select._attr_entity_registry_enabled_default)
        self.assertEqual(select._attr_options, ["auto", "single", "stacked_2", "stacked_3", "grid_2x2", "grid_3x3"])
        self.assertEqual(select.current_option, "auto")
        await select.async_select_option("grid_3x3")
        self.assertEqual(self.applied, [{"layout": "grid_3x3", "squares": [["cam1", None, 1]], "page": 1}], "every camera keeps its square")
        self.coordinator.nvr_layouts["nvr"]["squares"] = [["cam1", None, 1], ["s4", None, 2]]
        await select.async_select_option("single")
        self.assertEqual(self.applied[-1]["layout"], "single", "a layout too small pages")
        del self.coordinator.nvr_layout_cameras["nvr"]
        self.assertFalse(select.available, "only while the Layout camera is enabled")

    async def test_page_select_offers_each_page_and_shows_the_one_chosen(self):
        select = self.load("EufyNvrLayoutPageSelect")(self.coordinator, "nvr")
        self.assertEqual((select._attr_unique_id, select._attr_translation_key), ("nvr_nvr_layout_page", "nvr_layout_page"))
        self.assertFalse(select._attr_entity_registry_enabled_default)
        self.assertEqual((select.options, select.current_option), (["1"], "1"))
        self.coordinator.nvr_layouts["nvr"] = {"layout": "grid_2x2", "squares": [["cam1", None, 1], ["cam2", None, 9]], "page": 2}
        self.assertEqual((select.options, select.current_option), (["1", "2"], "2"), "an empty page between is left out")
        await select.async_select_option("1")
        self.assertEqual(self.pages, [1])
        with self.assertRaises(GatewayError):
            await select.async_select_option("3")
        del self.coordinator.nvr_layouts["nvr"]
        self.assertEqual((select.options, select.current_option), (["1"], "1"), "nothing chosen is one page")

    async def test_position_selects_name_a_square_per_camera_and_lens_and_swap_with_its_holder(self):
        cls = self.load("EufyNvrLayoutPositionSelect")
        cam1, cam2 = cls(self.coordinator, "cam1"), cls(self.coordinator, "cam2")
        fixed, movable = cls(self.coordinator, "s4", "fixed"), cls(self.coordinator, "s4", "movable")
        self.assertEqual((cam1._attr_unique_id, cam1._attr_translation_key), ("cam1_nvr_layout_position", "nvr_layout_position"))
        self.assertEqual((movable._attr_unique_id, movable._attr_translation_key),
                         ("s4_nvr_layout_position_movable", "nvr_layout_position_movable"))
        self.assertFalse(cam1._attr_entity_registry_enabled_default)
        self.assertEqual(cam1.options, ["off", *map(str, range(1, 10))], "four pictures round up to one page of 3x3")
        self.assertEqual((cam1.current_option, cam2.current_option, fixed.current_option), ("1", "off", "off"))
        self.assertFalse(cls(self.coordinator, "doorbell").available)
        self.assertFalse(cls(self.coordinator, "cam1", "movable").available, "a camera with one lens has no lens selects")
        await movable.async_select_option("4")
        self.assertEqual(self.applied[-1]["squares"], [["cam1", None, 1], ["s4", "movable", 4]])
        await cam2.async_select_option("4")
        self.assertEqual(self.applied[-1]["squares"], [["cam1", None, 1], ["cam2", None, 4]], "the S4's lens was off, so it goes off")
        await cam1.async_select_option("4")
        self.assertEqual(self.applied[-1]["squares"], [["cam1", None, 4], ["cam2", None, 1]], "the two swap")
        await cam2.async_select_option("off")
        self.assertEqual(self.applied[-1]["squares"], [["cam1", None, 4]])
        self.coordinator.nvr_layouts["nvr"]["squares"] = [["s4", None, 12], ["cam1", None, None]]
        self.assertEqual(fixed.current_option, "12", "an S4 kept without a lens shows its fixed one")
        self.assertIsNone(cam1.current_option, "a square the gateway has yet to number is unknown")
        self.assertEqual(len(cam1.options), 1 + 18, "squares in use widen the choice to their page")
        with self.assertRaises(GatewayError):
            await cam1.async_select_option("19")
        del self.coordinator.nvr_layout_cameras["nvr"]
        self.assertFalse(cam1.available)


class LayoutClientTests(unittest.IsolatedAsyncioTestCase):
    """The client asks for this NVR's layout route and cell map, and accepts nothing else."""

    def load(self):
        tree = ast.parse((ROOT / "client.py").read_text())
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "GatewayClient")
        method = next(n for n in cls.body if getattr(n, "name", None) == "nvr_layout")
        env = {"GatewayClientError": GatewayError, "urlsplit": urlsplit, "quote": quote, "Any": object}
        exec(compile(ast.Module(body=[method], type_ignores=[]), str(ROOT / "client.py"), "exec"), env)
        return env["nvr_layout"]

    async def test_client_sends_the_squares_and_page_and_checks_the_route_and_every_cell(self):
        method = self.load()
        good = {"profile": "native", "view": "layout", "layout": "stacked_2", "width": 1920, "height": 2160, "rows": 2, "columns": 1,
                "page": 1, "pages": 2, "blanks": [],
                "path": "/api/stations/nvr/live-layout-native.annexb?layout=stacked_2&cells=cam1.0.1%2Cs4.1.2&access_token=native.1.x",
                "expiresAt": 1, "cells": [
                    {"camera": "cam1", "lens": None, "square": 1, "row": 0, "column": 0, "x": 0, "y": 0, "width": 1920, "height": 1080},
                    {"camera": "s4", "lens": "movable", "square": 2, "row": 1, "column": 0, "x": 0, "y": 1080, "width": 1920, "height": 1080}]}
        request = AsyncMock(return_value=good)
        client = SimpleNamespace(_json=request, _url=lambda path: "http://gateway" + path)
        asked = [("s4", "movable", 2), ("cam1", None, 1), ("cam2", None, 3)]
        result = await method(client, "nvr", "auto", asked)
        self.assertEqual(request.call_args.args[0], "/api/stations/nvr/layout-stream-token")
        self.assertEqual(request.call_args.kwargs["payload"], {"layout": "auto", "page": 1, "cells": [
            {"camera": "s4", "lens": "movable", "square": 2}, {"camera": "cam1", "square": 1}, {"camera": "cam2", "square": 3}]})
        self.assertEqual(result["url"], "http://gateway" + good["path"])
        self.assertEqual([result[key] for key in ("layout", "width", "height", "rows", "columns", "page", "pages", "blanks")],
                         ["stacked_2", 1920, 2160, 2, 1, 1, 2, []])
        self.assertEqual(result["cells"], good["cells"], "only the page's cameras")
        cells = good["cells"]
        for wrong in ({**good, "view": "multiview"}, {**good, "profile": "compatible"}, {**good, "layout": "grid_4x4"},
                      {**good, "path": "/api/stations/other/live-layout-native.annexb"},
                      {**good, "path": "//private.invalid/api/stations/nvr/live-layout-native.annexb"},
                      {**good, "width": None}, {**good, "rows": 0}, {**good, "cells": cells[:1]}, {**good, "cells": []},
                      {**good, "page": 2}, {**good, "pages": 0}, {**good, "blanks": [2]}, {**good, "blanks": None},
                      {**good, "cells": [cells[0], {**cells[1], "camera": "stranger"}]},
                      {**good, "cells": [cells[0], {**cells[1], "lens": "both"}]},
                      {**good, "cells": [cells[0], {**cells[1], "square": 9}]},
                      {**good, "cells": [cells[0], {**cells[1], "row": 0}]},
                      {**good, "cells": [cells[0], {**cells[1], "width": None}]}, None):
            request.reset_mock(); request.return_value = wrong
            with self.assertRaises(GatewayError):
                await method(client, "nvr", "auto", asked)
            self.assertEqual(request.await_count, 1, "never retried")
        single = {**good, "layout": "single", "width": 1920, "height": 1080, "rows": 1, "columns": 1, "page": 2, "pages": 2,
                  "cells": [{**cells[0], "square": 2, "camera": "s4", "lens": "movable"}]}
        request.return_value = single
        result = await method(client, "nvr", "single", asked, 2)
        self.assertEqual(request.call_args.kwargs["payload"]["page"], 2)
        self.assertEqual([result["width"], result["height"]], [1920, 1080], "a camera alone has a fixed size too")
        for unsized in ({**single, "width": None, "height": None}, {**single, "cells": [{**single["cells"][0], "width": None, "height": None}]}):
            request.return_value = unsized
            with self.assertRaises(GatewayError, msg="so a page with no size is refused, as for any layout"):
                await method(client, "nvr", "single", asked, 2)
        request.return_value = {**good, "cells": [{**cells[0], "square": 7}, cells[1]]}
        await method(client, "nvr", "auto", [("cam1", None, None), ("s4", "movable", 2)])
        self.assertEqual(request.call_args.kwargs["payload"]["cells"][0], {"camera": "cam1"}, "an unnumbered camera sends no square")

    async def test_a_refusal_keeps_only_the_gateway_message(self):
        method = self.load()
        client = SimpleNamespace(_json=AsyncMock(side_effect=GatewayError("Gateway returned HTTP 409: The NVR has no free call for the layout", status=409)),
                                 _url=lambda path: path)
        with self.assertRaises(GatewayError) as raised:
            await method(client, "nvr", "auto", [("cam1", None, 1)])
        self.assertEqual((str(raised.exception), raised.exception.status), ("The NVR has no free call for the layout", 409))
        client._json.side_effect = GatewayError("Gateway returned HTTP 500", status=500)
        with self.assertRaisesRegex(GatewayError, "HTTP 500"):
            await method(client, "nvr", "auto", [("cam1", None, 1)])


class LayoutTranslationTests(unittest.TestCase):
    def test_names_are_translated(self):
        for locale, names in (("en", ("Layout", "Layout", "Layout page", "Layout position", "Layout position, Fixed lens",
                                      "Layout position, Movable lens")),
                              ("da", ("Layout", "Layout", "Layoutside", "Layoutplads", "Layoutplads, fast linse",
                                      "Layoutplads, bevægelig linse"))):
            entities = json.loads((ROOT / f"translations/{locale}.json").read_text())["entity"]
            self.assertEqual(entities["camera"]["nvr_layout"]["name"], names[0])
            self.assertEqual(entities["select"]["nvr_layout"]["name"], names[1])
            self.assertEqual(set(entities["select"]["nvr_layout"]["state"]), set(CONST["NVR_LAYOUTS"]))
            self.assertEqual(entities["select"]["nvr_layout_page"]["name"], names[2])
            for key, name in zip(("nvr_layout_position", "nvr_layout_position_fixed", "nvr_layout_position_movable"), names[3:]):
                self.assertEqual(entities["select"][key]["name"], name)
                self.assertEqual(set(entities["select"][key]["state"]), {"off"})
            self.assertNotIn("nvr_layout_cell", entities["select"])


if __name__ == "__main__":
    unittest.main()
