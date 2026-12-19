#!/bin/bash
set -e

# Resolve root directory of this release (works via symlink too)
ROOT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$ROOT_DIR"

echo "Running photo_weather_app v$(cat VERSION 2>/dev/null || echo '2.0.0') from $ROOT_DIR..."

# 0. Prepend local bin/ so rust/photo_weather_app uses our free Open-Meteo weather adapter
export PATH="$ROOT_DIR/bin:$PATH"

# 1. Load Environment
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source <(grep -vE '^\s*#|^\s*$' .env)
    set +a
    echo "Environment loaded from .env"
else
    echo "Error: .env file not found. Run ./setup.sh first."
    exit 1
fi

SERVER_DIR="python/server"
PYTHON_DIR="python"
RUST_BIN="rust/photo_weather_app"

if [ -f ".venv/bin/python3" ] && [ -x ".venv/bin/python3" ]; then
    VENV_PYTHON=".venv/bin/python3"
else
    echo "Warning: Virtual environment python not found. Falling back to system python3."
    VENV_PYTHON="python3"
fi

# 2. Inject Google Client ID
echo "Injecting Google Client ID..."
if [ -f "$SERVER_DIR/index.html" ]; then
    if [[ "$OSTYPE" == "darwin"* ]]; then
        sed -i '' "s/__GOOGLE_CLIENT_ID__/$APP_GOOGLE_CLIENT_ID/g" "$SERVER_DIR/index.html"
    else
        sed -i "s/__GOOGLE_CLIENT_ID__/$APP_GOOGLE_CLIENT_ID/g" "$SERVER_DIR/index.html"
    fi
else
    echo "Warning: index.html not found in $SERVER_DIR"
fi

# 3. Configure Paths for App
export APP_PYTHON_VENV_PATH="$ROOT_DIR/$VENV_PYTHON"
if [ "$VENV_PYTHON" == "python3" ]; then
    export APP_PYTHON_VENV_PATH="python3"
fi
export APP_GOOGLE_PHOTO_SYNC_SCRIPT="$ROOT_DIR/$PYTHON_DIR/google_photo_sync.py"
export APP_GOOGLE_CLIENT_SECRET_FILE="$ROOT_DIR/$SERVER_DIR/$APP_GOOGLE_CLIENT_SECRET_FILE"
export APP_WIND_DIRS_DIR="$ROOT_DIR/assets/wind_dirs"
export APP_UPLOADS_DIR="$ROOT_DIR/assets/uploads"
export APP_XIAOMI_STATUS_FILE="$ROOT_DIR/cache/xiaomi_status.json"
export APP_SCREEN_SETTINGS_FILE="$ROOT_DIR/cache/screen_settings.json"
export APP_XIAOMI_POLL_INTERVAL="${APP_XIAOMI_POLL_INTERVAL:-180}"

# Handle SSL Certificates path
if [ ! -d "$APP_SSL_CERT_DIR" ] && [ ! -d "$SERVER_DIR/$APP_SSL_CERT_DIR" ]; then
    if [ -d "/etc/letsencrypt/live/$APP_SSL_CERT_DIR" ]; then
        export APP_SSL_CERT_DIR="/etc/letsencrypt/live/$APP_SSL_CERT_DIR"
        echo "Found certificates in $APP_SSL_CERT_DIR"
    fi
fi

# 4. Wait for Wayland or X11 Display to be ready on boot
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export DISPLAY="${DISPLAY:-:0}"
export XAUTHORITY="${XAUTHORITY:-/home/ivan/.Xauthority}"
for _ in $(seq 1 20); do
    if [ -S "$XDG_RUNTIME_DIR/wayland-0" ]; then
        export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
        break
    fi
    if [ -S /tmp/.X11-unix/X0 ]; then
        break
    fi
    echo "Waiting for graphical display..."
    sleep 1
done

# 5. Start HTTPS Photo Upload Server
PORT=${APP_PORT:-443}
USE_SUDO=""
if [ "$PORT" -lt 1024 ]; then
    echo "Port $PORT requires sudo privileges."
    USE_SUDO="sudo -E"
fi

SERVER_PID=""
cleanup() {
    echo "Stopping Python Server..."
    if [ -n "$SERVER_PID" ]; then
        $USE_SUDO kill "$SERVER_PID" 2>/dev/null || true
    fi
    $USE_SUDO pkill -f "server\.py$" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting Python Server..."
(cd "$SERVER_DIR" && exec $USE_SUDO "$APP_PYTHON_VENV_PATH" server.py) &
SERVER_PID=$!

# 6. Start Rust GUI App
echo "Starting Rust App (WAYLAND_DISPLAY=${WAYLAND_DISPLAY:-none}, DISPLAY=$DISPLAY)..."
if [ -f "$RUST_BIN" ]; then
    # Trigger wl_pointer::enter on mutter Wayland after boot when mouse hasn't moved yet
    if [ -n "$WAYLAND_DISPLAY" ] && [ -e /dev/uinput ] && [ -f "$ROOT_DIR/$PYTHON_DIR/nudge_cursor.py" ]; then
        (sudo python3 "$ROOT_DIR/$PYTHON_DIR/nudge_cursor.py" >/dev/null 2>&1 || true) &
    fi
    "$RUST_BIN"
else
    echo "Error: Rust binary not found at $RUST_BIN."
    exit 1
fi

echo "Done."
