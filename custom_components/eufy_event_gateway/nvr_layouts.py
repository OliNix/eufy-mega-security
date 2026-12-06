"""Each NVR's layout choice, kept in the config entry's own storage.

A choice is which camera or lens is in which numbered square, the layout and
the page shown. Squares count in reading order across pages, so in a 2x2
squares 1 to 4 are page 1 and 5 to 8 page 2; a square with no camera is blank.
Home Assistant owns the choice: the gateway keeps none of it and is told the
whole choice with every stream URL request, so a gateway restart or an add-on
update shows it exactly as it was left.
"""

from __future__ import annotations

import logging
from math import ceil
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN, NVR_LAYOUT_CELLS, NVR_LAYOUT_MOST_CAMERAS, NVR_LAYOUT_MOST_SQUARES, NVR_LAYOUTS

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1


def empty_layout_choice() -> dict[str, Any]:
    """Nothing chosen: Auto, no squares, page 1."""
    return {"layout": "auto", "squares": [], "page": 1}


def layout_choice(value: Any) -> dict[str, Any] | None:
    """Accept a choice only in the shape it is stored in, returning a copy.

    Each entry is a camera serial, its lens (None for a camera with one, or
    fixed or movable) and its square. A square of None asks the gateway for
    the lowest free one, which only a choice moved from an older release has
    until the gateway first answers for it.
    """
    if not isinstance(value, dict) or value.get("layout") not in NVR_LAYOUTS or not isinstance(value.get("squares"), list):
        return None
    page, squares = value.get("page"), value["squares"]
    if type(page) is not int or page < 1 or len(squares) > NVR_LAYOUT_MOST_CAMERAS:
        return None
    if not all(isinstance(entry, list) and len(entry) == 3 and type(entry[0]) is str and 0 < len(entry[0]) <= 64
               and entry[1] in (None, "fixed", "movable")
               and (entry[2] is None or type(entry[2]) is int and 1 <= entry[2] <= NVR_LAYOUT_MOST_SQUARES) for entry in squares):
        return None
    numbered = [entry[2] for entry in squares if entry[2] is not None]
    if len({(entry[0], entry[1]) for entry in squares}) != len(squares) or len(set(numbered)) != len(numbered):
        return None
    return {"layout": value["layout"], "squares": [list(entry) for entry in squares], "page": page}


def auto_layout(highest: int) -> str:
    """The layout Auto picks for the highest square, as the gateway does."""
    return {1: "single", 2: "stacked_2", 3: "stacked_3", 4: "grid_2x2"}.get(highest, "grid_3x3")


def layout_squares(choice: dict[str, Any]) -> list[int]:
    """Every square a choice fills, in order, with an unnumbered one taking the lowest free square, as the gateway does."""
    taken = {entry[2] for entry in choice["squares"] if entry[2] is not None}
    free = 1
    for entry in choice["squares"]:
        if entry[2] is None:
            while free in taken:
                free += 1
            taken.add(free)
    return sorted(taken)


def layout_pages(choice: dict[str, Any]) -> int:
    """How many pages a choice shows: a page holding no camera is left out, as the gateway does."""
    squares = layout_squares(choice)
    if not squares:
        return 1
    per = NVR_LAYOUT_CELLS[auto_layout(squares[-1]) if choice["layout"] == "auto" else choice["layout"]]
    return len({ceil(square / per) for square in squares})


class NvrLayoutStore:
    """Keep every NVR's layout choice for one config entry, written on each change.

    One record per entry holds each NVR's choice by station serial. It is read
    once at setup, before the platforms, so the Layout camera and its selects
    start from the same choice, and written straight away on every change, so
    a power cut can't lose one. The record is removed with the entry.
    """

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Bind this entry's record, empty until loaded."""
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, storage_key(entry_id))
        self.choices: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Read the record, keeping each well-formed choice and ignoring the rest."""
        try:
            data = await self._store.async_load()
        except (HomeAssistantError, ValueError) as error:
            _LOGGER.warning("NVR layout choices could not be read and start empty: %s", error)
            return
        stations = data.get("stations") if isinstance(data, dict) else None
        if not isinstance(stations, dict):
            return
        for station, value in stations.items():
            choice = layout_choice(value)
            if isinstance(station, str) and choice is not None:
                self.choices[station] = choice

    async def async_save(self, station: str, choice: dict[str, Any]) -> None:
        """Keep one NVR's choice and write the record now."""
        self.choices[station] = {**choice, "squares": [list(entry) for entry in choice["squares"]]}
        await self._store.async_save({"stations": {serial: value for serial, value in self.choices.items()}})


def storage_key(entry_id: str) -> str:
    """The storage file name of one entry's layout choices."""
    return f"{DOMAIN}.nvr_layouts.{entry_id}"


async def async_remove_layout_store(hass: HomeAssistant, entry_id: str) -> None:
    """Remove one entry's layout choices with the entry."""
    await Store(hass, STORAGE_VERSION, storage_key(entry_id)).async_remove()
