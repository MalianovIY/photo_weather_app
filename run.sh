#!/bin/bash
set -e

# This script runs INSIDE the artifact directory on the remote machine.
echo "Running application..."

# 1. Load Environment
if [ -f .env ]; then
    export $(grep -vE '^#|^$' .env | xargs)
    echo "Exported:"
    grep -v '^#' .env
else
    echo "Error: .env file not found. Run ./setup.sh first."
    exit 1
fi
# Relative paths from where the script is run (root of artifact)
SERVER_DIR="python/server"
PYTHON_DIR="python"
RUST_BIN="rust/photo_weather_app"

# Check for venv in standard locations
if [ -f ".venv/bin/python3" ] && [ -x ".venv/bin/python3" ]; then
    VENV_PYTHON=".venv/bin/python3"
else
    echo "Warning: Virtual environment python not found. Falling back to system python3."
    VENV_PYTHON="python3"
fi

# 2. Inject Client ID
echo "Injecting Google Client ID..."
if [ -f "$SERVER_DIR/index.html" ]; then
    # Use standard sed -i without empty backup string for Linux compatibility.
    # If running on macOS dev, this might fail, but this script is primarily for the artifact/remote.
    # To be safe for both, we can detect OS, but let's assume Linux target for the artifact run script.
    if [[ "$OSTYPE" == "darwin"* ]]; then
        sed -i '' "s/__GOOGLE_CLIENT_ID__/$APP_GOOGLE_CLIENT_ID/g" "$SERVER_DIR/index.html"
    else
        sed -i "s/__GOOGLE_CLIENT_ID__/$APP_GOOGLE_CLIENT_ID/g" "$SERVER_DIR/index.html"
    fi
else
    echo "Warning: index.html not found in $SERVER_DIR"
fi

# 3. Configure Paths for App
# Resolve absolute paths for the application runtime if needed, 
# but internally apps should handle relative paths or we pass $(pwd)
ROOT_DIR=$(pwd)
export APP_PYTHON_VENV_PATH="$ROOT_DIR/$VENV_PYTHON"
if [ "$VENV_PYTHON" == "python3" ]; then
    APP_PYTHON_VENV_PATH="python3"
fi
export APP_GOOGLE_CLIENT_SECRET_FILE="$ROOT_DIR/$SERVER_DIR/$APP_GOOGLE_CLIENT_SECRET_FILE"
export APP_WIND_DIRS_DIR="$ROOT_DIR/assets/wind_dirs"
export APP_UPLOADS_DIR="$ROOT_DIR/assets/uploads"
# Server SSL certs are relative to server execution directory (which connects to .env)

# Handle SSL Certificates path
if [ ! -d "$APP_SSL_CERT_DIR" ]; then
    echo "SSL Certificates directory not found: $APP_SSL_CERT_DIR"
fi

# 4. Start Server
# Determine if we need sudo for port binding (port < 1024)
PORT=${APP_PORT:-443}
USE_SUDO=""
if [ "$PORT" -lt 1024 ]; then
    echo "Port $PORT requires sudo privileges."
    USE_SUDO="sudo -E"
fi

# 4. Start Server
echo "Starting Python Server..."
# Run in background
(cd "$SERVER_DIR" && $USE_SUDO "$APP_PYTHON_VENV_PATH" server.py) &
SERVER_PID=$!

# 5. Start Rust App
echo "Starting Rust App..."
export DISPLAY=:0
if [ -f "$RUST_BIN" ]; then
    "$RUST_BIN"
else
    echo "Error: Rust binary not found at $RUST_BIN."
    $USE_SUDO kill $SERVER_PID
    exit 1
fi

# Cleanup
echo "Stopping Python Server..."
$USE_SUDO kill $SERVER_PID
echo "Done."
# change
