"""Tests for the Dooya config flow (requires the HA test harness).

Skipped automatically when pytest-homeassistant-custom-component is not
installed (e.g. on Windows, where the harness cannot run).
"""

from __future__ import annotations

import asyncio
import sys

import pytest

if sys.platform == "win32":
    pytest.skip(
        "the Home Assistant test harness does not run on Windows",
        allow_module_level=True,
    )
pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dooya_rf.config_flow import (
    CONF_LEARN_ADDITIONAL,
    _validate_group_covers,
)
from custom_components.dooya_rf.const import (
    CONF_ADDITIONAL_REMOTES,
    CONF_CHANNEL,
    CONF_CHECK,
    CONF_COVER_NAME,
    CONF_DOOYA_ID,
    CONF_ESPHOME_DEVICE,
    CONF_GROUP_COVERS,
    CONF_IS_AWNING,
    CONF_IS_GROUP,
    CONF_REPEAT_COUNT,
    CONF_REPEAT_REMOTE,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
    DOMAIN,
    entry_value,
)

GATEWAY_SLUG = "volets-dooya-rf433"
GATEWAY_SERVICE = "volets_dooya_rf433_transmit_dooya"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Make custom_components/ visible to the test hass instance."""
    return


@pytest.fixture
def gateway_service(hass: HomeAssistant) -> list[dict]:
    """Register a fake ESPHome transmit service and record its calls."""
    calls: list[dict] = []

    @callback
    def _record(call) -> None:
        calls.append(dict(call.data))

    hass.services.async_register("esphome", GATEWAY_SERVICE, _record)
    return calls


async def test_user_flow_manual_happy_path(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Full user flow with manual entry creates a config entry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "method"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: 5,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Salon"
    assert result["data"] == {
        CONF_ESPHOME_DEVICE: GATEWAY_SLUG,
        CONF_DOOYA_ID: 0x00D1C917,
        CONF_CHANNEL: 5,
        CONF_CHECK: 1,
        CONF_COVER_NAME: "Salon",
        CONF_TRAVEL_TIME_UP: 20.0,
        CONF_TRAVEL_TIME_DOWN: 18.0,
        CONF_IS_AWNING: False,
    }


async def test_manual_entry_stores_additional_remotes(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Secondary remotes are stored separately from the main identity."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: 5,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
            CONF_ADDITIONAL_REMOTES: "00400A7E:241, 0x00ABCDEF:6",
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ADDITIONAL_REMOTES] == [
        {CONF_DOOYA_ID: 0x00400A7E, CONF_CHANNEL: 241},
        {CONF_DOOYA_ID: 0x00ABCDEF, CONF_CHANNEL: 6},
    ]


async def test_manual_entry_rejects_an_invalid_remote_list(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A malformed remote list is shown on the field, not silently dropped."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: 5,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
            CONF_ADDITIONAL_REMOTES: "not-a-remote",
        },
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ADDITIONAL_REMOTES: "invalid_additional_remotes"}


async def test_manual_entry_rejects_the_main_remote_as_secondary(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Listing the main remote twice would double-count its presses."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: 5,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
            CONF_ADDITIONAL_REMOTES: "0x00D1C917:5",
        },
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ADDITIONAL_REMOTES: "duplicate_remote"}


async def test_user_step_lists_the_detected_devices(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """The first step names the nodes it found, so the user can copy one."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["description_placeholders"]["detected"] == GATEWAY_SLUG


async def test_user_step_placeholder_stays_locale_neutral(
    hass: HomeAssistant,
) -> None:
    """With no node found, the placeholder must not carry a word.

    It is interpolated into a sentence Home Assistant has already translated,
    so any word here is wrong in every language but its own — a hardcoded
    French "aucun" used to be shown to English users. Asserting that the value
    contains no letters is what actually pins the invariant: a future
    translated word cannot slip back in unnoticed.
    """
    # No `gateway_service` fixture: nothing exposes a transmit_dooya action.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    detected = result["description_placeholders"]["detected"]
    assert detected == "0"
    assert not any(char.isalpha() for char in detected)


