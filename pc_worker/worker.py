"""AliExpress coins check-in on any computer (Windows, macOS or Linux), started from
Home Assistant over MQTT.

The add-on on the Raspberry Pi stays where the login, the panel and
sensor.aliexpress_coins live. This worker only does the heavy part, the Chromium
run, with the add-on's own code (../aliexpress_coins/app.py imported as a library):

  1. Home Assistant wakes the computer (e.g. Wake on LAN) and waits for this worker's
     availability topic to say "online".
  2. It publishes {"action": "collect", "shutdown": true|false} on <topic>/command.
  3. The worker copies the add-on's login when it changed (GET /api/worker/login on
     the add-on's port 8100), runs the check-in and the coin tasks, and reports every
     step to the add-on (POST /api/worker/state), which updates the panel and the sensor.
  4. It publishes the result on <topic>/result once the whole run is over and, if
     asked, shuts the computer down after a warning; {"action": "cancel_shutdown"}
     (or the system's own cancel command) stops it.

Nothing here is tied to one computer: each one gets its own config.json, and a
different "topic" for each when there are several.

Usage (python 3.10+):
  python worker.py           wait for commands over MQTT (what the scheduled task runs)
  python worker.py check     test the MQTT broker and the add-on, then exit
  python worker.py run       one check-in now, without MQTT (for testing)
  python worker.py show      open the worker's Chromium on the coins page, to look at it

Settings: config.json next to this file (see config.example.json).
"""
import asyncio
import json
import logging
import os
import socket
import subprocess
import sys
import time
from logging.handlers import RotatingFileHandler

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))


def default_data_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "aliexpress_coins")


DATA = os.path.expanduser(os.path.expandvars(CONFIG.get("data_dir") or default_data_dir()))
os.makedirs(DATA, exist_ok=True)
HOST = socket.gethostname()

# app.py reads these when imported.
os.environ["AEC_DATA"] = DATA
# null/absent: a visible-style (headed) Chromium where there is a screen to draw on, headless elsewhere.
_headless = CONFIG.get("headless")
if _headless is None:
    _headless = not (sys.platform == "win32" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
os.environ["AEC_HEADLESS"] = "1" if _headless else "0"
with open(os.path.join(DATA, "options.json"), "w", encoding="utf-8") as f:
    json.dump({"locale": CONFIG.get("locale", "pt-BR"), "extra_tasks": bool(CONFIG.get("extra_tasks", True))}, f)

CONSOLE = bool(sys.stderr and sys.stderr.isatty())
_handlers = [RotatingFileHandler(os.path.join(DATA, "worker.log"), maxBytes=1 << 20, backupCount=3, encoding="utf-8")]
if CONSOLE:
    for _stream in (sys.stdout, sys.stderr):  # a Windows console may not be UTF-8: never fail on a character
        _stream.reconfigure(errors="replace")
    _handlers.append(logging.StreamHandler())
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=_handlers)
log = logging.getLogger("worker")


class _ToLog:  # app.py reports with print(); under the scheduled task there is no console
    def write(self, text):
        if text.strip():
            log.info(text.rstrip())

    def flush(self):
        pass


if not CONSOLE:
    sys.stdout = sys.stderr = _ToLog()

sys.path.insert(0, os.path.join(HERE, "..", "aliexpress_coins"))
import app as aec  # noqa: E402  (after AEC_DATA is set)
import login_import  # noqa: E402
from aiohttp import ClientSession, ClientTimeout  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

# The panel's extension setup code, "http://host:8100/#token", carries both.
_addr, _, _token = CONFIG["setup_code"].strip().partition("#")
ADDON = _addr.rstrip("/")
AUTH = {"Authorization": f"Bearer {_token}"}
TOPIC = CONFIG.get("topic", "aliexpress_coins/pc").rstrip("/")
SYNCED = os.path.join(DATA, "login_synced")  # the add-on's login_expires when we last copied it
SHUTDOWN_DELAY = int(CONFIG.get("shutdown_delay", 120))


# ---- the add-on ------------------------------------------------------------

async def addon(method, path, **kw):
    async with ClientSession(timeout=ClientTimeout(total=120)) as s:
        async with s.request(method, ADDON + path, headers=AUTH, **kw) as r:
            body = await r.json(content_type=None)
            if r.status >= 400:
                raise RuntimeError(f"add-on {path}: HTTP {r.status} {body.get('error') if body else ''}")
            return body


