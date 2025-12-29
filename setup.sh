#!/bin/bash
set -e

# This script runs INSIDE the artifact directory on the remote machine.
echo "Setting up environment on remote..."

# 1. Check Dependencies
if ! command -v python3 &> /dev/null; then
    echo "Error: python3 could not be found."
    exit 1
fi

# 2. Check/Create .env
if [ ! -f .env ]; then
    echo "Warning: .env file not found."
    if [ -f .env.template ]; then
      cp .env.template .env
      echo "Created .env from template. PLEASE EDIT IT."
    else
      echo "No .env.template found either."
    fi
fi

# 3. Python Virtual Environment
echo "Setting up Python virtual environment..."
if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi
source .venv/bin/activate

# 4. Install Dependencies
REQUIREMENT_FILE="python/requirement.txt"
if [ -f "$REQUIREMENT_FILE" ]; then
    pip install -r "$REQUIREMENT_FILE"
else
    echo "Warning: $REQUIREMENT_FILE not found."
fi

# 5. Generate Assets
echo "Generating assets..."
export APP_WIND_DIRS_DIR="assets/wind_dirs"
python3 python/rotate_script.py

# 6. Secrets are already inside python/server/ from build process
echo "Setup complete."