async def test_user_step_rejects_unknown_device(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """An ESPHome device without a transmit service is rejected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: "does-not-exist"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {CONF_ESPHOME_DEVICE: "unknown_esphome_device"}


async def test_manual_step_rejects_invalid_dooya_id(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A non-hexadecimal identifier shows an error on the manual step."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon",
            CONF_DOOYA_ID: "NOT-HEX",
            CONF_CHANNEL: 5,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    assert result["errors"] == {CONF_DOOYA_ID: "invalid_dooya_id"}


async def test_reconfigure_updates_entry(
    hass: HomeAssistant,
    gateway_service: list[dict],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The reconfigure step fixes the shutter identity in place."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Salon",
        data={
            CONF_ESPHOME_DEVICE: GATEWAY_SLUG,
            CONF_DOOYA_ID: 0x00D1C917,
            CONF_CHANNEL: 5,
            CONF_CHECK: 1,
            CONF_COVER_NAME: "Salon",
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon gauche",
            CONF_DOOYA_ID: "ABCDEF",
            CONF_CHANNEL: 7,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.title == "Salon gauche"
    assert entry.data[CONF_DOOYA_ID] == 0xABCDEF
    assert entry.data[CONF_CHANNEL] == 7
    assert entry.data[CONF_COVER_NAME] == "Salon gauche"
    # Travel times are untouched by a reconfigure.
    assert entry.data[CONF_TRAVEL_TIME_UP] == 20.0

    # The update listener reloaded the entry: the running cover is the new one.
    assert entry.runtime_data.cover._channel == 7
    # ... and only the listener did. Asking for a second reload on top of it is
    # reported by Home Assistant, and breaks in 2026.12.
    assert "should use it for scheduling a reload" not in caplog.text

    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_manual_step_rejects_oversized_dooya_id(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """An id wider than 24 bits is rejected instead of being truncated."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Salon",
            CONF_DOOYA_ID: "FFFFFFFFFF",  # 40 bits
            CONF_CHANNEL: 5,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_DOOYA_ID: "invalid_dooya_id"}


async def _run_manual_flow(
    hass: HomeAssistant, dooya_id: str, channel: int, name: str
) -> dict:
    """Drive the manual flow to completion and return the final result."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: name,
            CONF_DOOYA_ID: dooya_id,
            CONF_CHANNEL: channel,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    await hass.async_block_till_done()
    return result


async def test_same_shutter_cannot_be_added_twice(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Two entries for one shutter would fight over the position estimate."""
    first = await _run_manual_flow(hass, "D1C917", 5, "Salon")
    assert first["type"] is FlowResultType.CREATE_ENTRY

    second = await _run_manual_flow(hass, "D1C917", 5, "Salon (doublon)")
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_configured"


