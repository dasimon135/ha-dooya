# Dooya RF Covers — Home Assistant integration

[![Release](https://img.shields.io/github/v/release/dasimon135/ha-dooya)](https://github.com/dasimon135/ha-dooya/releases)
[![Tests](https://github.com/dasimon135/ha-dooya/actions/workflows/tests.yml/badge.svg)](https://github.com/dasimon135/ha-dooya/actions/workflows/tests.yml)
[![Validate](https://github.com/dasimon135/ha-dooya/actions/workflows/validate.yml/badge.svg)](https://github.com/dasimon135/ha-dooya/actions/workflows/validate.yml)
[![Marketplace Default](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://github.com/hacs/integration)
[![License](https://img.shields.io/github/license/dasimon135/ha-dooya)](LICENSE)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="custom_components/dooya_rf/brand/dark_logo.png">
  <img src="custom_components/dooya_rf/brand/logo.png" alt="Dooya RF" height="90">
</picture>

Open, close and position your **Dooya RF433 blinds, shutters and rollers**
from Home Assistant, alongside everything else in the house.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/card-dark.png">
  <img src="docs/images/card.png" width="524"
       alt="The bundled Dooya card: an animated shutter drawn open over a daylight window, up/stop/down buttons, a position slider and Closed/25%/50%/75%/Open presets">
</picture>

## Will this work for me?

**Your motors.** Dooya RF433 tubular motors, and the many brands that rebadge
them — Cherub, Raex, Zemismart, and other clones speaking the same protocol. If
your blinds came with a small 433 MHz Dooya-style remote, you are very probably
in.

**You will have to build a transmitter.** This is the honest part: there is no
dongle to plug in. You need an ESP32 board with a CC1101 radio module, flashed
with ESPHome — a handful of parts and an evening. The wiring and the
configuration to copy are in
[ESPHome prerequisite](#esphome-prerequisite-cc1101).

**Your blinds never answer back.** A Dooya motor listens; it does not report. So
Home Assistant *estimates* where a cover is, by timing how long it has been
running. That is accurate enough to ask for "half open", and it drifts over
time — which is why there are one-press buttons to tell it "this one is fully
open, now". Everything that follows from this is in
[Known limitations](#known-limitations).

**Adding a blind takes about a minute** once the gateway exists: press UP on the
physical remote, and Home Assistant reads that blind's identifier by itself. You
can also type it in, if you already know it.

You will need **Home Assistant 2026.5** or newer.

## What you get

Each blind becomes one Home Assistant cover, with everything you would expect
from one: open, close, stop, a position slider, and presets.

Around that:

- **A calibration assistant.** Rather than asking you to guess travel times, it
  times the real thing with a stopwatch while the blind runs.
- **Recalibration in one press.** Buttons on the device page to say "fully open"
  or "fully closed" when the estimate has drifted, and an action to set any other
  position you know.
- **A favourite position**, per blind, on a single button — the same idea as the
  one on a real Dooya remote.
- **An LED toggle button**, for DC1600A-style remotes whose fourth button
  controls a status LED on the receiver rather than the blind itself.
- **A repeater for a weak remote.** Ticked on a shutter the remote does not
  reach, each press on the remote is sent again by the ESPHome node. Home
  Assistant's own commands are never repeated.
- **The physical remote as a trigger.** Each blind has a *Remote* event entity
  that fires `up`, `stop` or `down` once per press on the real remote, so the
  remote can drive automations too.
- **One control for all of them.** A single entity that opens or closes every
  blind paired with the remote, in one radio frame rather than one per blind.
- **A card, already included.** An animated shutter with position, presets and
  recalibration, in full, compact and tile sizes. Nothing extra to install.
- **Honest availability.** When the ESPHome gateway goes offline, the covers say
  `unavailable` instead of pretending to work. This follows the gateway's own
  entities, so the node needs at least one enabled — the `status` sensor in
  [`esphome/dooya-node.yaml`](esphome/dooya-node.yaml) is there for that.
- **A diagnostics download**, so a bug report can be answered on the first reply.

## Installation

**From the Marketplace (HACS before Home Assistant 2026.11), recommended.** Dooya
RF Covers is listed there by default:

1. In **Settings → Marketplace**, search for **Dooya RF Covers** and install it
2. Restart Home Assistant
3. **Settings → Devices & services → Add integration → Dooya RF Covers**

This button opens its Marketplace page on your own Home Assistant:

[![Open the Dooya RF Covers repository in the Home Assistant Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=dasimon135&repository=ha-dooya&category=integration)

If the search does not find it (a list not yet refreshed, for example),
add the repository by hand as a fallback:

1. In the Marketplace, open the menu for custom repositories
2. Add `https://github.com/dasimon135/ha-dooya` as an `Integration` repository
3. Install "Dooya RF Covers"
4. Restart Home Assistant
5. **Settings → Devices & services → Add integration → Dooya RF Covers**

### Upgrading from 0.13 or earlier

The integration's domain changed from `dooya` to `dooya_rf`: `dooya` belongs to
a Home Assistant core entry that points Dooya owners to Motion Blinds, and this
integration was hiding it. Your covers come over with their remote ids, travel
times, options, devices and entity IDs, so nothing is learned or calibrated
again, and dashboards and automations that name the covers keep working. It
takes two restarts:

1. Update **Dooya RF Covers** in the Marketplace and restart Home Assistant. Your covers
   keep running on the old version for now: the Marketplace installs the new one beside
   it, in `custom_components/dooya_rf/`, and leaves `custom_components/dooya/`
   in place.
2. Delete the folder `custom_components/dooya/` yourself (with the File editor
   add-on, a Samba share or SSH), then restart Home Assistant. Do not use
   **Remove** in the Marketplace for this: it deletes the new version,
   `custom_components/dooya_rf/`, not the old one. If you skip this step,
   adding **Dooya RF Covers** stops and tells you to do it: the integration
   never deletes anything outside its own folder.
3. Go to **Settings → Devices & services → Add integration → Dooya RF Covers**
   (not the core *Dooya* entry, which leads to Motion Blinds). It lists your
   covers and offers to bring them over: accept.

Between steps 2 and 3 your covers show as unavailable, and Home Assistant
reports once *Setup failed for 'dooya': No setup or config entry setup function
defined*: the old entries are still there while `dooya` now resolves to the core
entry, which has no code. Both are expected and gone after step 3; the
notification can be dismissed.

One thing to change by hand: an automation or script that calls
`dooya.mark_open`, `dooya.mark_closed` or `dooya.set_known_position` must now
call `dooya_rf.mark_open`, `dooya_rf.mark_closed` or
`dooya_rf.set_known_position`. Debug logging is now
`custom_components.dooya_rf`. The ESPHome node needs no change.

## Manual installation

1. Copy `custom_components/dooya_rf` into your Home Assistant configuration directory
2. Restart Home Assistant
3. **Settings → Devices & services → Add integration → Dooya RF Covers**

## ESPHome Prerequisite (CC1101)

This integration drives the motors through an action exposed by your ESPHome node.

Your ESPHome node must:

- expose an action/service named `transmit_dooya`
- be integrated in Home Assistant through the ESPHome integration
- optionally expose a `remote_receiver` with `dump: dooya` if you want automatic detection from the remote

The complete, maintained node configuration is
[`esphome/dooya-node.yaml`](esphome/dooya-node.yaml) — copy that file, change
only its `substitutions` block, and you are done. It also documents the CC1101
wiring and the antenna tip.

The excerpt below shows just the two pieces this integration depends on, for
readers fitting them into an existing node:

```yaml
esphome:
  on_boot:
    priority: -100
    then:
      - cc1101.begin_rx: mycc1101

api:
  services:
    - service: transmit_dooya
      variables:
        dooya_id: int
        channel: int
        btn: int
        check: int
      then:
        - lambda: |-
            esphome::remote_base::DooyaData d{};
            d.id      = (uint32_t)dooya_id;
            d.channel = (uint8_t)channel;
            d.button  = (uint8_t)btn;
            d.check   = (uint8_t)check;
            auto call = id(rf_transmitter).transmit();
            esphome::remote_base::DooyaProtocol().encode(call.get_data(), d);
            call.set_send_times(5);
            call.set_send_wait(1000);
            call.perform();

cc1101:
  id: mycc1101
  cs_pin: 5
  frequency: 433.92MHz
  output_power: 10
  modulation_type: ASK/OOK
  symbol_rate: 5000
  filter_bandwidth: 203kHz

remote_transmitter:
  - id: rf_transmitter
    pin:
      number: 4
    carrier_duty_percent: 100%
    non_blocking: false
    on_transmit:
      then:
        - cc1101.begin_tx: mycc1101
    on_complete:
      then:
        - cc1101.begin_rx: mycc1101

remote_receiver:
  pin:
    number: 16
  dump:
    - dooya
  on_dooya:
    then:
      - if:
          condition:
            api.connected:
              state_subscription_only: true
          then:
            - homeassistant.event:
                event: esphome.dooya_received
                data_template:
                  id: "{{ dooya_id }}"
                  channel: "{{ dooya_channel | int }}"
                  button: "{{ dooya_button | int }}"
                  check: "{{ dooya_check | int }}"
                variables:
                  dooya_id: !lambda |-
                    char buf[9];
                    snprintf(buf, sizeof(buf), "%08" PRIX32, x.id);
                    return std::string(buf);
                  dooya_channel: !lambda |-
                    return std::to_string(x.channel);
                  dooya_button: !lambda |-
                    return std::to_string(x.button);
                  dooya_check: !lambda |-
                    return std::to_string(x.check);
          else:
            - logger.log:
                format: "Dooya frame received but Home Assistant is not connected through the API, event not sent"
                level: WARN
```

Coming from a node that exposed one ESPHome `button:` per shutter and per action? Those buttons are no longer needed: remove the `button:` section, update the node, and reload the ESPHome integration.

Note: *Allow the device to perform Home Assistant actions* has no bearing on this. That option gates the other direction — a device calling into Home Assistant's own services — and `homeassistant.event` is dispatched before it is consulted. If the events do not arrive, read the node's log: a frame that was never decoded is never published.

## Home Assistant Setup

1. Add the Dooya RF Covers integration
2. Select the ESPHome device that will send the commands
3. Choose one of the two setup methods:
   Manual entry if you already know the shutter identifier.
   Automatic detection from the remote if you want Home Assistant to read it for you.
4. Enter the full opening and closing travel times for that cover
5. Create one config entry per shutter

### Several remotes for one shutter

A shutter can be driven by more than one physical remote: a handheld one and a wall one, for example. Enter the other remotes in **Additional remotes**, in the setup or options dialog, as `HEX_ID:CHANNEL` separated by commas or new lines, for example:

```text
00400A7E:241, 0x00ABCDEF:6
```

You can also tick **Detect another remote** in the options dialog, save, then press a button on the new remote. Home Assistant listens for its next frame and offers to add the detected `(id, channel)` to the list.

The first remote is the main one: every command sent by Home Assistant still uses its id, channel and checksum.
 The additional remotes only track presses from the physical remote, so moving the cover from any of them keeps the estimated position in sync. Each `(id, channel)` pair can belong to only one shutter, and the main remote cannot be repeated as an additional one.

Leave the field empty to remove additional remotes from a shutter. This works even when they were stored in an older config entry, as long as the entry's options are saved once.

### What automatic detection does

Automatic detection does **not** pair the shutter and does **not** change its configuration.

It only listens to the signal sent by the physical remote control, then reads:

- the shutter identifier
- the channel

Once these values are known, Home Assistant can generate **Open**, **Stop**, and **Close** commands for the same shutter.

## Bundled Lovelace Card

The integration ships its own dashboard card — it is registered automatically, nothing to install or declare in Lovelace resources.

Add it from the dashboard card picker ("Dooya Cover Card", with a visual editor), or via YAML:

```yaml
type: custom:dooya-cover-card
entity: cover.living_room_shutter
```

The card shows:

- an **animated window** that tracks the estimated position in real time — click anywhere in the window to send the shutter to that height
- **Open / Stop / Close** buttons
- a **position slider** and **preset chips** (0 / 25 / 50 / 75 / 100 %)
- **recalibration shortcuts** calling `dooya_rf.mark_open` / `dooya_rf.mark_closed` (shown only for Dooya entities)

Options:

| Option | Default | Description |
|--------|---------|-------------|
| `entity` | — | Cover entity (required) |
| `name` | entity name | Card title |
| `layout` | `full` | `full` (full animated window), `compact` (one-line bar with up/stop/down) or `tile` (icon + name + three buttons) |
| `tile_tap` | popup | `tile` layout only: what tapping the icon/name does — the default opens the full card in a popup, `more-info` opens the standard Home Assistant dialog |
| `show_presets` | `true` | Show the preset position chips |
| `show_calibration` | `true` | Show the recalibration shortcuts |

> **`view` still works.** This option used to be called `view`, with `normal`
> where it now says `full`. Every dashboard written against those names keeps
> working, and nothing needs editing. `layout` is the name to write today: it is
> what the other cards from this author use, and what the visual editor now
> offers — opening a card there rewrites `view` as `layout` for you.

The window scenery follows the sun (`sun.sun`): sunrise and sunset tints, bright day, and a starry night with the moon. 🌙

An awning (see [Awnings](#awnings)) is drawn as a striped canopy hanging from its cassette over a bay window instead of a roller shutter. Its buttons use the same deploy and retract icons as Home Assistant's own tile card, the presets and recalibration shortcuts say *Retracted* and *Deployed*, and a click low in the picture deploys it further.

The compact layout fits dashboards with many shutters: a clickable position bar (left = closed, right = open), the up/stop/down buttons and the favorite button when one is configured. A star chip also appears in the full layout when a favorite position is set in the integration options.

The tile layout is smaller still — an icon, the name, the state and three buttons, aligned with Home Assistant's own tile cards. Tapping the icon or the name opens the full animated card in a popup, so a dense dashboard keeps the detailed view one tap away; set `tile_tap: more-info` if you would rather get the standard Home Assistant dialog. Its icon takes on a soft accent tint while the cover is open, the same way Mushroom's own cover card tints its icon by state — a plain grey dot next to Mushroom cards in the same column read as more prominent than it should, for no reason tied to its actual size.

Labels follow the Home Assistant UI language (English / French).

**Theming.** The card is a real `ha-card` and follows your theme's card surface, text and accent. A theme can also set (without the leading dashes): `dooya-accent` (active buttons and chips, hover borders, the slider — falls back to `primary-color`), `dooya-star` (the favourite-position chip), `dooya-slat-color` and `dooya-slat-shadow` (the curtain slats), `dooya-awning-fabric` and `dooya-awning-stripe` (the two colours of an awning's fabric). The window scene — sky, sun, hills, moon — is an illustration of the time of day and keeps its own colours on every theme.

## Estimated Position And Calibration

This integration can estimate the current cover position without a physical position sensor.

It works by combining:

- the configured full opening time
- the configured full closing time
- the commands sent from Home Assistant
- the RF frames received from the physical remote

Important: this remains an estimated position, not a true measured position.

If needed, you can recalibrate a cover manually with the entity services exposed by the integration:

- `dooya_rf.mark_open`
- `dooya_rf.mark_closed`
- `dooya_rf.set_known_position`

The same actions are also available as **button entities** on the shutter's device page (*Set as open*, *Set as closed*), usable directly from the UI and in automations.

### How far to trust the position

Each move that stops between the end stops lets the estimate drift a little; a
full run to an end stop (or one of the actions above) brings it back. A
diagnostic sensor, **Position confidence** (`sensor.<blind>_position_confidence`),
says where a blind stands: `high` under 5 such moves, `medium` from 5, `low`
from 10. The cover keeps its `position_confidence` and `moves_since_sync`
attributes as before.

To resync a blind that has drifted, at night when nobody minds:

```yaml
triggers:
  - trigger: time
    at: "03:00:00"
conditions:
  - condition: state
    entity_id: sensor.salon_position_confidence
    state: low
actions:
  - action: cover.close_cover
    target:
      entity_id: cover.salon
```

### Calibration assistant

Instead of measuring travel times with a stopwatch, use the two calibration buttons on the device page:

1. fully close the shutter, then press **Calibrate opening time** — the shutter starts opening
2. press **STOP** (in Home Assistant or on the physical remote) at the exact moment it is fully open
3. the measured time is saved to the integration options automatically (a notification confirms the value)
4. repeat from the open position with **Calibrate closing time**

Persistent notifications guide each step; the measurement is cancelled automatically after 240 s without a STOP.

### Favorite position

Set a **favorite position** (for example 30 %) in the integration options. A *Favorite position* button then appears on the device page (and a star chip on the bundled card) that sends the shutter there in one press — like the favorite button of real Dooya remotes.

### The remote as a trigger

Each blind has a **Remote** event entity on its device page (*Télécommande* in
French; Home Assistant derives its entity id from your names). It fires
once per press of the physical remote on that blind, with the button pressed:
`up`, `stop` or `down`. A press of the common button fires on the group cover
and on every blind it moves. Commands sent by Home Assistant never fire it.

```yaml
triggers:
  - trigger: state
    entity_id: event.salon_remote
    not_from: [unavailable, unknown]
conditions:
  - condition: state
    entity_id: event.salon_remote
    attribute: event_type
    state: down
```

Trigger on the entity's state, which changes on every press, and test the
button in a condition: a trigger on `event_type` alone would miss the second
of two `down` presses in a row.

A remote sends a press as a burst of frames and keeps sending while held, so
two presses of the same button less than a second apart count as one. The
event names the remote's button, not the direction: on an awning, `down`
deploys it.

### Awnings

A Dooya remote rolls an awning out with **DOWN**, while Home Assistant calls a deployed awning *open*. Tick **This cover is an awning (DOWN deploys it)** when you name the cover, or later in its options, and the cover becomes an awning: *Open* sends DOWN, *Close* sends UP, a press on the physical remote is read the same way, and 100 % means fully deployed. The opening time is then the time to deploy it, and the calibration buttons measure it that way. Existing covers are not affected.

A remote whose common button drives both shutters and an awning moves each of them the way its motor does: one UP opens the shutters and retracts the awning. The group cover itself follows its own setting.

### Reversed buttons

If **UP lowers** a cover and **DOWN raises** it, tick **Invert UP and DOWN** when you name the cover or later in its options. Home Assistant keeps its usual meaning (*Open* = 100 %, *Close* = 0 %) and sends the opposite physical button. The setting can be combined with the awning setting: for an awning, it means UP deploys and DOWN retracts. The event entity still reports the physical button pressed, not the resulting direction.

## Broadcast Channel (All Shutters)

Dooya multi-channel remotes have an "all" button that can move several shutters from a single RF frame. On most remotes it transmits on **channel 0**.

You can create such an entity with manual entry by setting the channel to `0`. It exposes open/close/stop only (no position estimate, since each shutter moves independently) and no position or calibration buttons, and is ideal for "close everything" automations — one RF frame instead of one per shutter.

### When the common button is not on channel 0

Some motors ignore channel 0 entirely and answer a common button of their own — channel 80, for instance ([#33](https://github.com/dasimon135/ha-dooya/issues/33)). Create that cover on the channel the remote actually sends, then tick **This cover is the remote's common button** in its *Configure* dialog. Its siblings resolve the group channel from it, and the flagged cover drops its position slider and calibration the way a channel-0 entity does.

Only one cover per remote can hold the flag, and channel 0 keeps the role automatically when no cover is flagged — installations predating the checkbox need no change.

### Which covers the common button drives

The group cover also offers **Covers driven by the common button**, both when it is created and in its options. Only covers that share its remote id (including its additional remotes) can be selected; other group covers cannot.

This setting only decides which covers Home Assistant updates when the common button is used: their estimated position and, for a press on the physical remote, their *Remote* event. It does not stop a motor from answering the button, so untick only a cover that does not move with it.

Leaving every eligible cover ticked keeps the usual behaviour: Home Assistant updates all of them. Untick a cover to leave its position alone, or clear the selection to update none. Once a cover is unticked, a cover added later has to be ticked by hand. Existing entries with no selection keep updating every cover that shares the remote id, so the setting is backwards compatible.

### Channel numbers above 16

The channel is an 8-bit field, so **any value from 0 to 255 is accepted**. Common
remotes stop at 16, but nothing in the protocol requires that, and real
installations do use higher channels — the integration was capped at 16 until a
user reported 19 shutters starting at channel 81 ([#18](https://github.com/dasimon135/ha-dooya/issues/18)).
Automatic detection reads whatever the remote sends and was never affected.

### Position sync

Group commands drive the position estimate of every selected per-channel cover that shares the remote id, whichever side the command came from:

- **the physical common button** — the node hears the frame and republishes it, and each cover resyncs on the event;
- **the group entity in Home Assistant** — the node is transmitting, so it cannot hear its own frame; the covers are driven directly instead.

The second half was only implemented in v0.11.0. Before that, a group command sent from Home Assistant moved the shutters but left every sibling's position estimate untouched.

## Position Confidence

The cover exposes two attributes reflecting how much the estimate may have drifted:

- `moves_since_sync` — number of moves that ended between the end stops since the last full open/close
- `position_confidence` — `high` (0–4), `medium` (5–9) or `low` (10+)

Every full travel to an end stop (or a manual recalibration) resets the counter. If confidence turns `low`, simply open or close the shutter fully once.

## Automation Blueprint

The repo ships a ready-to-import blueprint ([blueprints/automation/dooya/shutters_sun.yaml](blueprints/automation/dooya/shutters_sun.yaml)) that:

- closes the shutters when the sun drops below a configurable elevation
- opens them in the morning above a configurable elevation (never before a chosen time)
- optionally closes them during hot days (outdoor temperature sensor + threshold) and reopens once it cools down

It is written for shutters. Do not add an awning to it: closing an awning on a hot day retracts it, the opposite of what you want.

[![Import blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fdasimon135%2Fha-dooya%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fdooya%2Fshutters_sun.yaml)

## RF Reliability (Repeat Count)

RF433 OOK is a one-way protocol with no acknowledgement. In environments with RF interference (other 433 MHz devices, Wi-Fi, etc.), a command may occasionally be lost.

The **RF transmission repeat count** option (in the cover's **Configure** dialog: **Settings → Devices & services → Dooya RF Covers**, then the cover) controls how many times each command is sent:

| Value | Behaviour |
|-------|-----------|
| 1 | Single transmission — default, suitable for most environments |
| 2 | Two transmissions, 100 ms apart — recommended if commands are occasionally missed |
| 3 | Three transmissions — for very noisy RF environments |

Each of those transmissions is already a burst: the reference node sends every frame five times (`set_send_times(5)` in [`esphome/dooya-node.yaml`](esphome/dooya-node.yaml)), so a repeat count of 2 puts ten frames on the air.

> ⚠️ Do not exceed 3 repetitions. Some Dooya motors may interpret repeated signals as a pairing or limit-setting command.

## A Remote That Does Not Reach Every Shutter

The ESPHome node often hears a remote that a distant shutter does not. Tick
**Repeat presses from the remote** in that shutter's options, and every press
on the remote meant for it is sent again, through the node configured for that
shutter.

It is off by default and set per shutter, so tick it only where it is needed.

What it never sends again:

- a command from Home Assistant itself. The integration knows the frames it
  just sent, so a position command is never repeated and its STOP holds. This
  is why it is an option here and not an automation: with two nodes, an
  automation cannot tell Home Assistant's frame from a press on the remote;
- the LED button, which toggles and would toggle twice;
- a frame that was decoded wrongly, or that belongs to no configured shutter.

A press is sent again once, however many copies the remote sends and however
many nodes hear it. A press on the remote's common button is repeated once, by
the shutter that holds the group role, and only if the option is ticked on that
one too.

A press claims its button for two seconds. Pressing Up, Stop and Up again within
two seconds loses the second Up: press it again after a moment.

If you built a repeater as an automation before, remove it when you tick this.

## Known limitations

- **This integration does not talk to the motors.** It asks an ESPHome node with
  a **433.92 MHz OOK** radio (typically an ESP32 + CC1101) to transmit for it, and
  listens to what that node reports back. No such node, no integration — and no
  other radio will do. A Zigbee coordinator, a Z-Wave stick or a Bluetooth dongle
  cannot transmit on 433 MHz at all; this is a matter of physics, not
  configuration. See [ESPHome Prerequisite (CC1101)](#esphome-prerequisite-cc1101).
- **It speaks Dooya's OOK frame, not "433 MHz" in general.** The timings in
  [Protocol](#protocol) are Dooya's. Other manufacturers' tubular motors — A-OK,
  Somfy, Nice and the rest — use their own frames, and none of them has been
  verified against this integration. A motor being 433 MHz is not evidence that it
  will work here.
- **No acknowledgement. Every position is dead reckoning.** RF433 OOK is one-way:
  a command is transmitted and nothing comes back. The integration never learns
  what the motor actually did, only what it was told to do.
- **Position is an estimate, not a measurement.** It is computed from the
  configured travel times, so it drifts — that is expected behaviour, not a bug.
  `position_confidence` reports how far it may have drifted, and one full travel to
  an end stop resets it. See
  [Estimated Position And Calibration](#estimated-position-and-calibration).
- **The broadcast channel has no position estimate.** Channel 0 moves every paired
  shutter from one frame, and they do not travel in lockstep, so open/close/stop is
  all it exposes.
- **Never set the repeat count above 3.** Some Dooya motors read a long burst of
  repeats as a pairing or limit-setting sequence. See
  [RF Reliability (Repeat Count)](#rf-reliability-repeat-count).

## Troubleshooting

Almost every report is about the boundary between the two halves — Home Assistant
and the ESPHome node — so establish which half is broken before anything else.

### Nothing happens at all

Work down this list in order; the first three account for most reports.

1. **Is there a 433.92 MHz transmitter?** Not a Zigbee, Thread, Z-Wave or
   Bluetooth adapter — those cannot reach the band. See
   [Known limitations](#known-limitations).
2. **Is the ESPHome node adopted in Home Assistant** through the ESPHome
   integration, and online?
3. **Does it expose `transmit_dooya`?** Developer Tools → Actions, search
   `esphome`. A node that does not expose the action, or exposes it under another
   name, is the single most common cause of silence.
4. **Is the motor actually a Dooya?** A 433 MHz motor from another manufacturer
   will not respond to these frames.

### The physical remote does not update anything

Home Assistant follows the remote through the `esphome.dooya_received` event.

- Confirm the event fires at all: Developer Tools → **Events**, listen to
  `esphome.dooya_received`, then press the remote.
- If nothing fires, read the node's own log (ESPHome dashboard → **Logs**, or
  `esphome logs your-node.yaml`) and press the remote again. A decoded frame is
  logged there before it is published, so the log says which of the two halves
  is silent. Nothing in the log means the node is receiving nothing — check the
  CC1101 wiring and that `cc1101.begin_rx` runs after each transmission.
- It is **not** the *Allow the device to perform Home Assistant actions* option.
  That gates a device calling into Home Assistant's services; `dooya_received`
  is a bus event and is dispatched before that check.
- If it fires but no cover moves, compare the `channel` and remote id in the
  payload against the ones the cover was set up with.

### The position drifts

Expected: the estimate is dead-reckoned. Check `position_confidence` on the
entity. `low` means ten or more moves ended between the end stops since the last
full travel — open or close the shutter fully once and it resets.

If it drifts faster than that, the configured travel times are wrong. Use the
calibration buttons on the device page rather than a stopwatch, see
[Calibration assistant](#calibration-assistant).

### The channel number is above 16

That is fine. The channel is an 8-bit field and any value from 0 to 255 works;
common remotes stop at 16 but nothing in the protocol requires it. See
[Channel numbers above 16](#channel-numbers-above-16).

## Support

Open an issue here for anything about this integration — a bug, a question, or a
feature request. Forum threads are for general discussion and user-to-user help;
nothing raised there is tracked, and it can be lost. An issue cannot.

Before you open one, read [Known limitations](#known-limitations) and
[Troubleshooting](#troubleshooting).

To get a useful answer on the first exchange, include:

- your Home Assistant version and the version of this integration;
- the gateway — board and CC1101 module, with its ESPHome version — and the
  motor or remote model;
- the diagnostics download (device page → **⋮** → *Download diagnostics*): it
  carries the entry configuration, remote id redacted, and the current cover
  state;
- a debug log, plus what you did, what you expected, and what happened instead.

A step-by-step French walkthrough is in [docs/tuto-hacf.md](docs/tuto-hacf.md).

### Staying informed

New versions are announced here first. A short note may follow in the forum
thread, but this page is the only complete record. To hear about one:

- **the Marketplace already offers you the update**, release notes included — nothing to do;
- subscribe to `https://github.com/dasimon135/ha-dooya/releases.atom` in any RSS
  reader, or inside Home Assistant through the `feedreader` integration;
- or use **Watch → Custom → Releases** on this repository.

## Protocol

Dooya RF433 OOK — timings (µs):

| Symbol | HIGH | LOW  |
|--------|------|------|
| Header | 5000 | 1500 |
| Bit 1  | 750  | 350  |
| Bit 0  | 350  | 750  |

Frame: `header + 24-bit ID + 8-bit channel + 4-bit button + 4-bit check`

Buttons: `UP=1`, `DOWN=3`, `STOP=5`

On UP, DOWN and STOP the 4-bit check nibble repeats the button code, so it is
derived from the button at transmit time rather than configured per shutter. A
single stored value cannot be correct for all three at once. Other keys do not
follow that rule: the LED key of the DC1600A remote sends button 0 with check 15
([#14](https://github.com/dasimon135/ha-dooya/issues/14)).

Frames are encoded on the ESP32 by ESPHome's own `DooyaProtocol`. The
`dooya_protocol.py` module in this repository is a reference implementation
used by the unit tests to pin the timing table above — it is not the transmit
path.

## License

MIT
