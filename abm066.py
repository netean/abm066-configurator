#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""CIDOO ABM066 configurator: web UI and CLI. Linux only, standard library only.

  abm066.py [serve] [--port 8066] [--no-browser]
  abm066.py dump [FILE]        save the whole keymap as JSON
  abm066.py restore FILE       write a saved keymap back
  abm066.py clock              show the time record stored by the last sync
  abm066.py set-clock          set the display clock to this computer's time
"""
import argparse
import datetime as dt
import glob
import json
import os
import select
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
BACKUPS = os.path.join(HERE, "backups")
VID = 0x320F
PIDS = {0x5055: "USB cable", 0x5088: "2.4G dongle"}
ROWS, COLS = 8, 16
VIA_DESC = bytes.fromhex("0660ff0961")    # usage page FF60, usage 61
SCREEN_DESC = bytes.fromhex("061cff0992")  # usage page FF1C, usage 92
LOCK = threading.RLock()


class KeyboardError(Exception):
    pass


def find(desc_prefix):
    """Return (device node, pid) of the matching HID interface."""
    for path in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        try:
            with open(path + "/device/uevent") as f:
                hid_id = next(l for l in f if l.startswith("HID_ID="))
            _, vid, pid = hid_id.strip().split("=")[1].split(":")
            with open(path + "/device/report_descriptor", "rb") as f:
                desc = f.read()
        except (OSError, StopIteration, ValueError):
            continue
        if int(vid, 16) == VID and int(pid, 16) in PIDS and desc.startswith(desc_prefix):
            return "/dev/" + os.path.basename(path), int(pid, 16)
    raise KeyboardError("Keyboard not found. Set its switch to the middle (wired) "
                        "position and plug in the USB cable.")


class Hid:
    def __init__(self, desc_prefix):
        node, self.pid = find(desc_prefix)
        try:
            self.fd = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError:
            raise KeyboardError(f"No permission to open {node}. Install "
                                "70-abm066.rules (see README) and replug.") from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    def exchange(self, packet, matches, timeout=1.0):
        """Send a packet and return the first reply that satisfies matches()."""
        try:
            while select.select([self.fd], [], [], 0)[0]:
                os.read(self.fd, 64)
            os.write(self.fd, packet)
            end = time.monotonic() + timeout
            while (left := end - time.monotonic()) > 0:
                if select.select([self.fd], [], [], left)[0]:
                    reply = os.read(self.fd, 64)
                    if matches(reply):
                        return reply
        except OSError as e:
            raise KeyboardError(f"Lost connection to the keyboard: {e}") from e
        raise KeyboardError("The keyboard did not reply.")


# --- Keymap: VIA protocol v9 -------------------------------------------------

def via(hid, *data, echo=1):
    msg = bytes(data)
    # Leading 0 = "no report id"; replies echo the start of the request.
    return hid.exchange(b"\0" + msg.ljust(32, b"\0"), lambda r: r[:echo] == msg[:echo])


def read_bytes(hid, offset, size):
    out = b""
    while len(out) < size:
        at, n = offset + len(out), min(28, size - len(out))
        out += via(hid, 0x12, at >> 8, at & 255, n, echo=4)[4:4 + n]
    return out


def open_via():
    hid = Hid(VIA_DESC)
    try:
        version = int.from_bytes(via(hid, 0x01)[1:3], "big")
        if version != 9:
            raise KeyboardError(f"Unexpected VIA protocol version {version}; this tool "
                                "only knows version 9, so it will not touch the keymap.")
    except BaseException:
        os.close(hid.fd)
        raise
    return hid


def read_keymap():
    with LOCK, open_via() as hid:
        layers = via(hid, 0x11)[1]
        raw = read_bytes(hid, 0, layers * ROWS * COLS * 2)
        codes = [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)]
        it = iter(codes)
        return {"connection": PIDS[hid.pid], "protocol": 9,
                "layers": [[[next(it) for _ in range(COLS)] for _ in range(ROWS)]
                           for _ in range(layers)]}


def check_changes(changes, layers):
    if not isinstance(changes, list):
        raise KeyboardError("Expected a list of key changes.")
    for c in changes:
        for field, limit in (("layer", layers), ("row", ROWS), ("col", COLS), ("code", 65536)):
            v = c.get(field) if isinstance(c, dict) else None
            if type(v) is not int or not 0 <= v < limit:
                raise KeyboardError(f"Invalid {field} in key change: {v!r}")


def write_keys(changes):
    """Write keys to the keyboard's own memory, verifying each by reading it back."""
    with LOCK:
        before = read_keymap()
        check_changes(changes, len(before["layers"]))
        changes = [c for c in changes
                   if before["layers"][c["layer"]][c["row"]][c["col"]] != c["code"]]
        if not changes:
            return {"written": 0, "backup": None}
        backup = save_backup("keymap", before)
        with open_via() as hid:
            for c in changes:
                code = c["code"].to_bytes(2, "big")
                where = 2 * ((c["layer"] * ROWS + c["row"]) * COLS + c["col"])
                via(hid, 0x05, c["layer"], c["row"], c["col"], *code)
                if read_bytes(hid, where, 2) != code:
                    raise KeyboardError(
                        f"Key {c['row']},{c['col']} on layer {c['layer']} did not verify. "
                        f"The previous keymap is saved in {backup}")
        return {"written": len(changes), "backup": backup}