async def test_broadcast_channel_coexists_with_per_channel_entry(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Channel 0 is a different shutter identity, not a duplicate."""
    first = await _run_manual_flow(hass, "D1C917", 5, "Salon")
    assert first["type"] is FlowResultType.CREATE_ENTRY

    broadcast = await _run_manual_flow(hass, "D1C917", 0, "All shutters")
    assert broadcast["type"] is FlowResultType.CREATE_ENTRY


async def test_reconfigure_refuses_to_collide_with_another_entry(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Editing an entry onto another entry's identity is refused."""
    assert (await _run_manual_flow(hass, "D1C917", 5, "Salon"))[
        "type"
    ] is FlowResultType.CREATE_ENTRY
    assert (await _run_manual_flow(hass, "D1C917", 6, "Cuisine"))[
        "type"
    ] is FlowResultType.CREATE_ENTRY

    cuisine = next(
        e for e in hass.config_entries.async_entries(DOMAIN) if e.title == "Cuisine"
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": cuisine.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_COVER_NAME: "Cuisine", CONF_DOOYA_ID: "D1C917", CONF_CHANNEL: 5},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_DOOYA_ID: "duplicate_shutter"}
    # The entry is untouched.
    assert cuisine.data[CONF_CHANNEL] == 6


async def test_reconfigure_keeping_own_identity_is_allowed(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Renaming without changing id/channel must not self-collide."""
    assert (await _run_manual_flow(hass, "D1C917", 5, "Salon"))[
        "type"
    ] is FlowResultType.CREATE_ENTRY
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_COVER_NAME: "Salon gauche", CONF_DOOYA_ID: "D1C917", CONF_CHANNEL: 5},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_COVER_NAME] == "Salon gauche"


async def test_manual_step_accepts_channel_above_16(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Channels above 16 are legal: the frame carries the channel on 8 bits.

    Reported in issue #18 by a user whose remotes start at channel 81.
    """
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Chambre",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: 81,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_CHANNEL] == 81


@pytest.mark.parametrize("channel", [0, 255])
async def test_manual_step_accepts_full_8_bit_channel_range(
    hass: HomeAssistant, gateway_service: list[dict], channel: int
) -> None:
    """Both ends of the 8-bit field are valid: 0 is broadcast, 255 is the max."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: f"Volet {channel}",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: channel,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_CHANNEL] == channel


async def test_manual_step_rejects_channel_above_255(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A channel wider than the 8-bit field cannot be transmitted."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )

    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_COVER_NAME: "Trop haut",
                CONF_DOOYA_ID: "00D1C917",
                CONF_CHANNEL: 256,
                CONF_TRAVEL_TIME_UP: 20.0,
                CONF_TRAVEL_TIME_DOWN: 18.0,
            },
        )


async def test_reconfigure_accepts_channel_above_16(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Reconfiguring onto a channel above 16 must work too (issue #18)."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Chambre",
        data={
            CONF_ESPHOME_DEVICE: GATEWAY_SLUG,
            CONF_DOOYA_ID: 0x00D1C917,
            CONF_CHANNEL: 5,
            CONF_CHECK: 1,
            CONF_COVER_NAME: "Chambre",
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": config_entries.SOURCE_RECONFIGURE,
            "entry_id": entry.entry_id,
        },
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Chambre",
            CONF_DOOYA_ID: "00D1C917",
            CONF_CHANNEL: 200,
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_CHANNEL] == 200

    assert await hass.config_entries.async_unload(entry.entry_id)


# ---- options: the remote's common button (issue #33) ---------------------

OPTIONS_BASE = {
    CONF_ESPHOME_DEVICE: GATEWAY_SLUG,
    CONF_TRAVEL_TIME_UP: 20.0,
    CONF_TRAVEL_TIME_DOWN: 20.0,
    CONF_REPEAT_COUNT: 1,
}


async def _add_cover(
    hass: HomeAssistant,
    *,
    channel: int,
    name: str,
    options: dict | None = None,
    dooya_id: int = 0xD1C917,
) -> MockConfigEntry:
    """Add and set up one shutter of the D1C917 remote."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=name,
        data={
            CONF_ESPHOME_DEVICE: GATEWAY_SLUG,
            CONF_DOOYA_ID: dooya_id,
            CONF_CHANNEL: channel,
            CONF_CHECK: 1,
            CONF_COVER_NAME: name,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 20.0,
        },
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _choose_group_covers(
    hass: HomeAssistant, result: dict, selected: list[str]
) -> dict:
    """Submit the follow-up step shown for a group."""
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "group_covers"
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_GROUP_COVERS: selected}
    )


async def _manual_flow_result(
    hass: HomeAssistant,
    *,
    name: str,
    channel: int,
    extra: dict | None = None,
) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    payload = {
        CONF_COVER_NAME: name,
        CONF_DOOYA_ID: "D1C917",
        CONF_CHANNEL: channel,
        CONF_TRAVEL_TIME_UP: 20.0,
        CONF_TRAVEL_TIME_DOWN: 20.0,
    }
    if extra:
        payload.update(extra)
    group_covers = payload.pop(CONF_GROUP_COVERS, None)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], payload)
    if result.get("step_id") == "group_covers":
        assert group_covers is not None
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_GROUP_COVERS: group_covers}
        )
    await hass.async_block_till_done()
    return result


async def test_options_can_mark_a_cover_as_the_common_button(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """The group role is declared here rather than inferred from channel 0."""
    entry = await _add_cover(hass, channel=80, name="All shutters")

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_IS_GROUP: True}
    )
    result = await _choose_group_covers(hass, result, [])
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_IS_GROUP] is True


async def test_options_offer_to_repeat_the_remote_off_by_default(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """The repeater is opt-in, per cover (issue #19)."""
    entry = await _add_cover(hass, channel=5, name="Salon")

    result = await hass.config_entries.options.async_init(entry.entry_id)
    field = next(
        key for key in result["data_schema"].schema if key == CONF_REPEAT_REMOTE
    )
    assert field.default() is False

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_REPEAT_REMOTE: True}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_REPEAT_REMOTE] is True


