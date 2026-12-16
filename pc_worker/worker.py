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
  python worker.py           wait for commands over MQTT (what the boot service runs); keeps
                             this checkout up to date with git (see "auto_update")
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
import threading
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
# How this computer is shown in Home Assistant (device name, the sensor's ran_on); hostname by default.
NAME = str(CONFIG.get("name") or socket.gethostname())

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
# Entity and client IDs come from the topic: stable if the computer is renamed, one set per worker.
SLUG = "".join(ch if ch.isalnum() else "_" for ch in TOPIC.lower()).strip("_")
SYNCED = os.path.join(DATA, "login_synced")  # the add-on's login_expires when we last copied it
SHUTDOWN_DELAY = int(CONFIG.get("shutdown_delay", 120))
LANG = "pt" if str(CONFIG.get("language") or CONFIG.get("locale", "")).lower().startswith("pt") else "en"

# What Home Assistant shows: entity names and the Status sensor's text, in the config's language.
TEXT = {
    "en": {"device": "AliExpress Coins", "online": "Online", "status": "Status", "collect": "Check in now",
           "tasks": "Coin tasks only", "keep_on": "Keep on (cancel shutdown)",
           "idle": "Waiting for a command", "syncing_login": "Copying the login", "checking_in": "Checking in",
           "doing_tasks": "Doing the coin tasks", "done": "Done", "session_expired": "Login expired",
           "failed": "Failed", "shutting_down": "Shutting down"},
    "pt": {"device": "AliExpress Coins", "online": "Online", "status": "Status", "collect": "Coletar agora",
           "tasks": "Só as tarefas extras", "keep_on": "Manter ligado (cancelar desligamento)",
           "idle": "Aguardando comando", "syncing_login": "Copiando o login", "checking_in": "Fazendo o check-in",
           "doing_tasks": "Fazendo as tarefas extras", "done": "Concluído", "session_expired": "Login expirado",
           "failed": "Falhou", "shutting_down": "Desligando"},
}[LANG]
# Check-in results (app.py's status) that end a run, and the phase each one ends in.
END_PHASE = {"collected": "done", "session_expired": "session_expired"}


class Status:
    """The worker's state, published retained on <topic>/status as JSON.

    phase      idle | syncing_login | checking_in | doing_tasks | done | session_expired
               | failed | shutting_down
    label      phase in the config's language (the Status sensor's state)
    the rest   detail, check_in and tasks (app.py's statuses), extra_coins,
               started_at, finished_at, shutdown_after, shutdown_at, host (the config's
               name), version (this checkout's commit), updated_at
    """

    FILE = os.path.join(DATA, "worker_status.json")

    def __init__(self):
        self.client = None
        try:  # keep the last run's result across restarts; a fresh start waits for a command
            with open(self.FILE, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}
        self.data.update(phase="idle", host=NAME, version=None, shutdown_after=False, shutdown_at=None)

    def set(self, phase=None, **fields):
        if phase:
            self.data["phase"] = phase
        self.data.update(fields)
        self.data["label"] = TEXT[self.data["phase"]]
        self.data["updated_at"] = aec.now().isoformat(timespec="seconds")
        with open(self.FILE, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False)
        if self.client is not None:
            self.client.publish(f"{TOPIC}/status", json.dumps(self.data, ensure_ascii=False), retain=True)

    def from_run(self, st):
        """Follow app.py's status while a run goes on."""
        tk = st.get("tasks") or {}
        fields = {"detail": st.get("detail") or "", "check_in": st.get("status"), "tasks": tk.get("status"),
                  "extra_coins": tk.get("coins", 0) if tk.get("date") == aec.now().date().isoformat() else 0}
        if self.data["phase"] in ("syncing_login", "checking_in", "doing_tasks") and st.get("status") == "running":
            self.set("checking_in", **fields)
        elif self.data["phase"] in ("syncing_login", "checking_in", "doing_tasks") and tk.get("status") == "running":
            self.set("doing_tasks", **fields)
        else:  # between runs, or a step finished: the numbers change, check_in() sets the final phase
            self.set(**fields)


status = Status()


# ---- keeping up to date --------------------------------------------------------
#
# "python worker.py" runs a small supervisor: it fast-forwards this git checkout,
# reinstalls the packages when requirements.txt changed, and starts the worker in a
# child process ("worker.py child"). While idle, the child checks for new commits
# every update_check_hours and exits with UPDATED when there are some; the
# supervisor then updates and starts it again on the new code.

REPO = os.path.dirname(HERE)
AUTO_UPDATE = bool(CONFIG.get("auto_update", True))
UPDATE_EVERY = max(0.25, float(CONFIG.get("update_check_hours", 6))) * 3600
UPDATED = 75  # the child's exit code when an update is waiting


def git(*args):
    try:
        return subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(args, 1, "", str(e))


