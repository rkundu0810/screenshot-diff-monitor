#!/usr/bin/env python3
import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from urllib.parse import urlparse

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(ROOT_DIR, "data", "monitors.json")

FREQUENCY_MS = {
    "15m": 15 * 60 * 1000,
    "hourly": 60 * 60 * 1000,
    "daily": 24 * 60 * 60 * 1000,
}

STATE_LOCK = threading.Lock()
STATE = {"monitors": []}


def load_state():
    if not os.path.exists(DATA_PATH):
        return {"monitors": []}
    try:
        with open(DATA_PATH, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (json.JSONDecodeError, OSError):
        return {"monitors": []}


def save_state():
    tmp_path = DATA_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(STATE, handle, indent=2)
    os.replace(tmp_path, DATA_PATH)


def now_ms():
    return int(time.time() * 1000)


def sanitize_html(html, ignore):
    sanitized = re.sub(r"\s+", " ", html)
    if not ignore:
        return sanitized
    ignore = ignore.strip()
    if not ignore:
        return sanitized
    if ignore.startswith("/") and ignore.endswith("/") and len(ignore) > 2:
        try:
            pattern = re.compile(ignore[1:-1], re.IGNORECASE)
            return pattern.sub("", sanitized)
        except re.error:
            return sanitized
    return sanitized.replace(ignore, "")


def hash_html(html):
    return hashlib.sha256(html.encode("utf-8", "ignore")).hexdigest()


def build_price_regex(selector):
    if selector:
        selector = selector.strip()
        if selector.startswith("/") and selector.endswith("/") and len(selector) > 2:
            try:
                return re.compile(selector[1:-1], re.IGNORECASE)
            except re.error:
                return None
        if re.search(r"\\d|\(|\)|\[|\]|\||\+|\*|\?", selector):
            try:
                return re.compile(selector, re.IGNORECASE)
            except re.error:
                return None
    return re.compile(r"[$€£]\s?\d[\d,]*(?:\.\d{2})?")


def extract_price(html, selector):
    regex = build_price_regex(selector)
    if not regex:
        return None
    match = regex.search(html)
    return match.group(0) if match else None


def fetch_html(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ScreenshotDiffMonitor/1.0"},
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.read().decode("utf-8", errors="ignore")


def ensure_defaults(monitor):
    monitor.setdefault("status", "ok")
    monitor.setdefault("lastChecked", None)
    monitor.setdefault("lastChange", None)
    monitor.setdefault("changeType", "None")
    monitor.setdefault("confidence", 0)
    monitor.setdefault("baselineHash", None)
    monitor.setdefault("priceValue", None)
    monitor.setdefault("nextRun", None)
    monitor.setdefault("lastError", "")
    return monitor


def run_check(monitor, reason="manual"):
    if monitor.get("status") == "paused":
        return monitor

    now = now_ms()
    monitor["lastChecked"] = now
    monitor["lastError"] = ""

    try:
        html = fetch_html(monitor["url"])
        sanitized = sanitize_html(html, monitor.get("ignore"))
        current_hash = hash_html(sanitized)
        baseline_hash = monitor.get("baselineHash")

        price_value = extract_price(sanitized, monitor.get("selector"))
        change_detected = False
        change_type = "None"
        confidence = 0

        if price_value and monitor.get("priceValue") and price_value != monitor.get("priceValue"):
            change_detected = True
            change_type = "Price change"
            confidence = min(95, 70 + monitor.get("sensitivity", 5) * 3)
        elif baseline_hash and current_hash != baseline_hash:
            change_detected = True
            change_type = "Layout/content change"
            confidence = min(90, 55 + monitor.get("sensitivity", 5) * 3)

        if not baseline_hash:
            monitor["baselineHash"] = current_hash
        if price_value:
            monitor["priceValue"] = price_value

        if change_detected:
            monitor["status"] = "alert"
            monitor["changeType"] = change_type
            monitor["confidence"] = confidence
            monitor["lastChange"] = now
        else:
            monitor["status"] = "ok"
            monitor["changeType"] = "None detected"
            monitor["confidence"] = 0

    except Exception as exc:  # noqa: BLE001
        monitor["status"] = "error"
        monitor["changeType"] = "Fetch failed"
        monitor["confidence"] = 0
        monitor["lastError"] = str(exc)

    monitor["nextRun"] = now + FREQUENCY_MS.get(monitor.get("frequency"), FREQUENCY_MS["hourly"])
    return monitor


def schedule_loop():
    while True:
        time.sleep(30)
        now = now_ms()
        with STATE_LOCK:
            updated = False
            for monitor in STATE["monitors"]:
                ensure_defaults(monitor)
                if monitor.get("status") == "paused":
                    continue
                next_run = monitor.get("nextRun") or 0
                if next_run <= now:
                    run_check(monitor, reason="scheduled")
                    updated = True
            if updated:
                save_state()


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self.send_json({"ok": True})

        if parsed.path == "/api/monitors":
            with STATE_LOCK:
                return self.send_json(STATE["monitors"])

        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b""
        payload = {}
        if raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                payload = {}

        if parsed.path == "/api/monitors":
            return self.handle_create_monitor(payload)

        if parsed.path == "/api/demo":
            return self.handle_demo()

        match = re.match(r"^/api/monitors/([a-f0-9\-]+)/check$", parsed.path)
        if match:
            return self.handle_run_check(match.group(1))

        match = re.match(r"^/api/monitors/([a-f0-9\-]+)/toggle$", parsed.path)
        if match:
            return self.handle_toggle(match.group(1))

        self.send_response(404)
        self.end_headers()

    def handle_create_monitor(self, payload):
        required = payload.get("url")
        if not required:
            return self.send_json({"error": "url is required"}, status=400)

        monitor = {
            "id": hashlib.md5(f"{payload.get('url')}-{now_ms()}".encode("utf-8")).hexdigest(),
            "url": payload.get("url"),
            "frequency": payload.get("frequency", "hourly"),
            "viewport": payload.get("viewport", "desktop"),
            "selector": payload.get("selector", ""),
            "ignore": payload.get("ignore", ""),
            "sensitivity": int(payload.get("sensitivity", 6)),
            "status": "ok",
            "lastChecked": None,
            "lastChange": None,
            "changeType": "None detected",
            "confidence": 0,
            "baselineHash": None,
            "priceValue": None,
            "nextRun": now_ms() + FREQUENCY_MS.get(payload.get("frequency"), FREQUENCY_MS["hourly"]),
            "lastError": "",
        }

        with STATE_LOCK:
            STATE["monitors"].insert(0, monitor)
            save_state()

        return self.send_json(monitor, status=201)

    def handle_run_check(self, monitor_id):
        with STATE_LOCK:
            monitor = next((m for m in STATE["monitors"] if m.get("id") == monitor_id), None)
            if not monitor:
                return self.send_json({"error": "not found"}, status=404)
            ensure_defaults(monitor)
            run_check(monitor, reason="manual")
            save_state()
            return self.send_json(monitor)

    def handle_toggle(self, monitor_id):
        with STATE_LOCK:
            monitor = next((m for m in STATE["monitors"] if m.get("id") == monitor_id), None)
            if not monitor:
                return self.send_json({"error": "not found"}, status=404)
            ensure_defaults(monitor)
            if monitor.get("status") == "paused":
                monitor["status"] = "ok"
            else:
                monitor["status"] = "paused"
            save_state()
            return self.send_json(monitor)

    def handle_demo(self):
        demo = [
            {
                "id": hashlib.md5(b"demo-1").hexdigest(),
                "url": "https://acme.com/pricing",
                "frequency": "hourly",
                "viewport": "desktop",
                "selector": "\\$\\d+",
                "ignore": "Header",
                "sensitivity": 6,
                "status": "alert",
                "lastChecked": now_ms() - 1000 * 60 * 9,
                "lastChange": now_ms() - 1000 * 60 * 9,
                "changeType": "Price change",
                "confidence": 82,
                "baselineHash": None,
                "priceValue": "$149",
                "nextRun": now_ms() + FREQUENCY_MS["hourly"],
                "lastError": "",
            },
            {
                "id": hashlib.md5(b"demo-2").hexdigest(),
                "url": "https://launchkit.io",
                "frequency": "15m",
                "viewport": "mobile",
                "selector": "",
                "ignore": "Cookie",
                "sensitivity": 7,
                "status": "ok",
                "lastChecked": now_ms() - 1000 * 60 * 32,
                "lastChange": now_ms() - 1000 * 60 * 180,
                "changeType": "Layout drift",
                "confidence": 0,
                "baselineHash": None,
                "priceValue": None,
                "nextRun": now_ms() + FREQUENCY_MS["15m"],
                "lastError": "",
            },
        ]

        with STATE_LOCK:
            STATE["monitors"] = demo
            save_state()

        return self.send_json(STATE["monitors"])

    def send_json(self, payload, status=200):
        encoded = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


if __name__ == "__main__":
    with STATE_LOCK:
        STATE.update(load_state())
        for monitor in STATE["monitors"]:
            ensure_defaults(monitor)

    scheduler = threading.Thread(target=schedule_loop, daemon=True)
    scheduler.start()

    os.chdir(ROOT_DIR)
    server = ThreadingHTTPServer(("127.0.0.1", 5173), Handler)
    print("Serving on http://localhost:5173")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