async def test_options_refuse_a_second_common_button_on_one_remote(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Two flagged covers would make the group channel depend on entry order."""
    await _add_cover(
        hass, channel=80, name="All shutters", options={CONF_IS_GROUP: True}
    )
    other = await _add_cover(hass, channel=5, name="Salon")

    result = await hass.config_entries.options.async_init(other.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_IS_GROUP: True}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_IS_GROUP: "duplicate_group"}


async def test_manual_entry_can_select_which_covers_a_group_drives(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    salon = await _add_cover(hass, channel=5, name="Salon")
    await _add_cover(hass, channel=6, name="Cuisine")

    result = await _manual_flow_result(
        hass,
        name="All shutters",
        channel=80,
        extra={CONF_IS_GROUP: True, CONF_GROUP_COVERS: [salon.entry_id]},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_IS_GROUP] is True
    assert result["data"][CONF_GROUP_COVERS] == [salon.entry_id]


async def test_manual_entry_leaves_all_covers_unrestricted(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    salon = await _add_cover(hass, channel=5, name="Salon")
    cuisine = await _add_cover(hass, channel=6, name="Cuisine")

    result = await _manual_flow_result(
        hass,
        name="All shutters",
        channel=80,
        extra={
            CONF_IS_GROUP: True,
            CONF_GROUP_COVERS: [salon.entry_id, cuisine.entry_id],
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_GROUP_COVERS not in result["data"]


async def test_manual_entry_can_create_a_group_with_no_covers(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    salon = await _add_cover(hass, channel=5, name="Salon")

    result = await _manual_flow_result(
        hass,
        name="All shutters",
        channel=80,
        extra={CONF_IS_GROUP: True, CONF_GROUP_COVERS: []},
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_GROUP_COVERS] == []
    assert salon.entry_id not in result["data"][CONF_GROUP_COVERS]


async def test_manual_entry_accepts_a_cover_reached_through_an_extra_remote(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    await _add_cover(hass, channel=5, name="Salon")
    garage = await _add_cover(hass, channel=7, name="Garage", dooya_id=0xABCDEF)

    result = await _manual_flow_result(
        hass,
        name="All shutters",
        channel=80,
        extra={
            CONF_ADDITIONAL_REMOTES: "ABCDEF:6",
            CONF_IS_GROUP: True,
            CONF_GROUP_COVERS: [garage.entry_id],
        },
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_GROUP_COVERS] == [garage.entry_id]


async def test_manual_entry_refuses_a_second_common_button(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    await _add_cover(
        hass, channel=80, name="All shutters", options={CONF_IS_GROUP: True}
    )

    result = await _manual_flow_result(
        hass,
        name="Another group",
        channel=6,
        extra={CONF_IS_GROUP: True},
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_IS_GROUP: "duplicate_group"}


async def test_options_can_limit_the_common_button_to_selected_covers(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    salon = await _add_cover(hass, channel=5, name="Salon")
    await _add_cover(hass, channel=6, name="Cuisine")
    group = await _add_cover(hass, channel=80, name="All shutters")

    result = await hass.config_entries.options.async_init(group.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_IS_GROUP: True}
    )
    result = await _choose_group_covers(hass, result, [salon.entry_id])
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert group.options[CONF_GROUP_COVERS] == [salon.entry_id]


async def test_options_group_covers_include_a_cover_from_an_additional_remote(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    await _add_cover(hass, channel=5, name="Salon")
    garage = await _add_cover(hass, channel=7, name="Garage", dooya_id=0xABCDEF)
    group = await _add_cover(hass, channel=80, name="All shutters")

    result = await hass.config_entries.options.async_init(group.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **OPTIONS_BASE,
            CONF_IS_GROUP: True,
            CONF_ADDITIONAL_REMOTES: "ABCDEF:6",
        },
    )
    result = await _choose_group_covers(hass, result, [garage.entry_id])
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert group.options[CONF_GROUP_COVERS] == [garage.entry_id]


async def test_options_can_clear_the_common_button_selection(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    await _add_cover(hass, channel=5, name="Salon")
    group = await _add_cover(hass, channel=80, name="All shutters")

    result = await hass.config_entries.options.async_init(group.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_IS_GROUP: True}
    )
    result = await _choose_group_covers(hass, result, [])
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert group.options[CONF_GROUP_COVERS] == []


async def test_options_store_none_when_all_covers_are_selected(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    salon = await _add_cover(hass, channel=5, name="Salon")
    cuisine = await _add_cover(hass, channel=6, name="Cuisine")
    group = await _add_cover(
        hass,
        channel=80,
        name="All shutters",
        options={CONF_IS_GROUP: True, CONF_GROUP_COVERS: [salon.entry_id]},
    )
    hass.config_entries.async_update_entry(
        group,
        data={**group.data, CONF_GROUP_COVERS: [salon.entry_id]},
    )

    result = await hass.config_entries.options.async_init(group.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_IS_GROUP: True}
    )
    result = await _choose_group_covers(
        hass, result, [salon.entry_id, cuisine.entry_id]
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert group.options[CONF_GROUP_COVERS] is None
    assert entry_value(group, CONF_GROUP_COVERS, "fallback") is None


def test_group_cover_validation_keeps_a_clean_selection() -> None:
    selected, errors = _validate_group_covers(["a", "b", "a"], {"a": "A", "b": "B"})

    assert selected == ["a", "b"]
    assert errors == {}

    selected, errors = _validate_group_covers(["a", "missing"], {"a": "A"})

    assert selected == []
    assert errors == {CONF_GROUP_COVERS: "invalid_group_covers"}

    selected, errors = _validate_group_covers("a", {"a": "A"})

    assert selected == []
    assert errors == {CONF_GROUP_COVERS: "invalid_group_covers"}


async def test_options_store_and_show_additional_remotes(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """The options field edits secondary remotes without touching the main one."""
    entry = await _add_cover(hass, channel=5, name="Salon")

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {**OPTIONS_BASE, CONF_ADDITIONAL_REMOTES: "00400A7E:241"},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ADDITIONAL_REMOTES] == [
        {CONF_DOOYA_ID: 0x00400A7E, CONF_CHANNEL: 241}
    ]
    assert CONF_LEARN_ADDITIONAL not in entry.options
    assert entry.data[CONF_DOOYA_ID] == 0xD1C917

    result = await hass.config_entries.options.async_init(entry.entry_id)
    field = next(
        key for key in result["data_schema"].schema if key == CONF_ADDITIONAL_REMOTES
    )
    assert field.default() == "400A7E:241"


async def test_options_can_clear_additional_remotes(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """An empty options field removes secondary remotes inherited from data."""
    entry = await _add_cover(hass, channel=5, name="Salon")
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_ADDITIONAL_REMOTES: [{CONF_DOOYA_ID: 0x00400A7E, CONF_CHANNEL: 241}],
        },
    )

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_ADDITIONAL_REMOTES: ""}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ADDITIONAL_REMOTES] == []


async def test_a_secondary_remote_cannot_be_reused_by_another_shutter(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Conflict detection covers every remote in an entry, not just the main one."""
    existing = await _add_cover(hass, channel=5, name="Salon")
    hass.config_entries.async_update_entry(
        existing,
        data={
            **existing.data,
            CONF_ADDITIONAL_REMOTES: [{CONF_DOOYA_ID: 0x00400A7E, CONF_CHANNEL: 241}],
        },
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "manual"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_COVER_NAME: "Cuisine",
            CONF_DOOYA_ID: "00D1C918",
            CONF_CHANNEL: 6,
            CONF_TRAVEL_TIME_UP: 20.0,
            CONF_TRAVEL_TIME_DOWN: 18.0,
            CONF_ADDITIONAL_REMOTES: "00400A7E:241",
        },
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ADDITIONAL_REMOTES: "duplicate_shutter"}