async def push_to_addon(st):
    """Replaces app.push_state: the status goes to the add-on, which owns the sensor."""
    try:
        await addon("POST", "/api/worker/state", json={**st, "ran_on": HOST})
    except Exception as e:  # the run goes on; the final state is sent again at the end
        log.warning("push to add-on failed: %s", e)


aec.push_state = push_to_addon


def read_synced():
    try:
        with open(SYNCED, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


async def sync_login(force=False):
    """Copy the add-on's login into this PC's profile when it changed. True if copied."""
    expires = (await addon("GET", "/ping")).get("login_expires") or ""
    if not force and read_synced() == expires and os.path.isdir(aec.PROFILE):
        return False
    body = await addon("GET", "/api/worker/login")
    cookies = login_import.parse(json.dumps(body["cookies"]))
    os.makedirs(aec.PROFILE, exist_ok=True)
    async with async_playwright() as pw:
        ctx = await aec.launch(pw)
        try:
            await login_import.apply(ctx, cookies)
        finally:
            await ctx.close()
    with open(SYNCED, "w", encoding="utf-8") as f:
        f.write(body.get("login_expires") or expires)
    log.info("login copied from the add-on: %d cookies, valid until %s", len(cookies), expires)
    return True


# ---- the run ---------------------------------------------------------------

async def check_in(tasks_only=False):
    """Copy the login if needed, run, and retry once with a fresh copy if it was refused."""
    copied = await sync_login()
    await aec.run_collect(tasks_only=tasks_only)
    st = aec.load_status()
    if st.get("status") == "session_expired" and not copied:
        log.info("this PC's login copy was refused; copying it again and retrying")
        if os.path.exists(SYNCED):
            os.remove(SYNCED)
        await sync_login(force=True)
        await aec.run_collect(tasks_only=tasks_only)
        st = aec.load_status()
    await push_to_addon(st)  # in case a step's push was lost
    return st


def _run(cmd):
    r = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if r.returncode:
        log.warning("%s failed (%d): %s", " ".join(cmd), r.returncode, (r.stderr or r.stdout).strip())
    return r.returncode == 0


def shutdown_computer():
    """Shut down after SHUTDOWN_DELAY seconds, with the system's own warning.

    macOS and Linux need root for this: install.sh adds a sudoers rule for exactly
    these commands, which run with sudo -n (never a password prompt).
    """
    minutes = max(1, round(SHUTDOWN_DELAY / 60))
    msg = f"AliExpress Coins: done, shutting down in {minutes} min"
    if sys.platform == "win32":
        ok = _run(["shutdown", "/s", "/t", str(SHUTDOWN_DELAY), "/c", msg + ". Cancel: shutdown /a"])
    else:  # macOS and Linux shutdown both take +minutes and a message
        ok = _run(["sudo", "-n", "shutdown", "-h", f"+{minutes}", msg])
    log.info("shutdown in %d min%s", minutes, "" if ok else " FAILED")


def cancel_shutdown():
    if sys.platform == "win32":
        _run(["shutdown", "/a"])
    elif sys.platform == "darwin":  # macOS shutdown has no -c: the pending one is a process
        _run(["sudo", "-n", "killall", "shutdown"])
    else:
        _run(["sudo", "-n", "shutdown", "-c"])


# ---- MQTT ------------------------------------------------------------------

def discovery(client):
    """An MQTT binary_sensor in Home Assistant that is on while this worker runs."""
    # Named after the topic, not the host: one entity per worker, stable if the computer is renamed.
    slug = "".join(ch if ch.isalnum() else "_" for ch in TOPIC.lower()).strip("_")
    uid = f"{slug}_worker"
    client.publish(f"homeassistant/binary_sensor/{uid}/config", json.dumps({
        "name": "AliExpress worker",
        "unique_id": uid,
        "default_entity_id": f"binary_sensor.{slug}",
        "device_class": "connectivity",
        "state_topic": f"{TOPIC}/availability",
        "payload_on": "online",
        "payload_off": "offline",
        "device": {"identifiers": [uid], "name": f"AliExpress Coins worker ({HOST})", "manufacturer": "ha-aliexpress-coins"},
    }), retain=True)


async def serve():
    import paho.mqtt.client as mqtt

    loop = asyncio.get_running_loop()
    commands = asyncio.Queue()
    m = CONFIG["mqtt"]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"aliexpress-coins-{HOST}")
    if m.get("username"):
        client.username_pw_set(m["username"], m.get("password"))
    client.will_set(f"{TOPIC}/availability", "offline", retain=True)

    def on_connect(c, userdata, flags, reason, props):
        if reason.is_failure:
            log.error("MQTT refused the connection: %s", reason)
            return
        log.info("MQTT connected")
        c.subscribe(f"{TOPIC}/command")
        discovery(c)
        c.publish(f"{TOPIC}/availability", "online", retain=True)

    def on_message(c, userdata, msg):
        try:
            cmd = json.loads(msg.payload or b"{}")
        except ValueError:
            cmd = {"action": msg.payload.decode(errors="replace").strip()}
        if not isinstance(cmd, dict):
            cmd = {"action": str(cmd)}
        loop.call_soon_threadsafe(commands.put_nowait, cmd)

    client.on_connect, client.on_message = on_connect, on_message
    client.reconnect_delay_set(1, 30)
    client.connect_async(m["host"], int(m.get("port", 1883)), keepalive=30)
    client.loop_start()
    try:
        while True:
            cmd = await commands.get()
            action = str(cmd.get("action") or "collect").lower()
            log.info("command: %s", cmd)
            if action == "cancel_shutdown":
                cancel_shutdown()
                continue
            if action not in ("collect", "tasks"):
                log.warning("unknown action %r", action)
                continue
            try:
                st = await check_in(tasks_only=action == "tasks")
                result = {"status": st.get("status"), "detail": st.get("detail"),
                          "tasks_status": (st.get("tasks") or {}).get("status")}
            except Exception as e:
                log.exception("run failed")
                result = {"status": "error", "detail": f"{type(e).__name__}: {e}"[:500]}
                await push_to_addon({**aec.load_status(), "status": "error", "detail": result["detail"],
                                     "checked_at": aec.now().isoformat(timespec="seconds")})
            result["shutdown"] = bool(cmd.get("shutdown"))
            info = client.publish(f"{TOPIC}/result", json.dumps(result))
            try:
                info.wait_for_publish(10)
            except (RuntimeError, ValueError) as e:  # broker gone: Home Assistant times out and says so
                log.warning("result not published: %s", e)
            if cmd.get("shutdown"):
                shutdown_computer()
    finally:
        try:
            client.publish(f"{TOPIC}/availability", "offline", retain=True).wait_for_publish(5)
        except (RuntimeError, ValueError):
            pass
        client.loop_stop()


