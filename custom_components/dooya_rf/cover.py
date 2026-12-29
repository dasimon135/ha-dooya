"""Cover platform for Dooya RF433 shutters."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from time import monotonic
from typing import TYPE_CHECKING, Any

from homeassistant.components import persistent_notification
from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_platform, issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.restore_state import (
    ExtraStoredData,
    RestoredExtraData,
    RestoreEntity,
)
from homeassistant.helpers.translation import async_get_cached_translations
import voluptuous as vol

from .const import (
    BROADCAST_CHANNEL,
    CALIBRATION_TIMEOUT_SEC,
    CONF_GROUP_COVERS,
    CONF_INVERT_DIRECTION,
    CONF_IS_AWNING,
    CONF_REPEAT_COUNT,
    CONF_REPEAT_REMOTE,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
    DEFAULT_REPEAT_COUNT,
    DEFAULT_TRAVEL_TIME_DOWN,
    DEFAULT_TRAVEL_TIME_UP,
    DOMAIN,
    ECHO_SUPPRESS_WINDOW_SEC,
    EVENT_DOOYA_RECEIVED,
    ISSUE_GATEWAY_SERVICE_MISSING,
    TRANSMIT_SERVICE_SUFFIX,
    cover_state_signal,
    entry_value,
    gateway_issue_id,
    is_group_entry,
    remote_press_signal,
    transmit_service_name,
)
from .dooya_protocol import (
    BUTTON_DOWN,
    BUTTON_LED,
    BUTTON_STOP,
    BUTTON_UP,
    check_for_button,
    is_frame_consistent,
)
from .echo_filter import TxEchoFilter
from .entity import DooyaBaseEntity
from .remote_press import PressTracker
from .remotes import entry_remotes
from .travel_calc import clamp_position, position_after, travel_duration

if TYPE_CHECKING:
    from . import DooyaConfigEntry

_LOGGER = logging.getLogger(__name__)
ATTR_CURRENT_POSITION = "current_position"
ATTR_POSITION = "position"


@callback
def group_channel_for(
    hass: HomeAssistant, dooya_id: int, entry: ConfigEntry | None = None
) -> int | None:
    """Return the channel that addresses every shutter of one remote.

    The group role is declared by CONF_IS_GROUP on one cover rather than fixed
    at channel 0, because some motors ignore channel 0 entirely (issue #33).
    Falling back to BROADCAST_CHANNEL keeps installations that never set the
    flag — every install predating it — behaving exactly as before.

    Resolved per frame rather than cached at setup on purpose: a group cover
    added after its siblings must take effect without reloading each of them.
    Config entries are a short in-memory list, so the scan is cheaper than the
    staleness would be.
    """
    for group_entry in hass.config_entries.async_entries(DOMAIN):
        if not is_group_entry(group_entry):
            continue
        for remote in entry_remotes(group_entry):
            if remote.id != dooya_id:
                continue
            if entry is not None and entry.entry_id != group_entry.entry_id:
                selected = entry_value(group_entry, CONF_GROUP_COVERS, None)
                if isinstance(selected, list) and entry.entry_id not in selected:
                    return None
            return remote.channel
    return BROADCAST_CHANNEL


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: DooyaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Dooya cover entities from a config entry."""
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service("mark_open", {}, "async_mark_open")
    platform.async_register_entity_service("mark_closed", {}, "async_mark_closed")
    platform.async_register_entity_service(
        "set_known_position",
        {
            vol.Required(ATTR_POSITION): vol.All(
                vol.Coerce(int), vol.Range(min=0, max=100)
            )
        },
        "async_set_known_position",
    )
    async_add_entities([DooyaCover(config_entry)])


class DooyaCover(DooyaBaseEntity, CoverEntity, RestoreEntity):
    """Dooya RF433 shutter whose position is estimated from travel time."""

    _attr_assumed_state = True

    def __init__(self, config_entry: DooyaConfigEntry) -> None:
        """Initialize the Dooya shutter."""
        super().__init__(config_entry)
        # The device already carries the cover name; None makes this the main
        # entity of the device so the friendly name is just the device name
        # (instead of a doubled "Name Name" with _attr_has_entity_name).
        self._attr_name = None

        # The group cover stands for the remote's common button: every paired
        # shutter reacts, so a per-shutter position estimate is meaningless —
        # expose plain open/close/stop only. The role is declared rather than
        # inferred from the channel, because some motors ignore channel 0 and
        # answer a group button of their own (issue #33); the historical rule
        # is the default, so existing channel-0 entries need no migration.
        self._is_broadcast = is_group_entry(config_entry)
        self._attr_supported_features = (
            CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        )
        if not self._is_broadcast:
            self._attr_supported_features |= CoverEntityFeature.SET_POSITION

        # An awning deploys with DOWN, and Home Assistant calls a deployed
        # awning open (the core Overkiz integration maps open_cover to DEPLOY).
        # Every translation between a button and a direction of travel goes
        # through _button_for / _direction_for: buttons stay physical,
        # directions and positions stay semantic (issue #50).
        self._is_awning = bool(entry_value(config_entry, CONF_IS_AWNING, False))
        self._invert_direction = bool(
            entry_value(config_entry, CONF_INVERT_DIRECTION, False)
        )
        self._reverse_direction = self._is_awning != self._invert_direction
        # A weak remote reaches some shutters and not others. Repeating its
        # presses from Home Assistant is only safe here, where our own frames
        # are known: an automation cannot tell them apart (issue #19).
        self._repeat_remote = bool(entry_value(config_entry, CONF_REPEAT_REMOTE, False))
        self._attr_device_class = (
            CoverDeviceClass.AWNING if self._is_awning else CoverDeviceClass.SHUTTER
        )

        self._travel_time_up = float(
            entry_value(config_entry, CONF_TRAVEL_TIME_UP, DEFAULT_TRAVEL_TIME_UP)
        )
        self._travel_time_down = float(
            entry_value(config_entry, CONF_TRAVEL_TIME_DOWN, DEFAULT_TRAVEL_TIME_DOWN)
        )
        self._repeat_count: int = int(
            entry_value(config_entry, CONF_REPEAT_COUNT, DEFAULT_REPEAT_COUNT)
        )
        self._current_position: int | None = None
        self._movement_direction = 0
        self._movement_start_time: float | None = None
        self._movement_start_position: float | None = None
        self._target_position: int | None = None
        self._target_reached_unsub: Callable[[], None] | None = None
        # Commands being transmitted that will replace the movement in
        # progress, and whether the automatic STOP of a partial move fell due
        # meanwhile. See `_async_send_command`.
        self._commands_going_out = 0
        self._auto_stop_held_back = False
        self._progress_unsub: Callable[[], None] | None = None
        self._event_unsub: Callable[[], None] | None = None
        self._echo_filter = TxEchoFilter(ECHO_SUPPRESS_WINDOW_SEC)
        self._press_tracker = PressTracker()

        # Calibration assistant state: 0 = idle, +1 measuring up travel,
        # -1 measuring down travel.
        self._calibrating = 0
        self._calibration_start: float | None = None
        self._calibration_unsub: Callable[[], None] | None = None

        # Confidence tracking: each move that ends between the end stops
        # accumulates estimation error; reaching a stop (or a manual
        # recalibration) resyncs the estimate.
        self._moves_since_sync = 0

    @property
    def is_closed(self) -> bool | None:
        """Return the estimated closed state."""
        if self._is_broadcast:
            return None
        self._refresh_position()
        if self._current_position is None:
            return None
        return self._current_position <= 0

    @property
    def current_cover_position(self) -> int | None:
        """Return the estimated position of the shutter."""
        if self._is_broadcast:
            return None
        self._refresh_position()
        return self._current_position

    @property
    def position_confidence(self) -> str:
        """Return how much the estimated position can be trusted.

        Every move that stops between the end stops adds drift; a full run
        to an end stop resets the count. Read by the diagnostic sensor.
        """
        if self._moves_since_sync >= 10:
            return "low"
        if self._moves_since_sync >= 5:
            return "medium"
        return "high"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose how much the estimated position can be trusted."""
        if self._is_broadcast:
            return None
        # Kept next to the diagnostic sensor: automations written against
        # these attributes must keep working.
        return {
            "position_confidence": self.position_confidence,
            "moves_since_sync": self._moves_since_sync,
        }

    @callback
    def async_write_ha_state(self) -> None:
        """Write the state, and tell the confidence sensor to follow."""
        super().async_write_ha_state()
        async_dispatcher_send(
            self.hass, cover_state_signal(self._config_entry.entry_id)
        )

    @property
    def extra_restore_state_data(self) -> ExtraStoredData | None:
        """Save where the movement in progress will leave the shutter.

        The restore snapshot of a restart can be taken before any
        EVENT_HOMEASSISTANT_STOP listener of ours runs (its own listener is
        registered first for an entity added after start), so it must
        describe the outcome of the movement, not the moment of the snapshot.
        """
        if self._is_broadcast:
            return None
        position, moves = self._settled_estimate()
        return RestoredExtraData({"position": position, "moves_since_sync": moves})

    def _settled_estimate(self) -> tuple[int | None, int]:
        """Position and drift once the movement in progress has ended.

        A full travel ends at its end stop, resynchronized; a partial move
        ends where its pending STOP catches it, one more move off the stops,
        the same rule as `_stop_estimated_motion`.
        """
        if self._movement_direction != 0 and self._target_position in (0, 100):
            return self._target_position, 0
        self._refresh_position()
        moves = self._moves_since_sync
        if self._movement_direction != 0 and self._current_position not in (0, 100):
            moves += 1
        return self._current_position, moves

    @property
    def is_opening(self) -> bool:
        """Return whether the shutter is currently opening."""
        self._refresh_position()
        return self._movement_direction > 0

    @property
    def is_closing(self) -> bool:
        """Return whether the shutter is currently closing."""
        self._refresh_position()
        return self._movement_direction < 0

    async def async_added_to_hass(self) -> None:
        """Restore the previous state from Home Assistant storage."""
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        extra_data = extra.as_dict() if extra is not None else {}
        extra_position = extra_data.get("position")
        extra_moves = extra_data.get("moves_since_sync")
        if (
            isinstance(extra_position, int)
            and 0 <= extra_position <= 100
            and isinstance(extra_moves, int)
            and extra_moves >= 0
        ):
            # Saved by `extra_restore_state_data`: where the movement in
            # progress at the restart ended, not a mid-course progress tick.
            self._current_position = extra_position
            self._moves_since_sync = extra_moves
        elif (last_state := await self.async_get_last_state()) is not None:
            # No extra data (saved by v0.12.0 or older): the state attributes.
            restored_position = last_state.attributes.get(ATTR_CURRENT_POSITION)
            if restored_position is not None:
                self._current_position = clamp_position(restored_position)
            elif last_state.state == "closed":
                self._current_position = 0
            elif last_state.state == "open":
                self._current_position = 100
            restored_moves = last_state.attributes.get("moves_since_sync")
            if isinstance(restored_moves, int) and restored_moves >= 0:
                self._moves_since_sync = restored_moves

        self._event_unsub = self.hass.bus.async_listen(
            EVENT_DOOYA_RECEIVED, self._handle_dooya_event
        )
        # A plain listener, not async_listen_once: removing a one-time
        # listener after it fired logs an exception in Home Assistant.
        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_HOMEASSISTANT_STOP, self._async_handle_hass_stop
            )
        )

        # Share the cover object with the button platform of this entry.
        self._config_entry.runtime_data.cover = self

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Change the entity_id in place, without settling the movement.

        Restated here on purpose: Home Assistant only treats a class's add and
        remove hooks as covered when that class (or a subclass) defines this
        method, and DooyaCover has its own. See DooyaBaseEntity.
        """
        super().async_entity_id_changed(old_entity_id)

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the pending callbacks when the entity is removed.

        Last resort for `async_settle_movement`: an entry unload settles the
        movement before removal (`__init__.async_unload_entry`), where the
        estimate can still be written. Removing the entity on its own lands
        here instead, and Home Assistant drops state writes from this point on
        (`EntityPlatformState.REMOVED`), so a pending STOP is still sent but
        the estimate keeps the position of the last progress tick.
        """
        await self.async_settle_movement()
        self._cancel_motion_callbacks()
        self._cancel_calibration_timeout()
        if self._event_unsub is not None:
            self._event_unsub()
            self._event_unsub = None
        self._config_entry.runtime_data.cover = None

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the cover: UP on a shutter, DOWN on an awning."""
        button = self._button_for(1)
        await self._async_send_command(button)
        self._start_estimated_motion(direction=1, target_position=100)
        self._async_drive_siblings(button)

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the cover: DOWN on a shutter, UP on an awning."""
        button = self._button_for(-1)
        await self._async_send_command(button)
        self._start_estimated_motion(direction=-1, target_position=0)
        self._async_drive_siblings(button)

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Stop the shutter (STOP command, button=5)."""
        self._refresh_position()
        await self._async_send_command(BUTTON_STOP)
        self._finish_calibration()
        self._stop_estimated_motion()
        self._async_drive_siblings(BUTTON_STOP)

    async def _async_send_command(self, button: int) -> None:
        """Transmit a command that replaces the movement in progress.

        Two things have to be settled before the first frame leaves, because
        the transmission takes a while (repeats, a blocking call per frame)
        and the rest of the world does not wait for it.

        The automatic STOP of a partial move: its timer was cancelled only by
        the new movement, started once the command had been sent. Falling due
        in between, it sent its STOP behind the new command, and the shutter
        stopped while the estimate ran on to the new target. It is held back
        instead, and sent only if this command turns out not to have left.

        The shutters of a group: with more than one node, another node hears
        the group frame and republishes it while this one is still
        transmitting. Told about the transmission only afterwards, each
        shutter took that early echo for a press on the remote and fired its
        event entity. `_async_repeat` already arms them first.
        """
        covers = [self]
        if self._is_broadcast:
            covers += self._async_group_siblings()
            self._arm_group_siblings(button)
        for cover in covers:
            cover._commands_going_out += 1
        sent = False
        try:
            await self._async_transmit(button)
            sent = True
        finally:
            for cover in covers:
                cover._async_command_settled(sent)

    @callback
    def _async_command_settled(self, sent: bool) -> None:
        """One command stopped transmitting; send a STOP it kept waiting."""
        self._commands_going_out -= 1
        if self._commands_going_out > 0:
            return
        held_back, self._auto_stop_held_back = self._auto_stop_held_back, False
        if held_back and not sent:
            # Nothing replaced the partial move after all, so its STOP is
            # still owed: late, but the shutter would otherwise run on.
            self._config_entry.async_create_task(
                self.hass,
                self._async_complete_partial_move(),
                "dooya partial move stop",
            )

    @callback
    def _async_group_siblings(self) -> list[DooyaCover]:
        """Return the loaded per-shutter covers this group entity stands for.

        Same remote id, excluding this entity and any other group cover: a
        group cover carries no position estimate to drive.
        """
        siblings: list[DooyaCover] = []
        ids = {remote.id for remote in self._remotes}
        selected = entry_value(self._config_entry, CONF_GROUP_COVERS, None)
        allowed = set(selected) if isinstance(selected, list) else None
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.entry_id == self._config_entry.entry_id:
                continue
            if allowed is not None and entry.entry_id not in allowed:
                continue
            if not ids & {remote.id for remote in entry_remotes(entry)}:
                continue
            runtime_data = getattr(entry, "runtime_data", None)
            cover = getattr(runtime_data, "cover", None)
            if cover is not None and not cover._is_broadcast:
                siblings.append(cover)
        return siblings

    @callback
    def _async_drive_siblings(self, button: int) -> None:
        """Apply a group command to every shutter of this remote.

        The resync path in `_handle_dooya_event` only ever fires for a frame
        the node *received*. A node cannot hear itself: `remote_transmitter`
        switches the CC1101 to TX for the whole transmission
        (`esphome/dooya-node.yaml`, `on_transmit`/`on_complete`), so a frame
        Home Assistant sends produces no `dooya_received` event on the node
        that sent it. Hence the fan-out here — the physical common button
        worked all along precisely because the node *does* hear that one
        (issue #33).

        The siblings also record the transmission in their own echo filter.
        With more than one node in the house, the others hear this frame and
        republish it; each sibling has already acted on it locally, so that
        late echo is its own transmission — reviving a stopped shutter's
        estimate is exactly what `TxEchoFilter` exists to prevent.
        """
        if not self._is_broadcast:
            return
        now = monotonic()
        for cover in self._async_group_siblings():
            cover._echo_filter.record_tx(button, now)
            # The button is the physical frame that went out; each sibling
            # reads it through its own mapping, so a remote driving shutters
            # and an awning moves each of them the way the motor does.
            if (direction := cover._direction_for(button)) > 0:
                cover._start_estimated_motion(direction=1, target_position=100)
            elif direction < 0:
                cover._start_estimated_motion(direction=-1, target_position=0)
            elif button == BUTTON_STOP:
                cover._refresh_position()
                cover._finish_calibration()
                cover._stop_estimated_motion()

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        """Move the shutter towards an estimated target position."""
        if self._is_broadcast:
            _LOGGER.warning(
                "%s: set_position is not supported on the broadcast channel",
                self._cover_name,
            )
            return
        position = clamp_position(kwargs[ATTR_POSITION])
        self._refresh_position()

        if self._current_position is None:
            self._current_position = 0 if position >= 50 else 100

        current_position = self._current_position
        if current_position == position:
            # Moving: stop on the position being passed. At an end stop: drive
            # there anyway, the only way to resync a drifted estimate.
            if self._movement_direction != 0:
                await self.async_stop_cover()
            elif position == 100:
                await self.async_open_cover()
            elif position == 0:
                await self.async_close_cover()
            return

        if position > current_position:
            await self._async_send_command(self._button_for(1))
            self._start_estimated_motion(direction=1, target_position=position)
            return

        await self._async_send_command(self._button_for(-1))
        self._start_estimated_motion(direction=-1, target_position=position)

    async def async_toggle_led(self) -> None:
        """Toggle the receiver's LED indicator (button=0, check=15).

        One-way like every other Dooya command: nothing in the protocol
        confirms whether the LED actually changed state (issue #14).
        """
        if self._is_broadcast:
            _LOGGER.warning(
                "%s: LED toggle is not available on the broadcast channel",
                self._cover_name,
            )
            return
        await self._async_transmit(BUTTON_LED)

    @callback
    def async_mark_open(self) -> None:
        """Manually resync the shutter to 100%."""
        self._finalize_position(100)

    @callback
    def async_mark_closed(self) -> None:
        """Manually resync the shutter to 0%."""
        self._finalize_position(0)

    @callback
    def async_set_known_position(self, position: int) -> None:
        """Force a known position manually, transmitting no RF frame."""
        self._finalize_position(clamp_position(position))
        # The user just told us where the shutter really is.
        self._moves_since_sync = 0
        self.async_write_ha_state()

    # ---- calibration assistant ------------------------------------------

    async def async_start_calibration(self, direction: int) -> None:
        """Measure one full travel time.

        Starting from the opposite end stop, sends UP/DOWN and times the run
        until the next STOP — from a Home Assistant button, a service call or
        the physical remote. The measured time is written to the entry
        options, which reloads the entry automatically.
        """
        if self._is_broadcast:
            _LOGGER.warning(
                "%s: calibration is not available on the broadcast channel",
                self._cover_name,
            )
            return

        self._refresh_position()
        expected_start = 0 if direction > 0 else 100
        if (
            self._current_position is not None
            and self._current_position != expected_start
        ):
            self._notify(
                "calibration_needs_closed"
                if direction > 0
                else "calibration_needs_open",
                position=str(self._current_position),
            )
            return

        self._cancel_calibration_timeout()

        # Transmit before arming the calibration state: a failed transmit
        # (raising HomeAssistantError) must leave no calibration pending.
        await self._async_transmit(self._button_for(direction))

        self._calibrating = direction
        self._calibration_start = monotonic()
        self._calibration_unsub = async_call_later(
            self.hass, CALIBRATION_TIMEOUT_SEC, self._handle_calibration_timeout
        )
        if direction > 0:
            self._start_estimated_motion(direction=1, target_position=100)
        else:
            self._start_estimated_motion(direction=-1, target_position=0)

        self._notify(
            "calibration_started_open"
            if direction > 0
            else "calibration_started_closed"
        )

    @callback
    def _finish_calibration(self) -> None:
        """Close a calibration measurement when a STOP arrives."""
        if self._calibrating == 0 or self._calibration_start is None:
            return

        direction = self._calibrating
        elapsed = monotonic() - self._calibration_start
        self._calibrating = 0
        self._calibration_start = None
        self._cancel_calibration_timeout()

        if not 1.0 <= elapsed <= CALIBRATION_TIMEOUT_SEC:
            self._notify("calibration_out_of_range", elapsed=f"{elapsed:.1f}")
            return

        measured = round(elapsed, 1)
        key = CONF_TRAVEL_TIME_UP if direction > 0 else CONF_TRAVEL_TIME_DOWN
        # The shutter is at the end stop the user just confirmed.
        self._finalize_position(100 if direction > 0 else 0)

        options = dict(self._config_entry.options)
        options[key] = measured
        # Triggers the entry update listener, which reloads with the new time.
        self.hass.config_entries.async_update_entry(self._config_entry, options=options)
        self._notify(
            "calibration_done_opening" if direction > 0 else "calibration_done_closing",
            measured=str(measured),
        )
        _LOGGER.info(
            "%s: calibrated %s to %.1f s",
            self._cover_name,
            key,
            measured,
        )

    @callback
    def _handle_calibration_timeout(self, _now: Any) -> None:
        """Abandon a calibration that never received its STOP."""
        self._calibration_unsub = None
        if self._calibrating == 0:
            return
        self._calibrating = 0
        self._calibration_start = None
        self._notify("calibration_timeout", timeout=str(int(CALIBRATION_TIMEOUT_SEC)))

    @callback
    def _abandon_calibration(self) -> None:
        """Drop a calibration whose run was interrupted by another command.

        It times one uninterrupted travel to an end stop. Left armed when the
        shutter was sent the other way or to a position, it took the next
        STOP, whatever it was for, as the end of that travel, saved the
        result and reloaded the entry with it.
        """
        self._calibrating = 0
        self._calibration_start = None
        self._cancel_calibration_timeout()
        self._notify("calibration_interrupted")

    @callback
    def _cancel_calibration_timeout(self) -> None:
        """Cancel the calibration timeout timer."""
        if self._calibration_unsub is not None:
            self._calibration_unsub()
            self._calibration_unsub = None

    def _notify(self, key: str, **placeholders: str) -> None:
        """Raise a persistent notification about the calibration.

        In the language Home Assistant runs in: a notification belongs to the
        server, not to one user. The texts live with the exception messages,
        the only category of strings the backend can read back, and Home
        Assistant has loaded them for that language before any entity exists.
        """
        strings = async_get_cached_translations(
            self.hass, self.hass.config.language, "exceptions", DOMAIN
        ) or async_get_cached_translations(self.hass, "en", "exceptions", DOMAIN)

        def text(name: str) -> str:
            return strings.get(f"component.{DOMAIN}.exceptions.{name}.message", name)

        persistent_notification.async_create(
            self.hass,
            text(key).format(name=self._cover_name, **placeholders),
            title=text("calibration_title"),
        )

    async def _async_transmit(self, button: int) -> None:
        """Call the ESPHome transmit_dooya service.

        The check nibble is derived from the button (see
        `dooya_protocol.check_for_button`), never read from the config entry.

        Raises HomeAssistantError when no gateway is configured or the
        ESPHome service is missing, so callers never start an estimated
        motion for a command that was not transmitted.
        """
        check = check_for_button(button)
        try:
            service_name = self._resolve_service_name()
        except HomeAssistantError:
            self._async_report_gateway_issue()
            raise
        self._async_clear_gateway_issue()
        _LOGGER.debug(
            "esphome.%s → id=%06X channel=%d button=%d check=%d",
            service_name,
            self._dooya_id,
            self._channel,
            button,
            check,
        )
        payload = {
            "dooya_id": self._dooya_id,
            "channel": self._channel,
            "btn": button,
            "check": check,
        }
        # Record before and after each call: echoes from other nodes can
        # arrive while the blocking transmit loop is still in progress.
        self._echo_filter.record_tx(button, monotonic())
        for i in range(self._repeat_count):
            if i > 0:
                await asyncio.sleep(0.1)
            await self.hass.services.async_call(
                "esphome",
                service_name,
                payload,
                blocking=True,
            )
            self._echo_filter.record_tx(button, monotonic())

    async def _async_repeat(self, button: int) -> None:
        """Send a press from the remote again, for a shutter it does not reach."""
        _LOGGER.debug(
            "%s: repeating a press from the remote (button=%d)",
            self._cover_name,
            button,
        )
        if self._is_broadcast:
            # Every sibling handles the common button too; the echo of this
            # repeat, heard by another node, must not look like a new press.
            # Yield first: this task starts inside the group cover's handler,
            # before the siblings' handlers have seen the press itself.
            await asyncio.sleep(0)
            self._arm_group_siblings(button)
        try:
            await self._async_transmit(button)
        except HomeAssistantError:
            # No node, or the call to it failed. The press itself reached
            # Home Assistant and has already moved the estimate.
            _LOGGER.warning(
                "%s: could not repeat a press from the remote, its ESPHome "
                "node is not available",
                self._cover_name,
            )
        if self._is_broadcast:
            # Again after transmitting: the last frame's echo may come after
            # the first arming has expired (repeat_count, a slow node).
            self._arm_group_siblings(button)

    @callback
    def _arm_group_siblings(self, button: int) -> None:
        """Make the siblings take the echo of a repeated group press for ours."""
        now = monotonic()
        for cover in self._async_group_siblings():
            cover._echo_filter.record_tx(button, now)

    def _resolve_service_name(self) -> str:
        """Return the ESPHome service name to call, raising on hard failure."""
        device = self._esphome_device
        if not device:
            _LOGGER.error(
                "No ESPHome gateway configured for %s; reconfigure the Dooya "
                "entry with the right device",
                self._cover_name,
            )
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="no_esphome_device",
                translation_placeholders={"name": self._cover_name},
            )

        service_name = transmit_service_name(device)
        if self.hass.services.has_service("esphome", service_name):
            return service_name

        _LOGGER.error(
            "ESPHome service not found: esphome.%s. Check that the node is "
            "online and that its firmware still exposes transmit_dooya",
            service_name,
        )
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="esphome_service_missing",
            translation_placeholders={
                "name": self._cover_name,
                "service": f"esphome.{service_name}",
            },
        )

    @callback
    def _async_report_gateway_issue(self) -> None:
        """Create an actionable repair issue for a missing gateway service."""
        device = self._esphome_device
        service = (
            f"esphome.{transmit_service_name(device)}"
            if device
            else f"esphome.<node>{TRANSMIT_SERVICE_SUFFIX}"
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            gateway_issue_id(self._config_entry.entry_id),
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_GATEWAY_SERVICE_MISSING,
            translation_placeholders={
                "name": self._cover_name,
                "device": device or "(not configured)",
                "service": service,
            },
        )

    @callback
    def _async_clear_gateway_issue(self) -> None:
        """Delete the repair issue once the gateway service is usable again."""
        ir.async_delete_issue(
            self.hass, DOMAIN, gateway_issue_id(self._config_entry.entry_id)
        )

    @callback
    def _handle_gateway_state_change(self, _event: Any) -> None:
        """Clear the repair issue as soon as the gateway service is back."""
        device = self._esphome_device
        if device and self.hass.services.has_service(
            "esphome", transmit_service_name(device)
        ):
            self._async_clear_gateway_issue()
        super()._handle_gateway_state_change(_event)

    @callback
    def _handle_dooya_event(self, event: Any) -> None:
        """Resync the estimate when the physical remote is used."""
        data = event.data
        try:
            event_id = (
                int(data["id"], 16) if isinstance(data["id"], str) else int(data["id"])
            )
            event_channel = int(data["channel"])
            button = int(data["button"])
            # Absent from an event fired by hand from Developer tools: there
            # is nothing to check against, so such a frame is taken as it is.
            check = None if data.get("check") is None else int(data["check"])
        except (KeyError, TypeError, ValueError):
            return

        matched_remote = None
        for remote in self._remotes:
            if event_id != remote.id:
                continue
            if event_channel == remote.channel or event_channel == group_channel_for(
                self.hass, remote.id, self._config_entry
            ):
                matched_remote = remote
                break
        if matched_remote is None:
            return

        if check is not None and not is_frame_consistent(button, check):
            _LOGGER.debug(
                "%s: ignoring a frame whose check does not match its button "
                "(button=%d, check=%d)",
                self._cover_name,
                button,
                check,
            )
            return

        now = monotonic()
        # Fed every frame, echoes included: the frames a repeat or another
        # node adds to a held press must not open a second press.
        new_press = self._press_tracker.is_new_press(button, now)
        if self._echo_filter.is_echo(button, now):
            _LOGGER.debug(
                "%s: ignoring echo of our own transmission (button=%d)",
                self._cover_name,
                button,
            )
            return

        # Only the entry owning this exact id and channel repeats, so a press
        # goes out once: group siblings reach this point through the group
        # channel, which is not their own. The press is claimed here and not
        # left to _async_transmit, which records it only after resolving the
        # node: when the node is missing, the rest of the remote's burst, a few
        # ms later, would each be repeated too.
        if new_press and button in (BUTTON_UP, BUTTON_DOWN, BUTTON_STOP):
            async_dispatcher_send(
                self.hass, remote_press_signal(self._config_entry.entry_id), button
            )

        if (
            self._repeat_remote
            and event_channel == matched_remote.channel
            and button in (BUTTON_UP, BUTTON_DOWN, BUTTON_STOP)
        ):
            self._echo_filter.record_tx(button, now)
            self._config_entry.async_create_task(
                self.hass, self._async_repeat(button), "dooya remote repeat"
            )

        if (direction := self._direction_for(button)) > 0:
            self._start_estimated_motion(direction=1, target_position=100)
        elif direction < 0:
            self._start_estimated_motion(direction=-1, target_position=0)
        elif button == BUTTON_STOP:
            self._refresh_position()
            self._finish_calibration()
            self._stop_estimated_motion()

    def _button_for(self, direction: int) -> int:
        """Return the button that moves this cover in `direction` (+1 opens)."""
        opens = direction > 0
        if self._reverse_direction:
            opens = not opens
        return BUTTON_UP if opens else BUTTON_DOWN

    def _direction_for(self, button: int) -> int:
        """Return the direction `button` moves this cover: +1, -1, or 0."""
        if button == BUTTON_UP:
            direction = 1
        elif button == BUTTON_DOWN:
            direction = -1
        else:
            return 0
        return -direction if self._reverse_direction else direction

    @callback
    def _start_estimated_motion(self, direction: int, target_position: int) -> None:
        """Start, or restart, an estimated movement."""
        if self._is_broadcast:
            self.async_write_ha_state()
            return
        self._refresh_position()
        self._cancel_motion_callbacks()
        if self._calibrating and (
            direction != self._calibrating or target_position not in (0, 100)
        ):
            self._abandon_calibration()

        if self._current_position is None:
            self._current_position = 0 if direction > 0 else 100

        start_position = self._current_position
        if start_position == target_position:
            self._finalize_position(target_position)
            return

        self._movement_direction = direction
        self._movement_start_time = monotonic()
        self._movement_start_position = float(start_position)
        self._target_position = target_position

        self._schedule_target_reached()
        self._schedule_progress_tick()
        self.async_write_ha_state()

    @property
    def _current_travel_time(self) -> float:
        """Full-travel time for the direction currently being estimated.

        Up and down are measured separately (a shutter falls faster than it
        rises), so every duration computed while moving has to pick the one
        matching `_movement_direction`.
        """
        return (
            self._travel_time_up
            if self._movement_direction > 0
            else self._travel_time_down
        )

    @callback
    def _refresh_position(self) -> None:
        """Update the estimated position from the elapsed travel time.

        Deliberately free of side effects beyond `_current_position`: it never
        ends a movement, never cancels a timer and never writes state.

        Home Assistant reads `is_closed`, `is_opening`, `is_closing` and
        `current_cover_position` *while* it is building a state object, and all
        four call this method. Ending a movement from here would re-enter
        `async_write_ha_state`, and cancelling timers from here would let a
        plain state read drop the pending STOP of a partial move.

        Ending a movement is the job of the timer callbacks that own it:
        `_handle_target_reached` and `_handle_partial_target_reached`.
        """
        if (
            self._movement_direction == 0
            or self._movement_start_time is None
            or self._movement_start_position is None
            or self._target_position is None
        ):
            return

        elapsed = monotonic() - self._movement_start_time
        self._current_position = position_after(
            self._movement_start_position,
            self._movement_direction,
            elapsed,
            self._current_travel_time,
            self._target_position,
        )

    @callback
    def _stop_estimated_motion(self) -> None:
        """Stop the estimated movement at the current position."""
        self._cancel_motion_callbacks()
        if self._movement_direction != 0 and self._current_position not in (0, 100):
            # Move ended between the end stops: the estimate drifts a little
            # more each time until the shutter reaches a stop again.
            self._moves_since_sync += 1
        self._movement_direction = 0
        self._movement_start_time = None
        self._movement_start_position = None
        self._target_position = None
        self.async_write_ha_state()

    @callback
    def _finalize_position(self, position: int) -> None:
        """End an estimated movement on a target position."""
        # Stop the timers before setting the position: cancelling one in
        # asyncio debug mode reads the state, which would re-estimate it.
        self._cancel_motion_callbacks()
        self._current_position = clamp_position(position)
        if self._current_position in (0, 100):
            # End stop reached: the estimate is resynchronized.
            self._moves_since_sync = 0
        self._stop_estimated_motion()

    @callback
    def _schedule_target_reached(self) -> None:
        """Schedule the logical end of the movement, and a STOP if needed."""
        assert self._current_position is not None
        assert self._target_position is not None

        distance = abs(self._target_position - self._current_position)
        duration = travel_duration(distance, self._current_travel_time)

        if duration <= 0:
            self._finalize_position(self._target_position)
            return

        if self._target_position in (0, 100):
            self._target_reached_unsub = async_call_later(
                self.hass, duration, self._handle_target_reached
            )
            return

        self._target_reached_unsub = async_call_later(
            self.hass, duration, self._handle_partial_target_reached
        )

    @callback
    def _schedule_progress_tick(self) -> None:
        """Schedule a periodic visual refresh of the position."""
        if self._movement_direction == 0:
            return
        self._progress_unsub = async_call_later(
            self.hass, 1, self._handle_progress_tick
        )

    @callback
    def _handle_progress_tick(self, _now: Any) -> None:
        """Refresh the state while the shutter is moving."""
        self._progress_unsub = None
        self._refresh_position()
        self.async_write_ha_state()
        if self._movement_direction != 0:
            self._schedule_progress_tick()

    @callback
    def _handle_target_reached(self, _now: Any) -> None:
        """End a movement that ran to its end stop, sending no STOP."""
        self._target_reached_unsub = None
        if self._target_position is not None:
            self._finalize_position(self._target_position)

    @callback
    def _handle_partial_target_reached(self, _now: Any) -> None:
        """Transmit STOP at the right moment for a partial move."""
        self._target_reached_unsub = None
        if self._commands_going_out:
            # A command is on its way and will own the shutter: a STOP now
            # would land behind it. `_async_command_settled` sends it if that
            # command fails.
            self._auto_stop_held_back = True
            return
        # Tracked by the config entry so an unload waits for the STOP instead
        # of leaving the shutter running to its end stop.
        self._config_entry.async_create_task(
            self.hass,
            self._async_complete_partial_move(),
            "dooya partial move stop",
        )

    async def _async_handle_hass_stop(self, _event: Event) -> None:
        """Settle the movement while ESPHome can still transmit."""
        await self.async_settle_movement()

    async def async_settle_movement(self) -> None:
        """End a movement in progress before its timers die.

        A reload of the entry removes the entity, and a restart of Home
        Assistant kills the process: either way the timers go. A partial move
        gets its STOP now, stopping short of the target, the only outcome the
        estimate can still describe truthfully. A full travel needs no STOP,
        the motor stops itself at its end stop, so the estimate goes there.

        On a restart this runs at EVENT_HOMEASSISTANT_STOP, while ESPHome is
        still connected, so the STOP still goes out. What restore saves does
        not depend on it: the snapshot may be taken before this runs, and it
        reads `extra_restore_state_data`, which already describes this outcome.

        Called once per removal, from whichever comes first; the second call
        finds no movement and returns.
        """
        if self._movement_direction != 0 and self._target_position in (0, 100):
            self._finalize_position(self._target_position)
            return
        pending = self._target_reached_unsub is not None or self._auto_stop_held_back
        if not pending or self._target_position in (None, 0, 100):
            return
        direction = self._movement_direction
        self._refresh_position()
        self._cancel_motion_callbacks()
        try:
            await self._async_transmit(BUTTON_STOP)
        except HomeAssistantError:
            _LOGGER.error(
                "%s: could not send the pending STOP; the shutter will run "
                "to its end stop",
                self._cover_name,
            )
            self._finalize_position(100 if direction > 0 else 0)
            return
        self._stop_estimated_motion()

    async def _async_complete_partial_move(self) -> None:
        """Finish a partial move with a STOP command."""
        target_position = self._target_position
        movement = self._movement_start_time
        try:
            await self._async_transmit(BUTTON_STOP)
        except HomeAssistantError:
            if self._movement_start_time != movement:
                return
            # STOP could not be sent: the shutter keeps moving to the end
            # stop it was heading to, so track the estimate there instead of
            # freezing it at the partial target.
            direction = self._movement_direction
            _LOGGER.error(
                "%s: could not send STOP for the partial move; the shutter "
                "will run to its end stop",
                self._cover_name,
            )
            if direction != 0:
                self._start_estimated_motion(
                    direction=direction,
                    target_position=100 if direction > 0 else 0,
                )
            return
        # Transmitting takes a while (repeats, blocking service calls). A
        # command that arrived meanwhile owns the estimate now: finalizing
        # here would cancel its movement and freeze it at a stale target.
        if self._movement_start_time != movement:
            return
        if target_position is not None:
            self._finalize_position(target_position)

    @callback
    def _cancel_motion_callbacks(self) -> None:
        """Cancel the timers currently driving the estimated movement."""
        # A STOP held back belonged to that movement: whatever replaces or
        # ends it (a press on the remote, an unload) must not see it sent.
        self._auto_stop_held_back = False
        if self._target_reached_unsub is not None:
            self._target_reached_unsub()
            self._target_reached_unsub = None
        if self._progress_unsub is not None:
            self._progress_unsub()
            self._progress_unsub = None