def version():
    r = git("rev-parse", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else None


def can_update():
    return AUTO_UPDATE and git("rev-parse", "--abbrev-ref", "@{u}").returncode == 0


def update_waiting():
    """True when the remote branch has commits this checkout lacks (fetches first)."""
    if not can_update():
        return False
    r = git("fetch", "-q")
    if r.returncode:
        log.warning("update check: git fetch failed: %s", r.stderr.strip())
        return False
    r = git("rev-list", "--count", "HEAD..@{u}")
    return r.returncode == 0 and int(r.stdout.strip() or 0) > 0


def update():
    """Fast-forward this checkout; reinstall the packages if requirements.txt changed."""
    if not can_update():
        if AUTO_UPDATE:
            log.info("auto_update: not a git checkout with an upstream branch; not updating")
        return False
    before = version()
    r = git("pull", "--ff-only", "-q")
    if r.returncode:  # local edits or a rewritten history: keep running what is here
        log.warning("update failed, keeping %s: %s", before, r.stderr.strip())
        return False
    after = version()
    if after == before:
        return False
    log.info("updated %s -> %s", before, after)
    if git("diff", "--quiet", before, after, "--", "pc_worker/requirements.txt").returncode:
        log.info("requirements.txt changed: installing packages")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", os.path.join(HERE, "requirements.txt")])
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"])
    return True


def supervise():
    while True:
        try:
            update()
        except Exception:
            log.exception("update failed")
        # The child's stdin is a pipe only this process holds: when the supervisor ends
        # (the service is stopped), the child reads EOF and ends too, never left behind.
        child = subprocess.Popen([sys.executable, os.path.abspath(__file__), "child"], stdin=subprocess.PIPE)
        try:
            rc = child.wait()
        except KeyboardInterrupt:
            child.terminate()
            return
        if rc == UPDATED:
            continue  # update and start again at once
        log.warning("worker exited with %s; starting it again in 30 s", rc)
        time.sleep(30)  # the broker or the network may not be up yet right after boot


# ---- the add-on ------------------------------------------------------------

async def addon(method, path, **kw):
    async with ClientSession(timeout=ClientTimeout(total=120)) as s:
        async with s.request(method, ADDON + path, headers=AUTH, **kw) as r:
            body = await r.json(content_type=None)
            if r.status >= 400:
                raise RuntimeError(f"add-on {path}: HTTP {r.status} {body.get('error') if body else ''}")
            return body


async def push_to_addon(st):
    """Replaces app.push_state: the status goes to the add-on, which owns the sensor,
    and to this worker's own Status entity over MQTT."""
    status.from_run(st)
    try:
        await addon("POST", "/api/worker/state", json={**st, "ran_on": NAME})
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
    status.set("syncing_login", detail="")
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
    status.set("checking_in", started_at=aec.now().isoformat(timespec="seconds"), finished_at=None,
               shutdown_at=None, detail="", check_in=None, tasks=None)
    copied = await sync_login()
    status.set("checking_in")
    await aec.run_collect(tasks_only=tasks_only)
    st = aec.load_status()
    if st.get("status") == "session_expired" and not copied:
        log.info("this PC's login copy was refused; copying it again and retrying")
        if os.path.exists(SYNCED):
            os.remove(SYNCED)
        await sync_login(force=True)
        status.set("checking_in")
        await aec.run_collect(tasks_only=tasks_only)
        st = aec.load_status()
    await push_to_addon(st)  # in case a step's push was lost
    status.set(END_PHASE.get(st.get("status"), "failed"), finished_at=aec.now().isoformat(timespec="seconds"))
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
    if ok:
        at = aec.now() + aec.datetime.timedelta(seconds=SHUTDOWN_DELAY)
        status.set("shutting_down", shutdown_at=at.isoformat(timespec="seconds"))


def cancel_shutdown():
    """Keep the computer on: cancel a pending shutdown, and drop the one the current run would do."""
    status.data["shutdown_after"] = False
    if status.data["phase"] == "shutting_down":
        status.set("done", shutdown_at=None)
    else:
        status.set()
    if sys.platform == "win32":
        _run(["shutdown", "/a"])
    elif sys.platform == "darwin":  # macOS shutdown has no -c: the pending one is a process
        _run(["sudo", "-n", "killall", "shutdown"])
    else:
        _run(["sudo", "-n", "shutdown", "-c"])


# ---- MQTT ------------------------------------------------------------------

def discovery(client):
    """One Home Assistant device per worker: Online, Status and three buttons.

    Named after the topic, not the host: stable if the computer is renamed, and
    one set of entities per worker when there are several.
    """
    slug = SLUG
    device = {"identifiers": [f"{slug}_worker"], "name": f"{TEXT['device']} ({NAME})",
              "manufacturer": "ha-aliexpress-coins", "model": "Worker",
              "configuration_url": "https://github.com/mmzanes/ha-aliexpress-coins/tree/main/pc_worker"}
    online = {"availability_topic": f"{TOPIC}/availability"}

    def entity(component, key, entity_id, **config):
        client.publish(f"homeassistant/{component}/{slug}_{key}/config", json.dumps(
            {"unique_id": f"{slug}_{key}", "default_entity_id": f"{component}.{entity_id}",
             "device": device, **config}, ensure_ascii=False), retain=True)

    def button(key, command, icon):
        entity("button", key, f"{slug}_{key}", name=TEXT[key], icon=icon,
               command_topic=f"{TOPIC}/command", payload_press=json.dumps(command), **online)

    # The connectivity sensor keeps its first unique_id so existing automations keep it.
    client.publish(f"homeassistant/binary_sensor/{slug}_worker/config", json.dumps({
        "name": TEXT["online"], "unique_id": f"{slug}_worker", "default_entity_id": f"binary_sensor.{slug}",
        "device_class": "connectivity", "state_topic": f"{TOPIC}/availability",
        "payload_on": "online", "payload_off": "offline", "device": device}, ensure_ascii=False), retain=True)
    entity("sensor", "status", f"{slug}_status", name=TEXT["status"], icon="mdi:hand-coin",
           state_topic=f"{TOPIC}/status", value_template="{{ value_json.label }}",
           json_attributes_topic=f"{TOPIC}/status", **online)
    button("collect", {"action": "collect", "shutdown": False}, "mdi:hand-coin")
    button("tasks", {"action": "tasks", "shutdown": False}, "mdi:format-list-checks")
    button("keep_on", {"action": "cancel_shutdown"}, "mdi:power-plug")


async def serve():
    import paho.mqtt.client as mqtt

    loop = asyncio.get_running_loop()
    commands = asyncio.Queue()
    m = CONFIG["mqtt"]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"aliexpress-coins-{SLUG}")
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
        loop.call_soon_threadsafe(status.set)  # republish the current state (retained)

    def on_message(c, userdata, msg):
        try:
            cmd = json.loads(msg.payload or b"{}")
        except ValueError:
            cmd = {"action": msg.payload.decode(errors="replace").strip()}
        if not isinstance(cmd, dict):
            cmd = {"action": str(cmd)}
        if str(cmd.get("action")).lower() == "cancel_shutdown":  # now, even in the middle of a run
            log.info("command: %s", cmd)
            loop.call_soon_threadsafe(cancel_shutdown)
            return
        loop.call_soon_threadsafe(commands.put_nowait, cmd)

    status.client = client
    status.data["version"] = await asyncio.to_thread(version)
    client.on_connect, client.on_message = on_connect, on_message
    client.reconnect_delay_set(1, 30)
    client.connect_async(m["host"], int(m.get("port", 1883)), keepalive=30)
    client.loop_start()
    busy = False

    async def watch_for_updates():
        while True:
            await asyncio.sleep(UPDATE_EVERY)
            if not busy and commands.empty() and await asyncio.to_thread(update_waiting):
                log.info("an update is waiting: restarting to apply it")
                commands.put_nowait({"action": "_restart"})
                return

    watcher = asyncio.create_task(watch_for_updates()) if can_update() else None
    try:
        while True:
            cmd = await commands.get()
            action = str(cmd.get("action") or "collect").lower()
            if action == "_restart":
                return UPDATED
            log.info("command: %s", cmd)
            if action not in ("collect", "tasks"):
                log.warning("unknown action %r", action)
                continue
            status.data["shutdown_after"] = bool(cmd.get("shutdown"))
            busy = True
            try:
                st = await check_in(tasks_only=action == "tasks")
                result = {"status": st.get("status"), "detail": st.get("detail"),
                          "tasks_status": (st.get("tasks") or {}).get("status")}
            except Exception as e:
                log.exception("run failed")
                result = {"status": "error", "detail": f"{type(e).__name__}: {e}"[:500]}
                await push_to_addon({**aec.load_status(), "status": "error", "detail": result["detail"],
                                     "checked_at": aec.now().isoformat(timespec="seconds")})
                status.set("failed", detail=result["detail"], finished_at=aec.now().isoformat(timespec="seconds"))
            # "Keep on" during the run clears shutdown_after: the computer then stays on.
            result["shutdown"] = status.data["shutdown_after"]
            info = client.publish(f"{TOPIC}/result", json.dumps(result))
            try:
                info.wait_for_publish(10)
            except (RuntimeError, ValueError) as e:  # broker gone: Home Assistant times out and says so
                log.warning("result not published: %s", e)
            busy = False
            if result["shutdown"]:
                shutdown_computer()
    finally:
        if watcher:
            watcher.cancel()
        try:
            client.publish(f"{TOPIC}/availability", "offline", retain=True).wait_for_publish(5)
        except (RuntimeError, ValueError):
            pass
        client.loop_stop()


async def check():
    import paho.mqtt.client as mqtt

    m = CONFIG["mqtt"]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"aliexpress-coins-check-{SLUG}")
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
        supervise()
    elif what == "child":
        def end_with_parent():
            try:  # unbuffered: a buffered read blocks interpreter shutdown
                while os.read(0, 4096):
                    pass
            except OSError:
                return
            log.info("the supervisor is gone; stopping")
            os._exit(0)

        threading.Thread(target=end_with_parent, daemon=True).start()
        try:
            rc = asyncio.run(serve()) or 1  # serve() returns only for an update
        except KeyboardInterrupt:
            rc = 0
        logging.shutdown()
        os._exit(rc)  # not sys.exit: the stdin thread is still reading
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
