"""Big-tile TV remote for the tablet: one tap changes the MagentaTV channel through the BroadLink,
and the day's automatic switch plan runs in the background.

  python remote.py learn    record the decoder remote's keys still missing
  python remote.py learn all record every key again
  python remote.py check    exit 0 only when every key is recorded
  python remote.py serve    start the remote for the tablet
  python remote.py test 318 send one channel number
"""

import base64
import datetime as dt
import json
import socket
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "remote.json").read_text(encoding="utf-8"))
# Τοπικές ρυθμίσεις του υπολογιστή (π.χ. broadlink_host, listen_host), εκτός GitHub.
for _local in (ROOT.parent.parent / "local.json", ROOT / "local.json"):
    try:
        CFG.update(json.loads(_local.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError):
        pass
if len(sys.argv) > 2 and sys.argv[1] == "demo":
    CFG["today_url"] = sys.argv[2]
CODES_FILE = ROOT / "codes.json"
PAGE = (ROOT / "remote.html").read_text(encoding="utf-8")
if sys.stdout is None:
    _log = ROOT / "remote.log"
    if _log.exists() and _log.stat().st_size > 1_000_000:
        _log.replace(ROOT / "remote.old.log")
    sys.stdout = sys.stderr = open(_log, "a", encoding="utf-8", buffering=1)
CACHE_TODAY = ROOT / "today.cache.json"
CACHE_BOARD = ROOT / "board.cache.html"
LABELS = {"ok": "OK", "vol_up": "Φωνή +", "vol_down": "Φωνή −", "mute": "Σίγαση"}


class FakeDevice:
    def __init__(self):
        self.sent = []

    def send_data(self, packet):
        self.sent.append(packet)
        print("demo send", packet[:6])


def find_device(keep_trying=False, quit_on_fail=True):
    import broadlink
    while True:
        try:
            if CFG.get("broadlink_host"):
                dev = broadlink.hello(CFG["broadlink_host"])
            else:
                found = [d for d in broadlink.discover(timeout=6, local_ip_address=lan_ip())
                         if hasattr(d, "send_data")]
                if not found:
                    raise LookupError("no device")
                dev = found[0]
            dev.auth()
            break
        except Exception as e:
            msg = ("Δεν βρέθηκε BroadLink στο δίκτυο. Ο υπολογιστής και το BroadLink πρέπει να είναι "
                   "στο ίδιο Wi-Fi, και στην εφαρμογή BroadLink το κλείδωμα της συσκευής πρέπει να είναι "
                   f"απενεργοποιημένο. ({e.__class__.__name__})")
            if not keep_trying:
                if quit_on_fail:
                    sys.exit(msg)
                raise RuntimeError(msg)
            print(f"{dt.datetime.now():%H:%M:%S} {msg}")
            time.sleep(30)
    print(f"BroadLink: {dev.host[0]} ({dev.model or dev.type})")
    return dev


def load_codes():
    return json.loads(CODES_FILE.read_text(encoding="utf-8")) if CODES_FILE.exists() else {}


def missing_keys():
    codes = load_codes()
    return [k for k in CFG["keys_to_learn"] if k not in codes]


def learn(relearn=False):
    import broadlink.exceptions as bx
    dev = find_device()
    codes = {} if relearn else load_codes()
    todo = [k for k in CFG["keys_to_learn"] if k not in codes]
    for key in todo:
        label = LABELS.get(key, key)
        input(f"\nΠλήκτρο «{label}»: πάτα Enter, μετά σημάδεψε το τηλεκοντρόλ του αποκωδικοποιητή "
              f"στο BroadLink και πάτα μία φορά το «{label}».")
        dev.enter_learning()
        packet = None
        for _ in range(30):
            time.sleep(1)
            try:
                packet = dev.check_data()
                break
            except (bx.ReadError, bx.StorageError):
                continue
        if packet is None:
            print(f"Δεν πιάστηκε το «{label}». Θα ξαναζητηθεί στο τέλος.")
            continue
        codes[key] = base64.b64encode(packet).decode()
        CODES_FILE.write_text(json.dumps(codes, indent=1), encoding="utf-8")
        print(f"Αποθηκεύτηκε το «{label}».")
    left = missing_keys()
    if left:
        print("\nΛείπουν ακόμα: " + ", ".join(LABELS.get(k, k) for k in left))


class Remote:
    def __init__(self, device):
        self.dev = device
        self.codes = {k: base64.b64decode(v) for k, v in
                      json.loads(CODES_FILE.read_text(encoding="utf-8")).items()} if CODES_FILE.exists() else {}
        self.lock = threading.Lock()
        self.last = {"what": None, "at": 0.0}
        self.current = None
        self.auto = bool(CFG.get("auto_plan", True))

    def _key(self, key):
        if key not in self.codes:
            raise KeyError(key)
        if self.dev is None:
            self.dev = find_device(keep_trying=False, quit_on_fail=False)
        try:
            self.dev.send_data(self.codes[key])
        except Exception as e:
            if isinstance(self.dev, FakeDevice):
                raise
            print(f"{dt.datetime.now():%H:%M:%S} επανασύνδεση με το BroadLink ({e.__class__.__name__})")
            self.dev = find_device(keep_trying=False, quit_on_fail=False)
            self.dev.send_data(self.codes[key])

    def channel(self, number, source="tap"):
        digits = str(int(number))
        now = time.time()
        with self.lock:
            if source == "tap" and self.last["what"] == digits and now - self.last["at"] < CFG["ignore_repeat_seconds"]:
                return False
            for d in digits:
                self._key(d)
                time.sleep(CFG["digit_pause_seconds"])
            if CFG.get("send_ok_after_digits", True) and "ok" in self.codes:
                self._key("ok")
            self.last = {"what": digits, "at": time.time()}
            self.current = int(digits)
        print(f"{dt.datetime.now():%H:%M:%S} {source}: κανάλι {digits}")
        return True

    def key(self, key):
        with self.lock:
            self._key(key)
        return True


class Board:
    """The GitHub match board, fetched here so that old tablets can read it over plain http."""
    def __init__(self):
        self.html, self.fetched = None, 0.0
        if CACHE_BOARD.exists():
            self.html = CACHE_BOARD.read_bytes()

    def get(self):
        url = CFG["today_url"].rsplit("/", 1)[0] + "/"
        if url.startswith("http") and (self.html is None or time.time() - self.fetched > 600):
            try:
                with urllib.request.urlopen(url, timeout=20) as r:
                    self.html = r.read()
                self.fetched = time.time()
                CACHE_BOARD.write_bytes(self.html)
            except Exception as e:
                print("board:", e.__class__.__name__)
        return self.html


class Today:
    def __init__(self):
        self.data, self.fetched = None, 0.0
        if CACHE_TODAY.exists():
            try:
                self.data = json.loads(CACHE_TODAY.read_text(encoding="utf-8"))
            except ValueError:
                self.data = None

    def get(self):
        if self.data is None or time.time() - self.fetched > 600:
            try:
                url = CFG["today_url"]
                if url.startswith("http"):
                    with urllib.request.urlopen(url, timeout=20) as r:
                        self.data = json.loads(r.read().decode("utf-8"))
                    CACHE_TODAY.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
                else:
                    self.data = json.loads(Path(url).read_text(encoding="utf-8"))
                self.fetched = time.time()
            except Exception as e:
                print("today.json:", e.__class__.__name__)
        return self.data or {"games": [], "plan": [], "date": ""}


def for_today(data):
    key = dt.date.today().isoformat()
    day = (data.get("days") or {}).get(key)
    if day is not None:
        return {"date": key, "games": day.get("games", []), "plan": day.get("plan", [])}
    return data


SECRET_FILE = ROOT.parents[1] / "secret.txt"
OVR_FILE = ROOT / "overrides.json"


def control_topic():
    if CFG.get("control_topic"):
        return CFG["control_topic"]
    return SECRET_FILE.read_text(encoding="utf-8").strip() if SECRET_FILE.exists() else ""


def game_key(g):
    return f'{g["start"]}|{g["match"]}'


def hm(text):
    h, m = map(int, text.split(":"))
    return h * 60 + m


class Control:
    """Per-game ON/OFF choices, sent from Nikos's phone through a private ntfy topic."""

    def __init__(self):
        self.lock = threading.Lock()
        self.topic = control_topic()
        self.base = CFG.get("ntfy", "https://ntfy.sh").rstrip("/")
        self.since = "12h"
        self.ovr = {}
        if OVR_FILE.exists():
            try:
                self.ovr = json.loads(OVR_FILE.read_text(encoding="utf-8"))
            except ValueError:
                self.ovr = {}
        self.published = 0.0
        self.ip = None

    def is_on(self, date, key, default):
        return self.ovr.get(date, {}).get(key, default)

    def _save(self):
        keep = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        self.ovr = {d: v for d, v in self.ovr.items() if d >= keep and v}
        OVR_FILE.write_text(json.dumps(self.ovr, ensure_ascii=False, indent=1), encoding="utf-8")

    def apply(self, cmd):
        date = str(cmd.get("date", ""))
        if not date:
            return False
        if cmd.get("reset"):
            self.ovr.pop(date, None)
        elif "key" in cmd and "on" in cmd:
            self.ovr.setdefault(date, {})[str(cmd["key"])] = bool(cmd["on"])
        else:
            return False
        return True

    def poll(self):
        if not self.topic:
            return
        url = f"{self.base}/{self.topic}/json?poll=1&since={self.since}"
        changed = False
        with urllib.request.urlopen(url, timeout=20) as r:
            for line in r.read().decode("utf-8").splitlines():
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("event") != "message":
                    continue
                self.since = ev.get("id", self.since)
                try:
                    cmd = json.loads(ev.get("message", ""))
                except ValueError:
                    continue
                with self.lock:
                    changed = self.apply(cmd) or changed
        if changed:
            with self.lock:
                self._save()
            print(f"{dt.datetime.now():%H:%M:%S} νέες επιλογές από το κινητό")
        if changed or time.time() - self.published > 6 * 3600 or lan_ip() != self.ip:
            self.publish()

    def publish(self):
        if not self.topic:
            return
        ip = lan_ip()
        body = json.dumps({"u": dt.datetime.now().isoformat(timespec="minutes"), "o": self.ovr,
                           "asus": asus_address(ip)}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(f"{self.base}/{self.topic}-state", data=body, method="POST")
        with urllib.request.urlopen(req, timeout=20):
            pass
        self.published = time.time()
        self.ip = ip


def asus_address(ip):
    if (CFG.get("listen_host") or "0.0.0.0") == "127.0.0.1":
        return f"https://nlavidas.github.io/agones-tablet/asus.html#{control_topic()}"
    return f"http://{ip}:{CFG['port']}/"


def effective_plan(day, control):
    """The day's switches: the default plan, changed by the ON/OFF choices; a switch happens
    at the game's start, or when the previous chosen game ends if that is later."""
    date = day.get("date", "")
    planned = {p["match"] for p in day.get("plan", [])}
    chosen = []
    for g in day.get("games", []):
        nums = [c["number"] for c in g.get("channels", []) if c.get("number")]
        if nums and control.is_on(date, game_key(g), g["match"] in planned):
            chosen.append((hm(g["start"]), g.get("priority", 99), hm(g["end"]), nums[0], g["match"]))
    steps, prev_end = [], None
    for start, _prio, end, number, match in sorted(chosen):
        if end < start:
            end += 1440
        at = start if prev_end is None else max(start, prev_end)
        if at >= end or at >= 1440:
            continue
        steps.append({"at": f"{at // 60:02d}:{at % 60:02d}", "number": number, "match": match})
        prev_end = end
    return steps


def control_loop(control):
    while True:
        try:
            control.poll()
        except Exception as e:
            print("κινητό:", e.__class__.__name__)
        time.sleep(30)


def asus_loop(remote):
    """Τηλεκοντρόλ του Asus μέσω ntfy, για υπολογιστή χωρίς κανόνα στο Τείχος προστασίας:
    το Asus στέλνει στο <topic>-asus και ο υπολογιστής απαντά στο <topic>-asus-ack."""
    topic = control_topic()
    if not topic:
        return
    base = CFG.get("ntfy", "https://ntfy.sh").rstrip("/")
    since = str(int(time.time()))
    names = set(CFG.get("keys_to_learn", []))
    while True:
        try:
            url = f"{base}/{topic}-asus/json?since={since}"
            with urllib.request.urlopen(url, timeout=120) as r:
                for raw in r:
                    try:
                        ev = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        continue
                    if ev.get("event") != "message":
                        continue
                    since = ev.get("id", since)
                    if time.time() - float(ev.get("time", 0)) > 60:
                        continue
                    try:
                        cmd = json.loads(ev.get("message", ""))
                    except ValueError:
                        continue
                    ack = {"id": str(cmd.get("id", "")), "ok": False}
                    try:
                        if str(cmd.get("ch", "")).isdigit():
                            remote.channel(int(cmd["ch"]))
                            ack["ok"] = True
                        elif cmd.get("key") in names:
                            remote.key(cmd["key"])
                            ack["ok"] = True
                    except Exception as e:
                        ack["error"] = e.__class__.__name__
                    req = urllib.request.Request(f"{base}/{topic}-asus-ack",
                                                 data=json.dumps(ack).encode("utf-8"), method="POST")
                    try:
                        with urllib.request.urlopen(req, timeout=20):
                            pass
                    except Exception:
                        pass
        except Exception as e:
            print("Asus:", e.__class__.__name__)
            time.sleep(5)


def auto_loop(remote, today, control):
    done = set()
    while True:
        data = for_today(today.get())
        now = dt.datetime.now()
        if remote.auto and data.get("date") == now.date().isoformat():
            for step in effective_plan(data, control):
                key = (data["date"], step["at"], step["number"])
                hh, mm = map(int, step["at"].split(":"))
                at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if key not in done and at <= now < at + dt.timedelta(minutes=20):
                    done.add(key)
                    try:
                        remote.channel(step["number"], source="αυτόματο")
                    except Exception as e:
                        print("αυτόματο:", e)
                elif at + dt.timedelta(minutes=20) <= now:
                    done.add(key)
        time.sleep(20)


def make_handler(remote, today, board, control):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            raw = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self._send(200, PAGE, "text/html; charset=utf-8")
            if self.path.rstrip("/") == "/agones":
                html = board.get()
                if html:
                    return self._send(200, html, "text/html; charset=utf-8")
                return self._send(503, "Ο πίνακας δεν είναι διαθέσιμος αυτή τη στιγμή.", "text/plain; charset=utf-8")
            if self.path.startswith("/api/state"):
                return self._send(200, json.dumps({
                    "today": dict(for_today(today.get()), plan=effective_plan(for_today(today.get()), control)), "favourites": CFG["favourites"],
                    "auto": remote.auto, "current": remote.current,
                    "keys": sorted(remote.codes)}, ensure_ascii=False))
            self._send(404, "{}")

        def do_POST(self):
            parts = self.path.strip("/").split("/")
            try:
                if parts[:2] == ["api", "ch"] and parts[2].isdigit():
                    ok = remote.channel(int(parts[2]))
                    return self._send(200, json.dumps({"ok": True, "repeat": not ok}))
                if parts[:2] == ["api", "key"]:
                    remote.key(parts[2])
                    return self._send(200, '{"ok": true}')
                if parts[:2] == ["api", "auto"]:
                    remote.auto = parts[2] == "on"
                    return self._send(200, json.dumps({"ok": True, "auto": remote.auto}))
            except KeyError as e:
                return self._send(200, json.dumps({"ok": False, "missing": str(e)}))
            except Exception as e:
                return self._send(200, json.dumps({"ok": False, "error": e.__class__.__name__}))
            self._send(404, "{}")
    return H


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def serve(demo=False):
    remote = Remote(FakeDevice() if demo else None)

    def connect():
        dev = find_device(keep_trying=True)
        with remote.lock:
            if remote.dev is None:
                remote.dev = dev
    if not demo:
        threading.Thread(target=connect, daemon=True).start()
    if demo and not remote.codes:
        remote.codes = {k: k.encode() for k in CFG["keys_to_learn"]}
    today = Today()
    control = Control()
    threading.Thread(target=control_loop, args=(control,), daemon=True).start()
    threading.Thread(target=auto_loop, args=(remote, today, control), daemon=True).start()
    threading.Thread(target=asus_loop, args=(remote,), daemon=True).start()
    srv = ThreadingHTTPServer((CFG.get("listen_host") or "0.0.0.0", CFG["port"]), make_handler(remote, today, Board(), control))
    print(f"\nΣτο tablet άνοιξε:  http://{lan_ip()}:{CFG['port']}/\n")
    srv.serve_forever()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if cmd == "learn":
        learn(relearn=len(sys.argv) > 2 and sys.argv[2] == "all")
    elif cmd == "found":
        try:
            find_device(quit_on_fail=False)
            sys.exit(0)
        except RuntimeError as e:
            print(e)
            sys.exit(1)
    elif cmd == "check":
        left = missing_keys()
        print("ok" if not left else "λείπουν: " + ", ".join(left))
        sys.exit(1 if left else 0)
    elif cmd == "test" and len(sys.argv) > 2:
        Remote(find_device()).channel(int(sys.argv[2]), source="δοκιμή")
    elif cmd == "demo":
        serve(demo=True)
    else:
        serve()