async def check():
    import paho.mqtt.client as mqtt

    m = CONFIG["mqtt"]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"aliexpress-coins-check-{HOST}")
    if m.get("username"):
        client.username_pw_set(m["username"], m.get("password"))
    try:
        client.connect(m["host"], int(m.get("port", 1883)), keepalive=10)
        client.disconnect()
        print("MQTT: ok")
    except Exception as e:
        print("MQTT: FAILED -", e)
    try:
        print("Add-on: ok, login valid until", (await addon("GET", "/ping")).get("login_expires"))
    except Exception as e:
        print("Add-on: FAILED -", e)


async def show():
    async with async_playwright() as pw:
        ctx = await aec.launch(pw)
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(aec.COIN_URL, wait_until="domcontentloaded")
        print("Close the browser window to finish.")
        await ctx.wait_for_event("close", timeout=0)


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if what == "serve":
        while True:  # the broker or the network may not be up yet right after boot
            try:
                asyncio.run(serve())
            except KeyboardInterrupt:
                return
            except Exception:
                log.exception("worker stopped; restarting in 30 s")
                time.sleep(30)
    elif what == "check":
        asyncio.run(check())
    elif what == "run":
        st = asyncio.run(check_in())
        print(json.dumps({k: st.get(k) for k in ("status", "detail", "last_success")}, ensure_ascii=False))
    elif what == "show":
        os.environ["AEC_HEADLESS"] = "0"
        aec.HEADLESS = False
        asyncio.run(show())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
