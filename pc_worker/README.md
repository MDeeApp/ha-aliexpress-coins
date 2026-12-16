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

1. Clone this repository on the computer with git (on Windows: `winget install Git.Git`
   first). A clone is what lets the worker keep itself up to date (`auto_update`):

   ```
   git clone https://github.com/mmzanes/ha-aliexpress-coins
   ```
2. Run the installer from `pc_worker`:
   - **Windows:** `.\install.ps1` in an administrator PowerShell. It adds the scheduled
     task **AliExpress Coins Worker**, which starts at boot, before anyone logs in.
   - **macOS / Linux:** `./install.sh` as the user that should run the worker. It adds a
     boot service (a LaunchDaemon on macOS, a systemd unit on Linux) and a sudoers rule
     that allows only `shutdown` (and cancelling it) without a password.

   The first run creates `config.json` and stops. Fill it in and run the installer again:

   | Key | |
   |---|---|
   | `name` | how this computer is shown in Home Assistant (device name, the sensor's `ran_on`); empty: its hostname |
   | `mqtt` | broker host, port, user and password |
   | `setup_code` | in the add-on panel, **Import login from a computer** → **Copy** next to the setup code. If its address is not how this computer reaches Home Assistant, change it |
   | `topic` | MQTT topic prefix; default `aliexpress_coins/pc`. Different for each worker |
   | `locale`, `extra_tasks` | as in the add-on's options; `locale` also picks the language of the entities (`pt…` Portuguese, else English) |
   | `headless` | `null` (default): a normal Chromium where there is a screen, headless elsewhere. Set `true` if runs fail with a browser error |
   | `shutdown_delay` | seconds of warning before a shutdown; default 120 |
   | `auto_update` | `true` (default): the worker keeps its clone up to date, see below |
   | `update_check_hours` | how often an idle worker looks for updates; default 6 |
   | `data_dir` | optional; default `%LOCALAPPDATA%\aliexpress_coins`, `~/Library/Application Support/aliexpress_coins` or `~/.local/share/aliexpress_coins` |

3. The installer tests the broker and the add-on (`MQTT: ok`, `Add-on: ok`) and starts the
   worker. In Home Assistant the worker's device appears (see below).

Test without Home Assistant: `worker.py run` (one check-in now) or `worker.py show`
(opens the worker's Chromium on the coins page), with the Python the installer used.

## Updates

With `auto_update` on, the boot service runs a small supervisor around the worker. At
every start it fast-forwards the clone (`git pull --ff-only`) and, when
`requirements.txt` changed, reinstalls the packages and Chromium. While the worker is
idle it checks for new commits every `update_check_hours`; when there are some, it
restarts on the new code between runs, never during one. Your `config.json` is not
tracked by git, so updates never touch it. A clone with local edits that conflict is
left as it is (logged in `worker.log`). The Status entity's `version` attribute shows
the commit the worker runs.

## In Home Assistant

The worker adds one device over MQTT discovery, **AliExpress Coins (<name>)**,
named in the `locale`'s language (Portuguese or English). With the default topic:

| Entity | |
|---|---|
| `binary_sensor.aliexpress_coins_pc` | **Online**: the worker is running |
| `sensor.aliexpress_coins_pc_status` | **Status**: waiting, copying the login, checking in, doing the coin tasks, done, login expired, failed, shutting down. Its attributes: `phase` (the same as a key, for automations), `detail`, `check_in`, `tasks`, `extra_coins`, `started_at`, `finished_at`, `shutdown_after`, `shutdown_at`, `host` (the `name`), `version` |
| `button.aliexpress_coins_pc_collect` | **Check in now** on this computer (it stays on) |
| `button.aliexpress_coins_pc_tasks` | **Coin tasks only** |
| `button.aliexpress_coins_pc_keep_on` | **Keep on**: cancels a shutdown that is counting down, or the one the current run would do |

The buttons and Status are unavailable while the computer is off. The add-on's
`sensor.aliexpress_coins` still has the coins result, with `ran_on` naming the computer.

### Wake, collect and turn off: the script blueprint

[![Import the blueprint](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fmmzanes%2Fha-aliexpress-coins%2Fblob%2Fmain%2Fblueprints%2Fscript%2Faliexpress_coins_worker.yaml)

`blueprints/script/aliexpress_coins_worker.yaml` makes a script that does the whole
cycle: wakes the computer if the worker is offline (with your Wake on LAN button),
asks it to check in, waits for the result, and has it shut down afterwards if it was
off before. When you run it you choose **Turn the computer off afterwards**: only if
it was off (default), always or never. If the worker does not come online, it can
check in with the add-on instead.

Create a script from the blueprint, then run it from the script's page, a dashboard
button, or your daily automation:

```yaml
triggers:
  - trigger: time
    at: "09:00:00"
actions:
  - action: script.aliexpress_coins_collect_on_pc   # your script
    response_variable: result
  # result.status: collected, session_expired, error, timeout, offline, ...
  # result.ran_on: worker, addon or none
```

## MQTT topics

| Topic | |
|---|---|
| `<topic>/availability` | `online` / `offline` (retained; `offline` is the MQTT will) |
| `<topic>/status` | the Status entity's JSON, retained, at every step |
| `<topic>/command` | commands, below |
| `<topic>/result` | once per run, when it is over: `{"status", "detail", "tasks_status", "shutdown"}` |

| Command payload | |
|---|---|
| `{"action": "collect", "shutdown": false}` | check-in and coin tasks |
| `{"action": "tasks"}` | only the coin tasks |
| `{"action": "cancel_shutdown"}` | keep the computer on; handled at once, even during a run |

With `"shutdown": true`, the worker shuts the computer down `shutdown_delay` seconds
after the run; the system shows its own warning.

## Notes

- The add-on's port 8100 now also hands out the login cookies to whoever has the token.
  Keep the setup code private, and use **Make a new token** in the panel if it leaks
  (then update `config.json` on every worker).
- The worker's Chromium profile and `worker.log` are in its `data_dir`.
- Windows: the task keeps running across Fast Startup, so the worker comes back online
  after a wake even when the computer was shut down from the Start menu.