# ---- automatic detection from the remote ---------------------------------


async def _start_learning(hass: HomeAssistant) -> dict:
    """Walk the user flow up to the listening step."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ESPHOME_DEVICE: GATEWAY_SLUG}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"method": "learn"}
    )
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "learn"
    return result


async def test_learn_reads_the_remote(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A frame heard while listening moves the flow on to the confirm step."""
    result = await _start_learning(hass)
    # Not async_block_till_done(): it would wait out the whole listening window.
    await asyncio.sleep(0)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00D1C917", "channel": 5, "button": 1, "check": 1},
    )
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["channel"] == "5"


async def test_learn_ignores_a_mis_decoded_frame(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """Learning waits for a clean frame rather than store a corrupted id.

    Issue #19: a weak remote produced `id=00B03AB9 btn=1 chk=15` next to the
    real `id=00B032B9 btn=1 chk=1` — one bit off, and an id that no shutter
    would ever answer.
    """
    result = await _start_learning(hass)
    await asyncio.sleep(0)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00B03AB9", "channel": 80, "button": 1, "check": 15},
    )
    await asyncio.sleep(0.1)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00B032B9", "channel": 80, "button": 1, "check": 1},
    )
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    # The clean frame, not the one with the flipped bit (0x00B03AB9).
    assert result["description_placeholders"]["dooya_id"] == "0xB032B9"


