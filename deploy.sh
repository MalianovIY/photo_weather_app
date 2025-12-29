#!/bin/bash
set -e

# Deploy script for Photo Weather App
# Usage: ./deploy.sh <REMOTE_HOST> <REMOTE_DIR>
# Example: ./deploy.sh pi@192.168.1.100 /home/pi/photo-app
# Or: ./deploy.sh clean

if [ "$1" == "clean" ]; then
    echo "Cleaning build artifacts..."
    rm -rf build/
    rm -f .build_hash_*
    echo "Clean complete."
    exit 0
fi

HOST=$1
DEST_DIR=$2

if [ -z "$HOST" ] || [ -z "$DEST_DIR" ]; then
    echo "Usage: ./deploy.sh <REMOTE_HOST> <REMOTE_DIR>"
    exit 1
fi

echo "Deploying to $HOST:$DEST_DIR"

# 1. Build Prod Artifact
echo "Building production artifact..."
./build.sh prod

# 2. Deploy
echo "Sending files to remove server..."
# Ensure the parent directory exists, create if not
ssh "$HOST" "mkdir -p $DEST_DIR"
# Backing up content
ssh "$HOST" "rsync -avz $DEST_DIR/assets/uploads $DEST_DIR/uploads_backup"

# Sync content
echo "Syncing content..."
rsync -avz --delete --ignore-errors --exclude "uploads_backup" build/prod/ "$HOST:$DEST_DIR/"

# 3. Setup Remote (Optional, or explicit)
echo "Running setup on remote..."
ssh "$HOST" "cd $DEST_DIR && bash setup.sh"

echo "Deployment complete."
echo "To run the app on remote:"
echo "  ssh $HOST 'cd $DEST_DIR && ./run.sh'"
