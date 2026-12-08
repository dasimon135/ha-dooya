"""Config flow for the Dooya RF Covers integration."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
import logging
from typing import Any

from homeassistant.config_entries import (
    SOURCE_IMPORT,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
import voluptuous as vol

from .const import (
    BROADCAST_CHANNEL,
    CONF_ADDITIONAL_REMOTES,
    CONF_CHANNEL,
    CONF_CHECK,
    CONF_COVER_NAME,
    CONF_DOOYA_ID,
    CONF_ESPHOME_DEVICE,
    CONF_FAVORITE_POSITION,
    CONF_GROUP_COVERS,
    CONF_INVERT_DIRECTION,
    CONF_IS_AWNING,
    CONF_IS_GROUP,
    CONF_LEGACY_ENTRY_ID,
    CONF_REPEAT_COUNT,
    CONF_REPEAT_REMOTE,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
    DEFAULT_CHANNEL,
    DEFAULT_REPEAT_COUNT,
    DEFAULT_TRAVEL_TIME_DOWN,
    DEFAULT_TRAVEL_TIME_UP,
    DOMAIN,
    EVENT_DOOYA_RECEIVED,
    LEGACY_DOMAIN,
    MAX_CHANNEL,
    TRANSMIT_SERVICE_SUFFIX,
    entry_value,
    is_group_entry,
)
from .dooya_protocol import (
    BUTTON_UP,
    MAX_DOOYA_ID,
    DooyaData,
    check_for_button,
    is_frame_consistent,
)
from .legacy import (
    async_legacy_installed,
    async_remove_legacy_installed,
    legacy_entries,
)
from .remotes import (
    DooyaRemote,
    RemoteListError,
    conflicting_entry_for_remotes,
    entry_remotes,
    format_remote_list,
    parse_remote_text,
)

# Maximum time spent listening for a remote in learn mode (seconds)
_LOGGER = logging.getLogger(__name__)
LEARN_TIMEOUT_SEC = 30
CONF_LEARN_ADDITIONAL = "learn_additional"


def _parse_dooya_id(raw: str) -> int:
    """Parse a hexadecimal remote id, rejecting anything wider than 24 bits.

    The id field of a Dooya frame is 24 bits: a wider value would be silently
    truncated by the encoder on the ESP32 and the node would transmit a
    different remote id than the one shown in the UI.
    """
    value = int(raw, 16)
    if not 0 <= value <= MAX_DOOYA_ID:
        raise ValueError(f"dooya id {value:X} does not fit in 24 bits")
    return value


def _validate_additional_remotes(
    raw: Any,
    primary_id: int,
    primary_channel: int,
    entries: Iterable[ConfigEntry],
    *,
    ignore_entry_id: str | None = None,
) -> tuple[list[dict[str, int]], dict[str, str]]:
    try:
        remotes = parse_remote_text(raw)
    except RemoteListError as err:
        return [], {CONF_ADDITIONAL_REMOTES: err.reason}

    primary = DooyaRemote(primary_id, primary_channel)
    if primary in remotes:
        return [], {CONF_ADDITIONAL_REMOTES: "duplicate_remote"}

    if conflicting_entry_for_remotes(entries, remotes, ignore_entry_id=ignore_entry_id):
        return [], {CONF_ADDITIONAL_REMOTES: "duplicate_shutter"}

    return [
        {CONF_DOOYA_ID: remote.id, CONF_CHANNEL: remote.channel} for remote in remotes
    ], {}


def _group_cover_candidates(
    hass: HomeAssistant,
    dooya_ids: set[int],
    *,
    ignore_entry_id: str | None = None,
) -> dict[str, str]:
    candidates: dict[str, str] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == ignore_entry_id or is_group_entry(entry):
            continue
        if not dooya_ids & {remote.id for remote in entry_remotes(entry)}:
            continue
        name = entry_value(entry, CONF_COVER_NAME, entry.title)
        remote_id = int(entry_value(entry, CONF_DOOYA_ID, 0))
        channel = int(entry_value(entry, CONF_CHANNEL, DEFAULT_CHANNEL))
        candidates[entry.entry_id] = f"{name} ({remote_id:06X}/{channel})"
    return dict(sorted(candidates.items(), key=lambda item: item[1]))


def _validate_group_covers(
    raw: Any, candidates: dict[str, str]
) -> tuple[list[str], dict[str, str]]:
    if not isinstance(raw, list):
        return [], {CONF_GROUP_COVERS: "invalid_group_covers"}
    selected = list(dict.fromkeys(raw))
    if any(entry_id not in candidates for entry_id in selected):
        return [], {CONF_GROUP_COVERS: "invalid_group_covers"}
    return selected, {}


def _group_covers_schema(
    candidates: dict[str, str], current: list[str] | None = None
) -> vol.Schema:
    """Schema for the follow-up step choosing the covers a group drives."""
    default = (
        [entry_id for entry_id in current if entry_id in candidates]
        if current is not None
        else list(candidates)
    )
    return vol.Schema(
        {vol.Required(CONF_GROUP_COVERS, default=default): cv.multi_select(candidates)}
    )


def _other_group_entry(
    entries: Iterable[ConfigEntry],
    dooya_ids: set[int],
    *,
    ignore_entry_id: str | None = None,
) -> ConfigEntry | None:
    for entry in entries:
        if entry.entry_id == ignore_entry_id or not is_group_entry(entry):
            continue
        if dooya_ids & {remote.id for remote in entry_remotes(entry)}:
            return entry
    return None


def _confirm_schema() -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_COVER_NAME): str,
            vol.Required(
                CONF_TRAVEL_TIME_UP,
                default=DEFAULT_TRAVEL_TIME_UP,
            ): vol.All(vol.Coerce(float), vol.Range(min=1, max=240)),
            vol.Required(
                CONF_TRAVEL_TIME_DOWN,
                default=DEFAULT_TRAVEL_TIME_DOWN,
            ): vol.All(vol.Coerce(float), vol.Range(min=1, max=240)),
            vol.Optional(CONF_IS_AWNING, default=False): bool,
            vol.Optional(CONF_INVERT_DIRECTION, default=False): bool,
            vol.Optional(CONF_IS_GROUP, default=False): bool,
            vol.Optional(CONF_ADDITIONAL_REMOTES, default=""): str,
        }
    )


def _legacy_unique_id(old: ConfigEntry) -> str:
    """The unique id an old entry keeps; computed for one that never got any."""
    return old.unique_id or shutter_unique_id(
        int(old.data[CONF_DOOYA_ID]), int(old.data.get(CONF_CHANNEL, DEFAULT_CHANNEL))
    )


def shutter_unique_id(dooya_id: int, channel: int) -> str:
    """Return the unique id identifying one physical shutter.

    Keyed on id + channel, not id alone: the broadcast channel 0 legitimately
    coexists with the per-channel entries of the same remote.
    """
    return f"{dooya_id:06X}_{channel}"


def _list_transmit_devices(hass) -> list[str]:
    """List ESPHome devices exposing a transmit_dooya service."""
    esphome_services = hass.services.async_services().get("esphome", {})
    devices = []
    for service_name in esphome_services:
        if service_name.endswith(TRANSMIT_SERVICE_SUFFIX):
            devices.append(
                service_name[: -len(TRANSMIT_SERVICE_SUFFIX)].replace("_", "-")
            )
    return sorted(devices)


async def _async_wait_for_dooya_signal(
    hass: HomeAssistant, *, require_consistent_check: bool = True
) -> DooyaData | None:
    """Listen for the HA event ESPHome fires when it receives a Dooya frame."""
    result: DooyaData | None = None
    event_received = asyncio.Event()

    @callback
    def _handle_event(event: Any) -> None:
        nonlocal result
        data = event.data
        try:
            learned = DooyaData(
                id=int(data["id"], 16)
                if isinstance(data["id"], str)
                else int(data["id"]),
                channel=int(data["channel"]),
                button=int(data["button"]),
                check=int(data["check"]),
            )
        except (KeyError, ValueError, TypeError):
            return

        if require_consistent_check and not is_frame_consistent(
            learned.button, learned.check
        ):
            _LOGGER.debug(
                "Ignoring a mis-decoded frame while learning "
                "(id=%06X, button=%d, check=%d)",
                learned.id,
                learned.button,
                learned.check,
            )
            return

        result = learned
        event_received.set()

    unsubscribe = hass.bus.async_listen(EVENT_DOOYA_RECEIVED, _handle_event)

    try:
        await asyncio.wait_for(event_received.wait(), timeout=LEARN_TIMEOUT_SEC)
    except TimeoutError:
        return None
    finally:
        unsubscribe()

    return result


class DooyaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Config flow adding one Dooya shutter."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> DooyaOptionsFlow:
        """Return the options flow for an existing entry."""
        return DooyaOptionsFlow(config_entry)

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._learned_data: DooyaData | None = None
        self._esphome_device: str = ""
        self._learn_task: asyncio.Task[DooyaData | None] | None = None
        self._pending_create: dict[str, Any] | None = None
        self._group_candidates: dict[str, str] | None = None

    def _available_esphome_devices(self) -> list[str]:
        """List the ESPHome devices exposing a transmit_dooya service."""
        return _list_transmit_devices(self.hass)

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Bring one entry over from the old `dooya` domain (see legacy.py).

        The new entry carries the old one's id; its setup adopts the registry rows
        and then removes the old entry.
        """
        old = self.hass.config_entries.async_get_entry(
            import_data[CONF_LEGACY_ENTRY_ID]
        )
        if old is None or old.domain != LEGACY_DOMAIN:
            return self.async_abort(reason="legacy_gone")
        # Created at the current version, an entry from a newer schema would be
        # read as this one: refuse rather than misread it.
        if old.version > self.VERSION:
            return self.async_abort(reason="legacy_too_new")
        await self.async_set_unique_id(_legacy_unique_id(old))
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=old.title,
            data={**old.data, CONF_LEGACY_ENTRY_ID: old.entry_id},
            options=dict(old.options),
        )

    async def async_step_legacy_installed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The previous version is still installed and running: remove it first."""
        if user_input is not None:
            if not await async_remove_legacy_installed(self.hass):
                return self.async_abort(reason="legacy_not_removed")
            return self.async_abort(reason="restart_to_finish")
        return self.async_show_form(
            step_id="legacy_installed",
            description_placeholders={
                "count": str(len(legacy_entries(self.hass))),
                "path": f"custom_components/{LEGACY_DOMAIN}",
            },
        )

    async def async_step_import_legacy(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to bring the previous version's covers over."""
        pending = legacy_entries(self.hass)
        if user_input is None:
            return self.async_show_form(
                step_id="import_legacy",
                description_placeholders={
                    "covers": ", ".join(e.title for e in pending)
                },
            )
        if not pending:
            return self.async_abort(reason="legacy_gone")
        # This flow carries the first; the rest get flows of their own. The first one
        # coming over sets the integration up, and async_setup then starts a flow for
        # every cover not yet claimed -- this one included. Its unique id is taken
        # BEFORE anything starts, so that duplicate is the flow that aborts, not this
        # one (in ha-rf-fan it did, as already_in_progress, while the id was taken
        # last).
        await self.async_set_unique_id(_legacy_unique_id(pending[0]))
        self._abort_if_unique_id_configured()
        for old in pending[1:]:
            self.hass.async_create_task(
                self.hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": SOURCE_IMPORT},
                    data={CONF_LEGACY_ENTRY_ID: old.entry_id},
                )
            )
        return await self.async_step_import({CONF_LEGACY_ENTRY_ID: pending[0].entry_id})

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: name the transmitting ESPHome device."""
        if user_input is None and legacy_entries(self.hass):
            if await async_legacy_installed(self.hass):
                return await self.async_step_legacy_installed()
            return await self.async_step_import_legacy()
        errors: dict[str, str] = {}
        available_devices = self._available_esphome_devices()
        default_device = available_devices[0] if len(available_devices) == 1 else ""

        if user_input is not None:
            selected_device = user_input.get(CONF_ESPHOME_DEVICE, "").strip()
            if not selected_device and len(available_devices) == 1:
                selected_device = available_devices[0]

            if not selected_device:
                if len(available_devices) > 1:
                    errors[CONF_ESPHOME_DEVICE] = "required_esphome_device"
                else:
                    errors[CONF_ESPHOME_DEVICE] = "unknown_esphome_device"
            elif selected_device not in available_devices:
                errors[CONF_ESPHOME_DEVICE] = "unknown_esphome_device"
            else:
                self._esphome_device = selected_device
                return await self.async_step_method()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_ESPHOME_DEVICE, default=default_device): str,
                }
            ),
            description_placeholders={
                # Locale-neutral on purpose. This value is interpolated into a
                # sentence Home Assistant has already translated, so any word
                # put here is wrong in every language but the one it is written
                # in — which is how a hardcoded French "aucun" ended up being
                # shown to English users. "0" reads correctly after both
                # "found:" and "détecté(s) :".
                "detected": ", ".join(available_devices) if available_devices else "0",
            },
            errors=errors,
        )

    async def async_step_method(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2: choose between automatic learning and manual entry."""
        if user_input is not None:
            if user_input["method"] == "manual":
                return await self.async_step_manual()
            return await self.async_step_learn()

        return self.async_show_form(
            step_id="method",
            data_schema=vol.Schema(
                {
                    vol.Required("method", default="manual"): vol.In(
                        {
                            "manual": "manual",
                            "learn": "learn",
                        }
                    ),
                }
            ),
        )

    async def async_step_learn(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3a: start listening for a remote straight away."""
        if self._learn_task is None:
            self._learn_task = self.hass.async_create_task(
                _async_wait_for_dooya_signal(self.hass)
            )

        if not self._learn_task.done():
            return self.async_show_progress(
                step_id="learn",
                progress_action="listen_remote",
                progress_task=self._learn_task,
                description_placeholders={"timeout": str(LEARN_TIMEOUT_SEC)},
            )

        learned = self._learn_task.result()
        self._learn_task = None

        if learned is None:
            # A progress step may only hand over to "progress done": returning
            # the retry form from here makes the flow manager raise, and the
            # dialog stays on its spinner for good.
            return self.async_show_progress_done(next_step_id="learn_retry")

        self._learned_data = learned
        return self.async_show_progress_done(next_step_id="confirm")

    async def async_step_learn_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer another attempt, or manual entry, after a learn timeout."""
        if user_input is not None:
            if user_input.get("skip"):
                return await self.async_step_manual()
            return await self.async_step_learn()

        return self.async_show_form(
            step_id="learn_retry",
            data_schema=vol.Schema(
                {
                    vol.Optional("skip", default=False): bool,
                }
            ),
            description_placeholders={"timeout": str(LEARN_TIMEOUT_SEC)},
            errors={"base": "learn_timeout"},
        )

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: confirm the learned fields and name the shutter."""
        assert self._learned_data is not None

        errors: dict[str, str] = {}
        additional: list[dict[str, int]] = []
        if user_input is not None:
            additional, field_errors = _validate_additional_remotes(
                user_input.get(CONF_ADDITIONAL_REMOTES, ""),
                self._learned_data.id,
                self._learned_data.channel,
                self._async_current_entries(),
            )
            if "base" in field_errors:
                errors["base"] = field_errors["base"]
            if CONF_ADDITIONAL_REMOTES in field_errors:
                errors[CONF_ADDITIONAL_REMOTES] = field_errors[CONF_ADDITIONAL_REMOTES]
            dooya_ids = {self._learned_data.id}
            dooya_ids.update(int(remote[CONF_DOOYA_ID]) for remote in additional)
            if (
                not errors
                and user_input.get(CONF_IS_GROUP)
                and _other_group_entry(self._async_current_entries(), dooya_ids)
            ):
                errors[CONF_IS_GROUP] = "duplicate_group"
            if not errors:
                pending = {
                    "name": user_input[CONF_COVER_NAME],
                    "dooya_id": self._learned_data.id,
                    "channel": self._learned_data.channel,
                    "check": self._learned_data.check,
                    "travel_time_up": user_input[CONF_TRAVEL_TIME_UP],
                    "travel_time_down": user_input[CONF_TRAVEL_TIME_DOWN],
                    "is_awning": user_input.get(CONF_IS_AWNING, False),
                    "invert_direction": user_input.get(CONF_INVERT_DIRECTION, False),
                    "is_group": user_input.get(CONF_IS_GROUP, False),
                    "additional_remotes": additional,
                }
                if user_input.get(CONF_IS_GROUP):
                    self._pending_create = pending
                    self._group_candidates = _group_cover_candidates(
                        self.hass, dooya_ids
                    )
                    return await self.async_step_group_covers()
                return await self._async_create_entry(**pending)

        return self.async_show_form(
            step_id="confirm",
            data_schema=_confirm_schema(),
            description_placeholders={
                "dooya_id": f"0x{self._learned_data.id:06X}",
                "channel": str(self._learned_data.channel),
            },
            errors=errors,
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3b: manual entry of the Dooya id."""
        errors: dict[str, str] = {}
        additional: list[dict[str, int]] = []

        if user_input is not None:
            try:
                dooya_id = _parse_dooya_id(user_input[CONF_DOOYA_ID])
            except ValueError:
                errors[CONF_DOOYA_ID] = "invalid_dooya_id"
            else:
                dooya_ids = {dooya_id}
                additional, remote_errors = _validate_additional_remotes(
                    user_input.get(CONF_ADDITIONAL_REMOTES, ""),
                    dooya_id,
                    user_input[CONF_CHANNEL],
                    self._async_current_entries(),
                )
                errors.update(remote_errors)
                dooya_ids.update(int(remote[CONF_DOOYA_ID]) for remote in additional)
                if (
                    not errors
                    and user_input.get(CONF_IS_GROUP)
                    and _other_group_entry(self._async_current_entries(), dooya_ids)
                ):
                    errors[CONF_IS_GROUP] = "duplicate_group"
                if not errors:
                    pending = {
                        "name": user_input[CONF_COVER_NAME],
                        "dooya_id": dooya_id,
                        "channel": user_input[CONF_CHANNEL],
                        "check": check_for_button(BUTTON_UP),
                        "travel_time_up": user_input[CONF_TRAVEL_TIME_UP],
                        "travel_time_down": user_input[CONF_TRAVEL_TIME_DOWN],
                        "is_awning": user_input.get(CONF_IS_AWNING, False),
                        "invert_direction": user_input.get(
                            CONF_INVERT_DIRECTION, False
                        ),
                        "is_group": user_input.get(CONF_IS_GROUP, False),
                        "additional_remotes": additional,
                    }
                    if user_input.get(CONF_IS_GROUP):
                        self._pending_create = pending
                        self._group_candidates = _group_cover_candidates(
                            self.hass, dooya_ids
                        )
                        return await self.async_step_group_covers()
                    return await self._async_create_entry(**pending)

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_COVER_NAME): str,
                    vol.Required(CONF_DOOYA_ID): str,
                    vol.Required(CONF_CHANNEL, default=DEFAULT_CHANNEL): vol.All(
                        int, vol.Range(min=0, max=MAX_CHANNEL)
                    ),
                    vol.Required(
                        CONF_TRAVEL_TIME_UP,
                        default=DEFAULT_TRAVEL_TIME_UP,
                    ): vol.All(vol.Coerce(float), vol.Range(min=1, max=240)),
                    vol.Required(
                        CONF_TRAVEL_TIME_DOWN,
                        default=DEFAULT_TRAVEL_TIME_DOWN,
                    ): vol.All(vol.Coerce(float), vol.Range(min=1, max=240)),
                    vol.Optional(CONF_IS_AWNING, default=False): bool,
                    vol.Optional(CONF_INVERT_DIRECTION, default=False): bool,
                    vol.Optional(CONF_IS_GROUP, default=False): bool,
                    vol.Optional(CONF_ADDITIONAL_REMOTES, default=""): str,
                }
            ),
            errors=errors,
        )

    async def async_step_group_covers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the covers a newly configured common button drives."""
        assert self._pending_create is not None
        assert self._group_candidates is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            selected, errors = _validate_group_covers(
                user_input.get(CONF_GROUP_COVERS, []), self._group_candidates
            )
            if not errors:
                pending = self._pending_create
                group_covers = (
                    None if set(selected) == set(self._group_candidates) else selected
                )
                self._pending_create = None
                self._group_candidates = None
                return await self._async_create_entry(
                    **pending, group_covers=group_covers
                )

        return self.async_show_form(
            step_id="group_covers",
            data_schema=_group_covers_schema(self._group_candidates),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Fix the identity of an existing shutter without recreating it.

        Lets the user correct dooya_id, channel or the cover name; the entry
        reloads with the updated data.
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                dooya_id = _parse_dooya_id(user_input[CONF_DOOYA_ID])
            except ValueError:
                errors[CONF_DOOYA_ID] = "invalid_dooya_id"
            else:
                channel = user_input[CONF_CHANNEL]
                primary = DooyaRemote(dooya_id, channel)
                own_secondaries = entry_remotes(entry)[1:]
                if primary in own_secondaries:
                    errors[CONF_DOOYA_ID] = "duplicate_remote"
                elif conflicting_entry_for_remotes(
                    self._async_current_entries(),
                    [primary, *own_secondaries],
                    ignore_entry_id=entry.entry_id,
                ):
                    errors[CONF_DOOYA_ID] = "duplicate_shutter"
                else:
                    name = user_input[CONF_COVER_NAME]
                    # No explicit reload: the entry's update listener
                    # already reloads on any change, and asking for a
                    # second one is an error from Home Assistant 2026.12.
                    return self.async_update_and_abort(
                        entry,
                        title=name,
                        unique_id=shutter_unique_id(dooya_id, channel),
                        data_updates={
                            CONF_DOOYA_ID: dooya_id,
                            CONF_CHANNEL: channel,
                            CONF_COVER_NAME: name,
                        },
                    )

        data = entry.data
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_COVER_NAME, default=data.get(CONF_COVER_NAME, "")
                    ): str,
                    vol.Required(
                        CONF_DOOYA_ID,
                        default=f"{data.get(CONF_DOOYA_ID, 0):06X}",
                    ): str,
                    vol.Required(
                        CONF_CHANNEL, default=data.get(CONF_CHANNEL, DEFAULT_CHANNEL)
                    ): vol.All(int, vol.Range(min=0, max=MAX_CHANNEL)),
                }
            ),
            errors=errors,
        )

    @callback
    def _conflicting_entry(
        self, dooya_id: int, channel: int, *, ignore_entry_id: str | None = None
    ) -> ConfigEntry | None:
        """Return an existing entry already driving this shutter, if any."""
        return conflicting_entry_for_remotes(
            self._async_current_entries(),
            [DooyaRemote(dooya_id, channel)],
            ignore_entry_id=ignore_entry_id,
        )

    async def _async_create_entry(
        self,
        name: str,
        dooya_id: int,
        channel: int,
        check: int,
        travel_time_up: float,
        travel_time_down: float,
        is_awning: bool = False,
        invert_direction: bool = False,
        is_group: bool = False,
        group_covers: list[str] | None = None,
        additional_remotes: list[dict[str, int]] | None = None,
    ) -> ConfigFlowResult:
        """Create the config entry, refusing to drive the same shutter twice.

        Two entries for one shutter would each run their own position estimate
        and would each see the other's transmissions as a physical remote
        press, so the two estimates would drift apart permanently.
        """
        additional_remotes = additional_remotes or []
        primary = DooyaRemote(dooya_id, channel)
        identities = [
            primary,
            *[
                DooyaRemote(int(remote[CONF_DOOYA_ID]), int(remote[CONF_CHANNEL]))
                for remote in additional_remotes
            ],
        ]
        if conflicting_entry_for_remotes(self._async_current_entries(), identities):
            return self.async_abort(reason="already_configured")

        await self.async_set_unique_id(shutter_unique_id(dooya_id, channel))
        self._abort_if_unique_id_configured()

        data: dict[str, Any] = {
            CONF_ESPHOME_DEVICE: self._esphome_device,
            CONF_DOOYA_ID: dooya_id,
            CONF_CHANNEL: channel,
            CONF_CHECK: check,
            CONF_COVER_NAME: name,
            CONF_TRAVEL_TIME_UP: travel_time_up,
            CONF_TRAVEL_TIME_DOWN: travel_time_down,
            CONF_IS_AWNING: is_awning,
        }
        if invert_direction:
            data[CONF_INVERT_DIRECTION] = True
        if is_group:
            data[CONF_IS_GROUP] = True
            if group_covers is not None:
                data[CONF_GROUP_COVERS] = group_covers
        if additional_remotes:
            data[CONF_ADDITIONAL_REMOTES] = additional_remotes

        return self.async_create_entry(title=name, data=data)


class DooyaOptionsFlow(OptionsFlow):
    """Options flow adjusting the travel times of a Dooya shutter."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize the options flow."""
        self._config_entry = config_entry
        self._pending_options: dict[str, Any] | None = None
        self._learn_task: asyncio.Task[DooyaData | None] | None = None
        self._learned_data: DooyaData | None = None
        self._group_candidates: dict[str, str] | None = None
        self._group_covers_default: list[str] | None = None
        self._pending_learn_additional = False

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the estimated travel times."""
        entry = self._config_entry
        current_device = entry_value(entry, CONF_ESPHOME_DEVICE, "")
        current_up = entry_value(entry, CONF_TRAVEL_TIME_UP, DEFAULT_TRAVEL_TIME_UP)
        current_down = entry_value(
            entry, CONF_TRAVEL_TIME_DOWN, DEFAULT_TRAVEL_TIME_DOWN
        )
        current_repeat = int(
            entry_value(entry, CONF_REPEAT_COUNT, DEFAULT_REPEAT_COUNT)
        )
        current_is_group = bool(
            entry_value(
                entry,
                CONF_IS_GROUP,
                entry.data.get(CONF_CHANNEL) == BROADCAST_CHANNEL,
            )
        )
        current_is_awning = bool(entry_value(entry, CONF_IS_AWNING, False))
        current_invert_direction = bool(
            entry_value(entry, CONF_INVERT_DIRECTION, False)
        )
        current_repeat_remote = bool(entry_value(entry, CONF_REPEAT_REMOTE, False))
        current_secondaries = entry_remotes(entry)[1:]
        errors: dict[str, str] = {}

        if user_input is not None:
            additional, remote_errors = _validate_additional_remotes(
                user_input.get(CONF_ADDITIONAL_REMOTES, ""),
                int(entry.data[CONF_DOOYA_ID]),
                int(entry.data[CONF_CHANNEL]),
                self.hass.config_entries.async_entries(DOMAIN),
                ignore_entry_id=entry.entry_id,
            )
            errors.update(remote_errors)
            submitted_dooya_ids = {int(entry.data[CONF_DOOYA_ID])}
            submitted_dooya_ids.update(
                int(remote[CONF_DOOYA_ID]) for remote in additional
            )
            if (
                not errors
                and user_input.get(CONF_IS_GROUP)
                and _other_group_entry(
                    self.hass.config_entries.async_entries(DOMAIN),
                    submitted_dooya_ids,
                    ignore_entry_id=entry.entry_id,
                )
            ):
                errors[CONF_IS_GROUP] = "duplicate_group"
            if not errors:
                learn_additional = bool(user_input.get(CONF_LEARN_ADDITIONAL, False))
                data = dict(user_input)
                data.pop(CONF_LEARN_ADDITIONAL, None)
                data.pop(CONF_GROUP_COVERS, None)
                data[CONF_ADDITIONAL_REMOTES] = additional
                if user_input.get(CONF_IS_GROUP):
                    candidates = _group_cover_candidates(
                        self.hass,
                        submitted_dooya_ids,
                        ignore_entry_id=entry.entry_id,
                    )
                    raw_group_covers = entry_value(entry, CONF_GROUP_COVERS, None)
                    self._group_covers_default = (
                        [
                            entry_id
                            for entry_id in raw_group_covers
                            if entry_id in candidates
                        ]
                        if isinstance(raw_group_covers, list)
                        else list(candidates)
                    )
                    self._group_candidates = candidates
                    self._pending_options = data
                    self._pending_learn_additional = learn_additional
                    return await self.async_step_group_covers()
                if learn_additional:
                    self._pending_options = data
                    return await self.async_step_learn_additional()
                return self.async_create_entry(data=data)

        # With several TX+RX nodes in the house, a cover can be reassigned to
        # the nearest node here without re-creating the entry. Keep the
        # current device selectable even if its node is offline right now.
        devices = _list_transmit_devices(self.hass)
        if current_device and current_device not in devices:
            devices = sorted([*devices, current_device])

        schema: dict[Any, Any] = {}
        if devices:
            schema[vol.Required(CONF_ESPHOME_DEVICE, default=current_device)] = vol.In(
                devices
            )

        favorite_field = (
            vol.Optional(
                CONF_FAVORITE_POSITION,
                description={
                    "suggested_value": self._config_entry.options.get(
                        CONF_FAVORITE_POSITION
                    )
                },
            )
            if self._config_entry.options.get(CONF_FAVORITE_POSITION) is not None
            else vol.Optional(CONF_FAVORITE_POSITION)
        )

        schema.update(
            {
                vol.Required(
                    CONF_TRAVEL_TIME_UP,
                    default=current_up,
                ): vol.All(vol.Coerce(float), vol.Range(min=1, max=240)),
                vol.Required(
                    CONF_TRAVEL_TIME_DOWN,
                    default=current_down,
                ): vol.All(vol.Coerce(float), vol.Range(min=1, max=240)),
                vol.Required(
                    CONF_REPEAT_COUNT,
                    default=current_repeat,
                ): vol.All(int, vol.Range(min=1, max=3)),
                favorite_field: vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
                vol.Required(CONF_IS_GROUP, default=current_is_group): bool,
                vol.Required(CONF_IS_AWNING, default=current_is_awning): bool,
                vol.Required(
                    CONF_INVERT_DIRECTION,
                    default=current_invert_direction,
                ): bool,
                vol.Required(CONF_REPEAT_REMOTE, default=current_repeat_remote): bool,
                vol.Optional(
                    CONF_ADDITIONAL_REMOTES,
                    default=format_remote_list(current_secondaries),
                ): str,
                vol.Optional(CONF_LEARN_ADDITIONAL, default=False): bool,
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(schema),
            errors=errors,
        )

    async def async_step_group_covers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the covers a group drives after the remote list is validated."""
        assert self._pending_options is not None
        assert self._group_candidates is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            selected, errors = _validate_group_covers(
                user_input.get(CONF_GROUP_COVERS, []), self._group_candidates
            )
            if not errors:
                self._pending_options[CONF_GROUP_COVERS] = (
                    None if set(selected) == set(self._group_candidates) else selected
                )
                self._group_candidates = None
                self._group_covers_default = None
                if self._pending_learn_additional:
                    self._pending_learn_additional = False
                    return await self.async_step_learn_additional()
                return self.async_create_entry(data=self._pending_options)

        return self.async_show_form(
            step_id="group_covers",
            data_schema=_group_covers_schema(
                self._group_candidates, self._group_covers_default
            ),
            errors=errors,
        )

    async def async_step_learn_additional(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Listen for a new remote and offer to add it to this shutter."""
        assert self._pending_options is not None
        if self._learn_task is None:
            self._learn_task = self.hass.async_create_task(
                _async_wait_for_dooya_signal(self.hass, require_consistent_check=False)
            )

        if not self._learn_task.done():
            return self.async_show_progress(
                step_id="learn_additional",
                progress_action="listen_remote",
                progress_task=self._learn_task,
                description_placeholders={"timeout": str(LEARN_TIMEOUT_SEC)},
            )

        learned = self._learn_task.result()
        self._learn_task = None
        if learned is None:
            return self.async_show_progress_done(next_step_id="learn_additional_retry")

        self._learned_data = learned
        return self.async_show_progress_done(next_step_id="learn_additional_confirm")

    async def async_step_learn_additional_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer another attempt or save the other options after a timeout."""
        assert self._pending_options is not None
        if user_input is not None:
            if user_input.get("skip"):
                return self.async_create_entry(data=self._pending_options)
            return await self.async_step_learn_additional()

        return self.async_show_form(
            step_id="learn_additional_retry",
            data_schema=vol.Schema({vol.Optional("skip", default=False): bool}),
            description_placeholders={"timeout": str(LEARN_TIMEOUT_SEC)},
            errors={"base": "learn_timeout"},
        )

    async def async_step_learn_additional_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the remote that was heard, validating it against the others."""
        assert self._pending_options is not None
        assert self._learned_data is not None
        errors: dict[str, str] = {}

        if user_input is not None:
            if not user_input.get("add", True):
                return self.async_create_entry(data=self._pending_options)

            remotes = [
                DooyaRemote(int(remote[CONF_DOOYA_ID]), int(remote[CONF_CHANNEL]))
                for remote in self._pending_options.get(CONF_ADDITIONAL_REMOTES, [])
            ]
            remotes.append(
                DooyaRemote(self._learned_data.id, self._learned_data.channel)
            )
            additional, field_errors = _validate_additional_remotes(
                format_remote_list(remotes),
                int(self._config_entry.data[CONF_DOOYA_ID]),
                int(self._config_entry.data[CONF_CHANNEL]),
                self.hass.config_entries.async_entries(DOMAIN),
                ignore_entry_id=self._config_entry.entry_id,
            )
            if "base" in field_errors:
                errors["base"] = field_errors["base"]
            if CONF_ADDITIONAL_REMOTES in field_errors:
                errors[CONF_ADDITIONAL_REMOTES] = field_errors[CONF_ADDITIONAL_REMOTES]
            if not errors:
                self._pending_options[CONF_ADDITIONAL_REMOTES] = additional
                return self.async_create_entry(data=self._pending_options)

        return self.async_show_form(
            step_id="learn_additional_confirm",
            data_schema=vol.Schema({vol.Optional("add", default=True): bool}),
            description_placeholders={
                "dooya_id": f"0x{self._learned_data.id:06X}",
                "channel": str(self._learned_data.channel),
            },
            errors=errors,
        )