async def test_learn_timeout_offers_a_retry(
    hass: HomeAssistant,
    gateway_service: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Silence during the listening window ends on the retry form.

    The step used to return that form straight from the progress step, which
    the flow manager forbids: it raised in a background task and the dialog
    stayed on its spinner, with neither a retry nor manual entry on offer.
    """
    monkeypatch.setattr(
        "custom_components.dooya_rf.config_flow.LEARN_TIMEOUT_SEC", 0.05
    )
    result = await _start_learning(hass)

    await asyncio.sleep(0.2)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "learn_retry"
    assert result["errors"] == {"base": "learn_timeout"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"skip": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"


async def _start_additional_learning(
    hass: HomeAssistant, entry: MockConfigEntry
) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**OPTIONS_BASE, CONF_LEARN_ADDITIONAL: True}
    )
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["step_id"] == "learn_additional"
    return result


async def test_options_can_learn_an_additional_remote(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A heard remote is offered for addition to the current shutter."""
    entry = await _add_cover(hass, channel=5, name="Salon")
    result = await _start_additional_learning(hass, entry)
    await asyncio.sleep(0)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00400A7E", "channel": 241, "button": 3, "check": 3},
    )
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "learn_additional_confirm"
    assert result["description_placeholders"]["dooya_id"] == "0x400A7E"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"add": True}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ADDITIONAL_REMOTES] == [
        {CONF_DOOYA_ID: 0x00400A7E, CONF_CHANNEL: 241}
    ]
    assert CONF_LEARN_ADDITIONAL not in entry.options


async def test_options_learning_waits_for_a_consistent_frame(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A mis-decoded frame is not offered as an additional remote.

    The cover ignores such frames, so the id it carries would be stored and
    then never move the position.
    """
    entry = await _add_cover(hass, channel=5, name="Salon")
    result = await _start_additional_learning(hass, entry)
    await asyncio.sleep(0)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00B03AB9", "channel": 80, "button": 1, "check": 15},
    )
    await asyncio.sleep(0.1)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00B032B9", "channel": 80, "button": 1, "check": 1},
    )
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "learn_additional_confirm"
    # The clean frame, not the one with the flipped bit (0x00B03AB9).
    assert result["description_placeholders"]["dooya_id"] == "0xB032B9"


async def test_options_learning_refuses_the_main_remote(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """The main remote cannot be stored as its own secondary."""
    entry = await _add_cover(hass, channel=5, name="Salon")
    result = await _start_additional_learning(hass, entry)
    await asyncio.sleep(0)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00D1C917", "channel": 5, "button": 1, "check": 1},
    )
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(result["flow_id"])
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"add": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ADDITIONAL_REMOTES: "duplicate_remote"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"add": False}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ADDITIONAL_REMOTES] == []


async def test_options_learning_refuses_a_remote_from_another_shutter(
    hass: HomeAssistant, gateway_service: list[dict]
) -> None:
    """A detected remote already claimed elsewhere cannot be reused."""
    other = await _add_cover(hass, channel=5, name="Other")
    hass.config_entries.async_update_entry(
        other,
        data={
            **other.data,
            CONF_DOOYA_ID: 0x00400A7E,
            CONF_CHANNEL: 241,
        },
    )
    entry = await _add_cover(hass, channel=6, name="Salon")
    result = await _start_additional_learning(hass, entry)
    await asyncio.sleep(0)

    hass.bus.async_fire(
        "esphome.dooya_received",
        {"id": "00400A7E", "channel": 241, "button": 1, "check": 1},
    )
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(result["flow_id"])
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"add": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_ADDITIONAL_REMOTES: "duplicate_shutter"}


async def test_options_learning_timeout_can_save_other_settings(
    hass: HomeAssistant,
    gateway_service: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Silence offers a retry, and skipping still saves the edited options."""
    monkeypatch.setattr(
        "custom_components.dooya_rf.config_flow.LEARN_TIMEOUT_SEC", 0.05
    )
    entry = await _add_cover(hass, channel=5, name="Salon")
    result = await _start_additional_learning(hass, entry)

    await asyncio.sleep(0.2)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "learn_additional_retry"
    assert result["errors"] == {"base": "learn_timeout"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"skip": True}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ADDITIONAL_REMOTES] == []
    assert entry.options[CONF_TRAVEL_TIME_UP] == 20.0
