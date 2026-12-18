#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import json
import shutil
import urllib.parse
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import cgi
import ssl

from xiaomi_home import SmartHomeManager

os.chdir(os.path.dirname(os.path.abspath(__file__)))
APP_ROOT = Path(__file__).resolve().parent.parent.parent
SMART_HOME = SmartHomeManager(app_root=APP_ROOT)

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

        # 2. Serve uploaded files correctly
        # Url path: /assets/uploads/filename.jpg
        # File path: UPLOAD_DIR/filename.jpg
        if req_path.startswith("/assets/uploads/"):
            raw_name = urllib.parse.unquote(req_path[len("/assets/uploads/"):])
            # Prevent directory traversal
            filename = os.path.basename(raw_name)
            file_path = os.path.join(UPLOAD_DIR, filename)

            if os.path.exists(file_path) and os.path.isfile(file_path):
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

        # Можно также забрать media_item_id, если нужно
        media_id = form.getfirst("google_media_item_id", "")

        print(f"Saved {filename} (media_item_id={media_id}) -> {save_path}")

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