def keymap_to_changes(data):
    try:
        layers = data["layers"]
        if any(len(l) != ROWS or any(len(r) != COLS for r in l) for l in layers):
            raise ValueError
        return [{"layer": l, "row": r, "col": c, "code": layers[l][r][c]}
                for l in range(len(layers)) for r in range(ROWS) for c in range(COLS)]
    except (KeyError, TypeError, ValueError):
        raise KeyboardError("Not an ABM066 keymap file saved by this tool.") from None


def save_backup(kind, data):
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = os.path.join(BACKUPS, f"{kind}-{stamp}.json")
    with open(path, "w") as f:
        json.dump(data, f)
    return path


# --- Display clock -----------------------------------------------------------
# Protocol documented by https://github.com/ricardobeat/cidoo-abm066-tool.
# The clock is 7 BCD bytes inside a 48-byte settings record that also holds
# lighting and image settings, so everything else is preserved exactly.

RECORD, T0, T1 = 48, 35, 42


def screen_cmd(hid, cmd, length=0, offset=0, payload=b""):
    p = bytearray(64)
    p[0], p[3], p[4], p[5], p[6] = 4, cmd, length, offset & 255, offset >> 8
    p[8:8 + len(payload)] = payload
    p[1:3] = (sum(p[3:]) & 0xFFFF).to_bytes(2, "little")
    reply = hid.exchange(bytes(p), lambda r: len(r) >= 8 and r[0] == 4 and r[3] == cmd)
    if cmd != 0x05 and reply[7] in (0xFE, 0xFF):  # for reads, byte 7 is data
        raise KeyboardError(f"The display rejected command {cmd:#04x}.")
    return reply


def read_record(hid):
    return b"".join(screen_cmd(hid, 0x05, 4, o)[4:8] for o in range(0, RECORD, 4))


def bcd(n):
    return n // 10 << 4 | n % 10


def clock_bytes(t):
    return bytes([bcd(t.second), bcd(t.minute), bcd(t.hour), t.isoweekday() % 7,
                  bcd(t.day), bcd(t.month), bcd(t.year % 100)])


def record_time(rec):
    s, m, h, _, d, mo, y = rec[T0:T1]
    return f"20{y:02x}-{mo:02x}-{d:02x} {h:02x}:{m:02x}:{s:02x}"


def get_clock():
    with LOCK, Hid(SCREEN_DESC) as hid:
        return {"last_set": record_time(read_record(hid))}


def set_clock():
    with LOCK, Hid(SCREEN_DESC) as hid:
        old = read_record(hid)
        # Refuse to write on top of something that isn't the expected record.
        s, m, h, wd, d, mo, _ = old[T0:T1]
        if old != read_record(hid) or old[0] != 0 or not any(old[1:T0]) or not (
                s <= 0x59 and m <= 0x59 and h <= 0x23 and wd <= 7 and d <= 0x31 and mo <= 0x12):
            raise KeyboardError("The display settings record looks unfamiliar; not writing.")
        backup = save_backup("display", {"record": old.hex()})
        new = old[:T0] + clock_bytes(dt.datetime.now()) + old[T1:]
        screen_cmd(hid, 0x01)
        screen_cmd(hid, 0x06, RECORD, 0, new)
        time.sleep(0.01)
        screen_cmd(hid, 0x02)
        check = read_record(hid)
        if check != new:
            raise KeyboardError("The display settings did not verify after writing. "
                                f"Previous record: {backup}")
        return {"last_set": record_time(check)}


# --- Web server --------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, ctype="application/json"):
        if ctype == "application/json":
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        """Keep other websites from reaching the keyboard through this server."""
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin in {"http://" + h for h in hosts})

    def run(self, action):
        try:
            self.send(200, action())
        except KeyboardError as e:
            self.send(503, {"error": str(e)})

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {"error": "Forbidden"})
        if self.path == "/":
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        action = {"/api/keymap": read_keymap, "/api/clock": get_clock}.get(self.path)
        self.run(action) if action else self.send(404, {"error": "Not found"})

    def do_POST(self):
        if not self.allowed() or self.headers.get("Content-Type") != "application/json":
            return self.send(403, {"error": "Forbidden"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 1_000_000:
                raise ValueError
            body = json.loads(self.rfile.read(size))
        except ValueError:
            return self.send(400, {"error": "Bad request"})
        action = {"/api/keymap": lambda: write_keys(body),
                  "/api/clock": set_clock}.get(self.path)
        self.run(action) if action else self.send(404, {"error": "Not found"})

    def log_message(self, *_):
        pass


def serve(port, browser):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{port}"
    print(f"ABM066 configurator: {url}  (Ctrl+C to stop)", flush=True)
    if browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="serve",
                    choices=["serve", "dump", "restore", "clock", "set-clock"])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--port", type=int, default=8066)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    try:
        if a.command == "serve":
            serve(a.port, not a.no_browser)
        elif a.command == "dump":
            text = json.dumps(read_keymap())
            if a.file:
                with open(a.file, "w") as f:
                    f.write(text)
            else:
                print(text)
        elif a.command == "restore":
            if not a.file:
                ap.error("restore needs a FILE")
            with open(a.file) as f:
                result = write_keys(keymap_to_changes(json.load(f)))
            print(f"{result['written']} keys written and verified.")
        elif a.command == "clock":
            print("Last set to:", get_clock()["last_set"])
        else:
            print("Display clock set to", set_clock()["last_set"])
    except (KeyboardError, OSError, json.JSONDecodeError) as e:
        sys.exit(f"Error: {e}")


if __name__ == "__main__":
    main()
