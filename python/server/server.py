#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import json
import shutil
import threading
import datetime
import urllib.parse
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import cgi
import ssl

from xiaomi_home import SmartHomeManager

os.chdir(os.path.dirname(os.path.abspath(__file__)))
APP_ROOT = Path(__file__).resolve().parent.parent.parent
SMART_HOME = SmartHomeManager(app_root=APP_ROOT)
SCREEN_SETTINGS_PATH = Path(
    os.environ.get("APP_SCREEN_SETTINGS_FILE", str(APP_ROOT / "cache" / "screen_settings.json"))
)
_LUMA_LOCK = threading.Lock()
_SCREEN_LOCK = threading.Lock()


def _clamp_pct(val: object, default: int) -> int:
    try:
        return max(10, min(100, int(val)))  # type: ignore[arg-type]
    except Exception:
        return default


def _normalize_hhmm(val: object, default: str) -> str:
    try:
        parts = str(val).strip().split(":")
        if len(parts) == 2:
            h, m = int(parts[0]), int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                return f"{h:02d}:{m:02d}"
    except Exception:
        pass
    return default


def _hhmm_to_min(s: str, default_min: float) -> float:
    try:
        h, m = s.split(":")
        return float(int(h) * 60 + int(m))
    except Exception:
        return default_min


def _read_screen_settings() -> dict:
    defaults = {
        "mode": "auto",
        "brightness_pct": 100,
        "evening_brightness_pct": 70,
        "night_brightness_pct": 35,
        "adaptive_luma": True,
        "day_start": "09:00",
        "night_start": "21:00",
        "morning_ramp_min": 30,
    }
    try:
        if SCREEN_SETTINGS_PATH.is_file():
            data = json.loads(SCREEN_SETTINGS_PATH.read_text(encoding="utf-8"))
            mode = data.get("mode", "auto")
            if mode not in ("auto", "manual"):
                mode = "auto"
            try:
                ramp_min = max(0, min(120, int(data.get("morning_ramp_min", 30))))
            except Exception:
                ramp_min = 30
            return {
                "mode": mode,
                "brightness_pct": _clamp_pct(data.get("brightness_pct", 100), 100),
                "evening_brightness_pct": _clamp_pct(data.get("evening_brightness_pct", 70), 70),
                "night_brightness_pct": _clamp_pct(data.get("night_brightness_pct", 35), 35),
                "adaptive_luma": bool(data.get("adaptive_luma", True)),
                "day_start": _normalize_hhmm(data.get("day_start", "09:00"), "09:00"),
                "night_start": _normalize_hhmm(data.get("night_start", "21:00"), "21:00"),
                "morning_ramp_min": ramp_min,
            }
    except Exception:
        pass
    return defaults


def _write_screen_settings(patch: dict) -> dict:
    with _SCREEN_LOCK:
        cur = _read_screen_settings()
        if "mode" in patch and patch["mode"] in ("auto", "manual"):
            cur["mode"] = patch["mode"]
        if "brightness_pct" in patch:
            cur["brightness_pct"] = _clamp_pct(patch["brightness_pct"], cur["brightness_pct"])
        if "evening_brightness_pct" in patch:
            cur["evening_brightness_pct"] = _clamp_pct(
                patch["evening_brightness_pct"], cur["evening_brightness_pct"]
            )
        if "night_brightness_pct" in patch:
            cur["night_brightness_pct"] = _clamp_pct(
                patch["night_brightness_pct"], cur["night_brightness_pct"]
            )
        if "adaptive_luma" in patch:
            cur["adaptive_luma"] = bool(patch["adaptive_luma"])
        if "day_start" in patch:
            cur["day_start"] = _normalize_hhmm(patch["day_start"], cur["day_start"])
        if "night_start" in patch:
            cur["night_start"] = _normalize_hhmm(patch["night_start"], cur["night_start"])
        if "morning_ramp_min" in patch:
            try:
                cur["morning_ramp_min"] = max(0, min(120, int(patch["morning_ramp_min"])))
            except Exception:
                pass
        SCREEN_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = SCREEN_SETTINGS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o644)
        tmp.replace(SCREEN_SETTINGS_PATH)
        return cur


