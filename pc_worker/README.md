# Worker: run the check-in on another computer

Chromium is heavy for a Raspberry Pi. This worker lets any computer on your network
(Windows, macOS or Linux) do the check-in and the coin tasks instead. Home Assistant
can wake it (Wake on LAN), sends the command over MQTT, and turns it off again
afterwards if it was off before.

The add-on stays installed: it keeps the login (panel, Chrome extension), the panel
and `sensor.aliexpress_coins`. The worker imports `../aliexpress_coins/app.py` and
runs the same check-in in a Chromium on its computer. It copies the add-on's login
when it changes and reports every step back to the add-on, so the panel and the
sensor look the same as before (the sensor's `ran_on` attribute names the computer).

```
HA ──Wake on LAN──▶ computer boots ──▶ worker online   (<topic>/availability)
HA ──MQTT {"action":"collect","shutdown":true}──▶ worker   (<topic>/command)
worker ──GET /api/worker/login, POST /api/worker/state──▶ add-on :8100
worker ──MQTT result──▶ HA   (<topic>/result) ──▶ shutdown after a warning
```

Nothing in the repository names a computer. Each one gets its own `config.json`;
with several workers, give each a different `topic`.

## Requirements

- The add-on at 0.10.0 or later, with `8100/tcp` mapped (the port the Chrome
  extension uses).
- An MQTT broker that Home Assistant uses (e.g. the Mosquitto broker app) and a user for
  the worker.
- Python 3.10 or later on the computer (`py -3` on Windows, `python3` elsewhere).
- To wake the computer: Wake on LAN turned on in its firmware and network card, and a
  Wake on LAN button in Home Assistant (the **Wake on LAN** integration). Without it,
  the worker still works while the computer is on.

## Install

1. Copy this repository (at least `aliexpress_coins/` and `pc_worker/`) to the computer.
2. Run the installer from `pc_worker`:
   - **Windows:** `.\install.ps1` in an administrator PowerShell. It adds the scheduled
     task **AliExpress Coins Worker**, which starts at boot, before anyone logs in.
   - **macOS / Linux:** `./install.sh` as the user that should run the worker. It adds a
     boot service (a LaunchDaemon on macOS, a systemd unit on Linux) and a sudoers rule
     that allows only `shutdown` (and cancelling it) without a password.

   The first run creates `config.json` and stops. Fill it in and run the installer again:

   | Key | |
   |---|---|
   | `mqtt` | broker host, port, user and password |
   | `setup_code` | in the add-on panel, **Import login from a computer** → **Copy** next to the setup code. If its address is not how this computer reaches Home Assistant, change it |
   | `topic` | MQTT topic prefix; default `aliexpress_coins/pc`. Different for each worker |
   | `locale`, `extra_tasks` | as in the add-on's options |
   | `headless` | `null` (default): a normal Chromium where there is a screen, headless elsewhere. Set `true` if runs fail with a browser error |
   | `shutdown_delay` | seconds of warning before a shutdown; default 120 |
   | `data_dir` | optional; default `%LOCALAPPDATA%\aliexpress_coins`, `~/Library/Application Support/aliexpress_coins` or `~/.local/share/aliexpress_coins` |

3. The installer tests the broker and the add-on (`MQTT: ok`, `Add-on: ok`) and starts the
   worker. In Home Assistant a binary sensor named after the topic turns on:
   `binary_sensor.aliexpress_coins_pc` for the default topic.

Test without Home Assistant: `worker.py run` (one check-in now) or `worker.py show`
(opens the worker's Chromium on the coins page), with the Python the installer used.

## Commands (`<topic>/command`)

| Payload | |
|---|---|
| `{"action": "collect", "shutdown": false}` | check-in and coin tasks |
| `{"action": "tasks"}` | only the coin tasks |
| `{"action": "cancel_shutdown"}` | cancel a shutdown that is counting down |

When the whole run is over, the worker publishes `{"status", "detail", "tasks_status",
"shutdown"}` on `<topic>/result`. With `"shutdown": true` it then shuts the computer down
after `shutdown_delay` seconds; the system shows its own warning.

## Home Assistant automation

Replace the two entities in `variables` with yours. The automation wakes the computer
only if the worker is offline, asks it to shut down only in that case, and falls back to
a check-in in the add-on if the worker does not come online.

```yaml
alias: AliExpress - Collect coins on a computer
mode: single
triggers:
  - trigger: time
    at: "09:00:00"
variables:
  worker: binary_sensor.aliexpress_coins_pc   # from the worker's topic
  wake_button: button.wake_on_lan_my_computer # your Wake on LAN button
actions:
  - variables:
      was_on: "{{ is_state(worker, 'on') }}"
  - if:
      - "{{ not was_on }}"
    then:
      - action: button.press
        target:
          entity_id: "{{ wake_button }}"
      - wait_template: "{{ is_state(worker, 'on') }}"
        timeout: "00:08:00"
        continue_on_timeout: true
  - if:
      - "{{ is_state(worker, 'on') }}"
    then:
      - action: mqtt.publish
        data:
          topic: aliexpress_coins/pc/command
          payload: "{{ {'action': 'collect', 'shutdown': not was_on} | to_json }}"
      - wait_for_trigger:
          - trigger: mqtt
            topic: aliexpress_coins/pc/result
        timeout: "01:15:00"
        continue_on_timeout: true
    else:
      - action: hassio.addon_stdin
        data:
          addon: <your add-on slug>_aliexpress_coins
          input: collect
```

Add your notifications after it, on `sensor.aliexpress_coins`, as with the add-on alone.

## Notes

- The add-on's port 8100 now also hands out the login cookies to whoever has the token.
  Keep the setup code private, and use **Make a new token** in the panel if it leaks
  (then update `config.json` on every worker).
- The worker's Chromium profile and `worker.log` are in its `data_dir`.
- Windows: the task keeps running across Fast Startup, so the worker comes back online
  after a wake even when the computer was shut down from the Start menu.
