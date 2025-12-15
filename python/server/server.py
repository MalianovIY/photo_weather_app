#!/usr/bin/env python3
import os
import json
import shutil
from http.server import HTTPServer, SimpleHTTPRequestHandler
import cgi

UPLOAD_DIR = os.environ.get("APP_UPLOADS_DIR", "uploads")
HOST = os.environ.get("APP_HOST", "0.0.0.0")
PORT = int(os.environ.get("APP_PORT", 443))

os.makedirs(UPLOAD_DIR, exist_ok=True)


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self):
        # 1. API: List photos
        if self.path == "/api/photos":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            
            files = []
            try:
                # List all files in UPLOAD_DIR
                for f in os.listdir(UPLOAD_DIR):
                    if not f.startswith("."):
                        files.append(f)
                files.sort()
            except Exception as e:
                print(f"Error listing files: {e}")
            
            self.wfile.write(json.dumps(files).encode("utf-8"))
            return

        # 2. Serve uploaded files correctly
        # Url path: /assets/uploads/filename.jpg
        # File path: UPLOAD_DIR/filename.jpg
        if self.path.startswith("/assets/uploads/"):
            filename = self.path.replace("/assets/uploads/", "")
            # Prevent directory traversal
            filename = os.path.basename(filename)
            file_path = os.path.join(UPLOAD_DIR, filename)

            if os.path.exists(file_path) and os.path.isfile(file_path):
                self.send_response(200)
                # Guess mime type lightly or just serve
                if filename.lower().endswith(".webp"):
                    self.send_header("Content-Type", "image/webp")
                elif filename.lower().endswith(".jpg") or filename.lower().endswith(".jpeg"):
                    self.send_header("Content-Type", "image/jpeg")
                elif filename.lower().endswith(".png"):
                    self.send_header("Content-Type", "image/png")
                else:
                    self.send_header("Content-Type", "application/octet-stream")
                
                self.send_header("Content-Length", str(os.path.getsize(file_path)))
                self.end_headers()
                
                with open(file_path, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
                return
            else:
                self.send_error(404, "File not found")
                return

        # 3. Default behavior for other files (index.html, etc.)
        super().do_GET()

    def do_POST(self):
        # API: Delete photos
        if self.path == "/api/delete_photos":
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

        if self.path != "/upload":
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
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    
    import ssl

    # Get config from env
    HOST = os.environ.get("APP_HOST", "0.0.0.0")
    PORT = int(os.environ.get("APP_PORT", 443))
    
    # Пути к сертификатам
    CERT_DIR = os.environ.get("APP_SSL_CERT_DIR", "your-domain-certificates-folder")
    CERT_FILE_NAME = os.environ.get("APP_SSL_CERT_FILE", "fullchain.pem")
    KEY_FILE_NAME = os.environ.get("APP_SSL_KEY_FILE", "privkey.pem")

    CERT_FILE = os.path.join(CERT_DIR, CERT_FILE_NAME)
    KEY_FILE = os.path.join(CERT_DIR, KEY_FILE_NAME)

    httpd = HTTPServer((HOST, PORT), Handler)
    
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