def _compute_screen_status(cfg: dict) -> dict:
    snap = SMART_HOME.get_snapshot()
    any_light_on = snap.get("summary", {}).get("any_light_on")
    if cfg["mode"] == "manual":
        return {
            **cfg,
            "any_light_on": any_light_on,
            "effective_phase": "manual",
            "effective_brightness_pct": cfg["brightness_pct"],
        }

    now = datetime.datetime.now()
    mins = now.hour * 60 + now.minute + now.second / 60.0
    dark_target = cfg["evening_brightness_pct"] if any_light_on else cfg["night_brightness_pct"]

    day_start = _hhmm_to_min(cfg["day_start"], 540.0)
    night_start = _hhmm_to_min(cfg["night_start"], 1260.0)
    ramp_min = float(max(0, min(120, int(cfg.get("morning_ramp_min", 30)))))
    ramp_start = (day_start - ramp_min / 2.0) % 1440.0
    ramp_end = (day_start + ramp_min / 2.0) % 1440.0

    since_ramp_start = (mins - ramp_start) % 1440.0
    day_len = (night_start - ramp_end) % 1440.0
    since_ramp_end = (mins - ramp_end) % 1440.0

    if ramp_min > 0.0 and since_ramp_start < ramp_min:
        t = since_ramp_start / ramp_min
        eff = round(dark_target + (100.0 - dark_target) * t)
        phase = "morning_ramp"
    elif since_ramp_end < day_len:
        eff = 100
        phase = "day"
    else:
        eff = dark_target
        phase = "evening" if any_light_on else "night"

    return {
        **cfg,
        "any_light_on": any_light_on,
        "effective_phase": phase,
        "effective_brightness_pct": int(eff),
    }


def _luma_map_path() -> Path:
    return Path(UPLOAD_DIR) / ".photo_luma.json"


def _update_photo_luma(filename: str, luma_val: float) -> None:
    luma = round(max(0.0, min(1.0, float(luma_val))), 4)
    p = _luma_map_path()
    with _LUMA_LOCK:
        data: dict = {}
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = {}
        data[filename] = luma
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.chmod(tmp, 0o644)
        tmp.replace(p)


def _remove_photo_luma(filenames: list[str]) -> None:
    if not filenames:
        return
    p = _luma_map_path()
    with _LUMA_LOCK:
        if not p.is_file():
            return
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            changed = False
            for fn in filenames:
                if fn in data:
                    del data[fn]
                    changed = True
            if changed:
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
                os.chmod(tmp, 0o644)
                tmp.replace(p)
        except Exception:
            pass

# Get config from env
HOST = os.environ.get("APP_HOST", "0.0.0.0")
PORT = int(os.environ.get("APP_PORT", 443))

# Пути к сертификатам
CERT_DIR = os.environ.get("APP_SSL_CERT_DIR", "your-domain-certificates-folder")
CERT_FILE_NAME = os.environ.get("APP_SSL_CERT_FILE", "fullchain.pem")
KEY_FILE_NAME = os.environ.get("APP_SSL_KEY_FILE", "privkey.pem")

CERT_FILE = os.path.join(CERT_DIR, CERT_FILE_NAME)
KEY_FILE = os.path.join(CERT_DIR, KEY_FILE_NAME)


UPLOAD_DIR = os.environ.get("APP_UPLOADS_DIR", "uploads")
SUPPORTED_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}

