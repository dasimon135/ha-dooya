"""A moving shutter updates the card, it does not rebuild it.

The position changes about once a second during a movement, and the card wrote
its whole body again each time. Every element was thrown away and built anew, so:

- the curtain's `transition: height .9s` never ran, since a new element has no
  previous height to glide from, and the drawing moved in steps;
- a slider being dragged was destroyed under the finger;
- the keyboard focus was lost at every step.

These run the shipped card under Node with a small DOM whose nodes have an
identity (``tests/card_dom_harness.js``), and are skipped when Node is not
installed. They show the algorithm on that DOM; a browser is the other half.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("card_dom_harness.js")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

ENTITY = "cover.terrasse"


def _state(state: str, position: int, **attributes) -> dict:
    return {
        "state": state,
        "attributes": {
            "current_position": position,
            "friendly_name": "Terrasse",
            **attributes,
        },
    }


def _run(states: list[dict], watch: list[str], **scenario) -> dict:
    out = subprocess.run(
        [
            NODE,
            str(HARNESS),
            json.dumps(
                {
                    "config": {"entity": ENTITY, **scenario.pop("config", {})},
                    "states": states,
                }
                | {"watch": watch}
                | scenario
            ),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    return json.loads(out.stdout)


def test_a_step_of_a_movement_keeps_the_elements_of_the_full_card() -> None:
    result = _run(
        [_state("opening", 40), _state("opening", 47)],
        [".curtain", "[data-slider]", ".stop", ".state"],
    )

    assert result["kept"] == {
        ".curtain": True,
        "[data-slider]": True,
        ".stop": True,
        ".state": True,
    }
    assert 'style="height:53%"' in result["html"]
    assert "47%" in result["html"]
    assert result["slider"] == "47"


def test_the_compact_bar_keeps_its_fill() -> None:
    result = _run(
        [_state("closing", 60), _state("closing", 52)],
        [".cfill"],
        config={"layout": "compact"},
    )

    assert result["kept"] == {".cfill": True}
    assert 'style="width:52%"' in result["html"]


def test_the_end_of_a_movement_is_shown_on_the_same_elements() -> None:
    """Classes and words change, the elements stay."""
    result = _run(
        [_state("opening", 99), _state("open", 100)],
        [".curtain", ".state"],
    )

    assert result["kept"] == {".curtain": True, ".state": True}
    assert 'class="curtain "' in result["html"]
    assert ">Open<" in result["html"]


def test_a_slider_being_dragged_is_left_where_the_finger_put_it() -> None:
    result = _run(
        [_state("opening", 40), _state("opening", 47)],
        ["[data-slider]"],
        slide=True,
    )

    assert result["kept"] == {"[data-slider]": True}
    assert result["slider"] == "33"


def test_a_change_of_shape_is_still_drawn() -> None:
    """Losing the position feature removes the slider: nothing may be left over."""
    result = _run(
        [
            _state("open", 60, supported_features=15),
            _state("open", 60, supported_features=11),
        ],
        [".stop"],
    )

    assert "data-slider" not in result["html"]
    assert 'data-act="stop"' in result["html"]


def test_the_registry_is_not_searched_again_at_every_update() -> None:
    """Looking for the favorite button walked every entity of the house, each
    time anything in Home Assistant changed state."""
    result = _run(
        [_state("opening", position) for position in range(40, 50)],
        [],
    )

    assert result["scans"] == 1
