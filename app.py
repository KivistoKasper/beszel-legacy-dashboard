#!/usr/bin/env python3
"""Small, dependency-free Beszel wallboard API bridge for legacy browsers."""

import json
import os
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

ROOT = os.path.dirname(os.path.abspath(__file__))


def load_env_file(path):
    """Load KEY=VALUE pairs without overriding real process environment."""
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key:
                    os.environ.setdefault(key, value)
    except OSError:
        pass


load_env_file(os.path.join(ROOT, ".env"))

BESZEL_URL = os.environ.get("BESZEL_URL", "http://127.0.0.1:8090").rstrip("/")
BESZEL_EMAIL = os.environ.get("BESZEL_EMAIL", "").strip()
BESZEL_PASSWORD = os.environ.get("BESZEL_PASSWORD", "")
HOST = os.environ.get("WALLBOARD_HOST", "0.0.0.0")
PORT = int(os.environ.get("WALLBOARD_PORT", "8088"))
TIMEOUT = int(os.environ.get("BESZEL_TIMEOUT", "8"))

_token = None
_token_lock = threading.Lock()


def _url(path):
    return BESZEL_URL + path


def _read_json(url, method="GET", body=None, token=None):
    data = None
    headers = {"Accept": "application/json", "User-Agent": "Beszel-Wallboard/1.3"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(url, data=data, headers=headers, method=method)
    with urlopen(request, timeout=TIMEOUT) as response:
        raw = response.read().decode("utf-8", "replace")
    return json.loads(raw) if raw else {}


def _login():
    global _token
    if not BESZEL_EMAIL or not BESZEL_PASSWORD:
        raise RuntimeError("Set BESZEL_EMAIL and BESZEL_PASSWORD in the .env file.")
    result = _read_json(
        _url("/api/collections/users/auth-with-password"),
        method="POST",
        body={"identity": BESZEL_EMAIL, "password": BESZEL_PASSWORD},
    )
    token = result.get("token")
    if not token:
        raise RuntimeError("Beszel login did not return an authentication token.")
    _token = token
    return token


def _get_with_auth(path):
    global _token
    with _token_lock:
        token = _token or _login()
    try:
        return _read_json(_url(path), token=token)
    except HTTPError as exc:
        if exc.code != 401:
            raise
        with _token_lock:
            token = _login()
        return _read_json(_url(path), token=token)


def _number(value):
    try:
        if value is None or value == "":
            return None
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return number
    except (TypeError, ValueError):
        return None


def _as_dict(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _normalise_status(value):
    value = str(value or "unknown").lower()
    if value in ("up", "online"):
        return "online"
    if value in ("down", "offline"):
        return "offline"
    if value in ("paused", "pending"):
        return value
    return value


def _latest_stats(system_id):
    """Return the newest time-series payload for a system, when permitted."""
    # PocketBase IDs are generated alphanumeric IDs. Validate before building a
    # filter expression so an unexpected value cannot alter the query.
    if not isinstance(system_id, str) or not re.match(r"^[A-Za-z0-9_-]+$", system_id):
        return {}
    query = urlencode({
        "page": 1,
        "perPage": 1,
        "sort": "-created",
        "fields": "stats,created,type",
        "filter": "system = '%s'" % system_id,
    })
    try:
        payload = _get_with_auth("/api/collections/system_stats/records?" + query)
    except HTTPError as exc:
        # Older Beszel releases or restricted accounts may not expose this
        # collection. Basic system data should still render in that case.
        if exc.code in (400, 403, 404):
            return {}
        raise
    items = payload.get("items", []) if isinstance(payload, dict) else []
    if not items or not isinstance(items[0], dict):
        return {}
    return _as_dict(items[0].get("stats"))


def _normalise_network(info, stats):
    """Return TX/RX byte-per-second values from latest Beszel statistics."""
    bandwidth = stats.get("b")
    if isinstance(bandwidth, (list, tuple)) and len(bandwidth) >= 2:
        sent = _number(bandwidth[0])
        received = _number(bandwidth[1])
        return sent, received, None

    # Compatibility fallback for older payloads that expose named counters.
    sent = _number(stats.get("ns"))
    received = _number(stats.get("nr"))
    if sent is not None or received is not None:
        return sent, received, None

    # Info.BandwidthBytes is the combined TX+RX rate, not directional.
    # Return it separately so the frontend can label it as TOTAL.
    total = _number(info.get("bb"))
    if total is None:
        total = _number(info.get("b"))
    return None, None, total



def _container_health(value):
    """Convert Beszel's numeric Docker health enum to a readable label."""
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("none", "starting", "healthy", "unhealthy"):
            return text
    number = _number(value)
    if number is None:
        return "none"
    return {0: "none", 1: "starting", 2: "healthy", 3: "unhealthy"}.get(int(number), "none")


def _normalise_container(record):
    """Return a small, stable representation of a current Beszel container row."""
    status = str(record.get("status") or "").strip()
    status_lower = status.lower()
    if status_lower.startswith("up") or "running" in status_lower:
        state = "running"
    elif any(word in status_lower for word in ("exited", "stopped", "dead", "created", "removing")):
        state = "stopped"
    elif "restarting" in status_lower:
        state = "restarting"
    else:
        state = "unknown"

    health = _container_health(record.get("health"))
    if health == "unhealthy":
        state = "unhealthy"
    elif health == "starting" and state == "running":
        state = "starting"

    return {
        "id": record.get("id", ""),
        "name": record.get("name") or record.get("id") or "Unnamed container",
        "image": record.get("image") or "",
        "cpu": _number(record.get("cpu")),
        "memory_bytes": _number(record.get("memory")),
        "net_bytes": _number(record.get("net")),
        "health": health,
        "status": status,
        "state": state,
        "updated": record.get("updated", ""),
    }


def _container_updated_key(value):
    """Convert a PocketBase updated timestamp to a sortable UTC epoch."""
    if isinstance(value, (int, float)):
        number = float(value)
        # PocketBase timestamps are normally ISO strings; tolerate Unix ms too.
        return number / 1000.0 if number > 100000000000 else number
    if not value:
        return 0.0
    try:
        text = str(value).strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _deduplicate_containers(rows):
    """Keep the newest Beszel record for each container name.

    Beszel identifies container records by container ID. When Compose recreates
    a service, old-ID records can coexist briefly with the new ID. The Hub
    prunes records that have not been updated for 10 minutes; meanwhile, this
    wallboard shows just the most recently updated record per display name.
    """
    state_priority = {
        "running": 5,
        "starting": 4,
        "restarting": 3,
        "unhealthy": 2,
        "stopped": 1,
        "unknown": 0,
    }
    newest_by_name = {}
    for row in rows:
        # Docker names are unique on a host. Strip a leading slash just in case
        # a source/API version returns Docker's raw /name representation.
        name_key = str(row.get("name") or "").strip().lstrip("/").casefold()
        if not name_key:
            name_key = str(row.get("id") or "unknown").casefold()
        current = newest_by_name.get(name_key)
        candidate_key = (
            _container_updated_key(row.get("updated")),
            state_priority.get(row.get("state"), 0),
        )
        current_key = (
            _container_updated_key(current.get("updated")),
            state_priority.get(current.get("state"), 0),
        ) if current else None
        if current is None or candidate_key > current_key:
            newest_by_name[name_key] = row
    return list(newest_by_name.values())


def _get_containers(system_id):
    """Fetch current container rows for one system. Returns (rows, available)."""
    if not isinstance(system_id, str) or not re.match(r"^[A-Za-z0-9_-]+$", system_id):
        return [], False
    query = urlencode({
        "page": 1,
        "perPage": 100,
        "sort": "name",
        "fields": "id,name,image,cpu,memory,net,health,status,updated,system",
        "filter": "system = '%s'" % system_id,
    })
    try:
        payload = _get_with_auth("/api/collections/containers/records?" + query)
    except HTTPError as exc:
        # A Hub version without this collection or a restricted legacy role
        # should not prevent host metrics from being shown.
        if exc.code in (400, 403, 404):
            return [], False
        raise
    items = payload.get("items", []) if isinstance(payload, dict) else []
    rows = [_normalise_container(item) for item in items if isinstance(item, dict)]
    rows = _deduplicate_containers(rows)
    rows.sort(key=lambda item: (item["state"] not in ("unhealthy", "stopped"), item["name"].lower()))
    return rows, True

def get_systems():
    query = urlencode({
        "page": 1,
        "perPage": 200,
        "sort": "name",
        "fields": "id,name,host,port,info,status,updated",
    })
    payload = _get_with_auth("/api/collections/systems/records?" + query)
    items = payload.get("items", []) if isinstance(payload, dict) else []
    systems = []

    for record in items:
        if not isinstance(record, dict):
            continue
        info = _as_dict(record.get("info"))
        stats = _latest_stats(record.get("id", ""))

        load = info.get("la")
        if not isinstance(load, (list, tuple)) or not load:
            load = info.get("loadAvg")
        if not isinstance(load, (list, tuple)) or not load:
            load = stats.get("la")
        if not isinstance(load, (list, tuple)):
            load = []

        # The dashboard summary has a preferred temperature (dt). If that is
        # absent/zero, fall back to the hottest available individual sensor.
        temperature = _number(info.get("dt"))
        if temperature is None or temperature <= 0:
            sensor_map = stats.get("t")
            if not isinstance(sensor_map, dict) or not sensor_map:
                sensor_map = info.get("t") if isinstance(info.get("t"), dict) else {}
            sensor_values = [_number(v) for v in sensor_map.values()]
            sensor_values = [v for v in sensor_values if v is not None and v > 0]
            temperature = max(sensor_values) if sensor_values else None

        host = record.get("host") or ""
        port = record.get("port")
        host_label = str(host)
        if port:
            host_label += ":" + str(port)

        services = info.get("sv")
        failed_services = None
        if isinstance(services, (list, tuple)) and len(services) > 1:
            failed_services = _number(services[1])

        net_sent, net_received, net_total = _normalise_network(info, stats)
        containers, containers_available = _get_containers(record.get("id", ""))

        systems.append({
            "id": record.get("id", ""),
            "name": record.get("name") or host_label or "Unnamed server",
            "host": host_label,
            "status": _normalise_status(record.get("status")),
            "cpu": _number(info.get("cpu")),
            "memory": _number(info.get("mp")),
            "disk": _number(info.get("dp")),
            "uptime": _number(info.get("u")),
            "load1": _number(load[0]) if len(load) > 0 else None,
            "load5": _number(load[1]) if len(load) > 1 else None,
            "load15": _number(load[2]) if len(load) > 2 else None,
            "temperature": temperature,
            "net_sent": net_sent,
            "net_received": net_received,
            "net_total": net_total,
            "failed_services": failed_services,
            "containers": containers,
            "containers_available": containers_available,
            "updated": record.get("updated", ""),
        })

    systems.sort(key=lambda item: item["name"].lower())
    return {
        "systems": systems,
        "count": len(systems),
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "BeszelWallboard/1.3"

    def _send(self, status, content_type, body):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/systems":
            try:
                result = get_systems()
                self._send(200, "application/json; charset=utf-8", json.dumps(result))
            except HTTPError as exc:
                if exc.code in (400, 401, 403):
                    message = "Beszel rejected the account. Check the email/password and make sure this user can view the systems."
                    code = 502
                else:
                    message = "Beszel API returned HTTP %s." % exc.code
                    code = 502
                self._send(code, "application/json; charset=utf-8", json.dumps({"error": message}))
            except (URLError, TimeoutError, OSError) as exc:
                self._send(502, "application/json; charset=utf-8", json.dumps({"error": "Cannot reach Beszel at %s (%s)." % (BESZEL_URL, str(exc))}))
            except Exception as exc:
                self._send(500, "application/json; charset=utf-8", json.dumps({"error": str(exc)}))
            return

        if path == "/api/health":
            configured = bool(BESZEL_EMAIL and BESZEL_PASSWORD)
            self._send(200, "application/json; charset=utf-8", json.dumps({"ok": True, "configured": configured}))
            return

        if path in ("/", "/index.html"):
            try:
                with open(os.path.join(ROOT, "static", "index.html"), "rb") as handle:
                    body = handle.read()
                self._send(200, "text/html; charset=utf-8", body)
            except OSError:
                self._send(500, "text/plain; charset=utf-8", "Dashboard file is missing.")
            return

        self._send(404, "text/plain; charset=utf-8", "Not found")

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print("Beszel Wallboard listening on http://%s:%s" % (HOST, PORT))
    print("Beszel Hub: %s" % BESZEL_URL)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