os.makedirs(UPLOAD_DIR, exist_ok=True)


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        req_path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        # 1. API: List photos (plain list by default, or rich metadata with ?meta=1)
        if req_path == "/api/photos":
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()

            with_meta = query.get("meta", ["0"])[0] == "1"
            entries = []
            try:
                for f in os.listdir(UPLOAD_DIR):
                    if not f.startswith(".") and f.lower().endswith(tuple(SUPPORTED_TYPES.keys())):
                        fp = os.path.join(UPLOAD_DIR, f)
                        try:
                            st = os.stat(fp)
                            if sys.platform == "darwin" and hasattr(st, "st_birthtime"):
                                created_ns = int(st.st_birthtime * 1_000_000_000)
                            else:
                                created_ns = int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000)))
                            size = int(st.st_size)
                        except OSError:
                            created_ns = 0
                            size = 0
                        entries.append(
                            {
                                "name": f,
                                "created": round(created_ns / 1_000_000_000.0, 6),
                                "created_ns": str(created_ns),
                                "size": size,
                            }
                        )
                entries.sort(key=lambda item: item["name"])
            except Exception as e:
                print(f"Error listing files: {e}")

            payload = entries if with_meta else [item["name"] for item in entries]
            self.wfile.write(json.dumps(payload).encode("utf-8"))
            return

        # 1b. API: Smart Home cached status (updated every 3 minutes in background)
        if req_path == "/api/smart_home":
            snap = SMART_HOME.get_snapshot()
            body = json.dumps(snap, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # 1c. API: Screen dimming settings & computed auto state
        if req_path == "/api/screen":
            self._send_json(200, _compute_screen_status(_read_screen_settings()))
            return

        # 2. Serve uploaded files correctly
        # Url path: /assets/uploads/filename.jpg
        # File path: UPLOAD_DIR/filename.jpg
        if req_path.startswith("/assets/uploads/"):
            raw_name = urllib.parse.unquote(req_path[len("/assets/uploads/"):])
            # Prevent directory traversal
            filename = os.path.basename(raw_name)
            file_path = os.path.join(UPLOAD_DIR, filename)

            if os.path.exists(file_path) and os.path.isfile(file_path):
                _remove_photo_luma(deleted)
                self.send_response(200)
                # Guess mime type lightly or just serve
                self.send_header("Content-Type", SUPPORTED_TYPES.get(filename.lower().split(".")[-1], "application/octet-stream"))
                self.send_header("Content-Length", str(os.path.getsize(file_path)))
                self.end_headers()
                
                with open(file_path, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
                return
            else:
                self.send_error(404, "File not found")
                return

        # Prevent accidental exposure of backend scripts or config files
        if req_path.endswith((".py", ".json", ".env", ".pem", ".key")):
            self.send_error(403, "Forbidden")
            return

        # 3. Default behavior for other files (index.html, etc.)
        super().do_GET()

    def _send_json(self, status: int, obj: object) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        req_path = parsed.path

        # API: Update screen dimming settings
        if req_path == "/api/screen":
            content_length = int(self.headers.get("Content-Length", 0))
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode("utf-8"))
                updated = _write_screen_settings(data if isinstance(data, dict) else {})
                self._send_json(200, _compute_screen_status(updated))
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        # API: Force immediate refresh of Smart Home telemetry
        if req_path == "/api/smart_home/refresh":
            try:
                snap = SMART_HOME.poll_all()
                self._send_json(200, snap)
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})
            return

        # API: Execute control action on a Xiaomi device
        if req_path == "/api/smart_home/action":
            content_length = int(self.headers.get("Content-Length", 0))
            post_data = self.rfile.read(content_length)
            try:
                data = json.loads(post_data.decode("utf-8"))
                did = str(data.get("did", "")).strip()
                action = str(data.get("action", "")).strip()
                value = data.get("value")
                snap = SMART_HOME.execute_action(did=did, action=action, value=value)
                self._send_json(200, snap)
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})
            return

        # API: Delete photos
        if req_path == "/api/delete_photos":
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            
            try:
                data = json.loads(post_data.decode('utf-8'))
                filenames = data.get('filenames', [])
                
                deleted = []
                errors = []
                
                for filename in filenames:
                    # Security check: basename only
                    safe_filename = os.path.basename(filename)
                    file_path = os.path.join(UPLOAD_DIR, safe_filename)
                    
                    if os.path.exists(file_path):
                        try:
                            os.remove(file_path)
                            deleted.append(safe_filename)
                        except Exception as e:
                            errors.append(f"Failed to delete {safe_filename}: {e}")
                    else:
                        errors.append(f"File not found: {safe_filename}")
                
                _remove_photo_luma(deleted)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"deleted": deleted, "errors": errors}).encode("utf-8"))
                
            except Exception as e:
                self.send_error(400, f"Invalid request: {e}")
            return

        if req_path != "/upload":
            self.send_error(404, "Not found")
            return

        content_type = self.headers.get("Content-Type", "")
        ctype, pdict = cgi.parse_header(content_type)

        if ctype != "multipart/form-data":
            self.send_error(400, "Expected multipart/form-data")
            return

        # Нужно для cgi.FieldStorage
        pdict["boundary"] = pdict["boundary"].encode("utf-8")
        pdict["CONTENT-LENGTH"] = int(self.headers.get("Content-Length", 0))

        form = cgi.FieldStorage(
            fp=self.rfile,
            headers=self.headers,
            environ={
                "REQUEST_METHOD": "POST",
                "CONTENT_TYPE": content_type,
            },
            keep_blank_values=True,
        )

        if "file" not in form:
            self.send_error(400, "No file field in form")
            return

        file_field = form["file"]
        filename = file_field.filename or "unnamed_file"
        filename = os.path.basename(filename)

        save_path = os.path.join(UPLOAD_DIR, filename)

        with open(save_path, "wb") as f:
            f.write(file_field.file.read())

        # Можно также забрать media_item_id и предвычисленную яркость photo_luma с клиента
        media_id = form.getfirst("google_media_item_id", "")
        raw_luma = form.getfirst("photo_luma", "")
        if raw_luma:
            try:
                _update_photo_luma(filename, float(raw_luma))
            except Exception as exc:
                print(f"Warning: invalid photo_luma for {filename}: {exc}")

        print(f"Saved {filename} (media_item_id={media_id}, luma={raw_luma or 'n/a'}) -> {save_path}")

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(f"OK: saved {filename}\n".encode("utf-8"))


if __name__ == "__main__":
    SMART_HOME.start_background_poller()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    
    # Настройка SSL
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        context.load_cert_chain(certfile=CERT_FILE, keyfile=KEY_FILE)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        print(f"Serving HTTPS on https://{HOST}:{PORT}")
        httpd.serve_forever()
    except FileNotFoundError as e:
        print(f"Error loading certificates from {CERT_DIR}: {e}")
        exit(1)