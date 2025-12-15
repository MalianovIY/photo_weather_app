#!/bin/bash
set -e

MODE=${1:-all}

if [[ "$MODE" == "clean"* ]]; then
    if [ "$MODE" == "clean-dev" ]; then
        echo "Cleaning dev build artifacts..."
        rm -rf build/dev
        rm -f build/.build_hash_dev
    elif [ "$MODE" == "clean-prod" ]; then
        echo "Cleaning prod build artifacts..."
        rm -rf build/prod
        rm -f build/.build_hash_prod
    else
        # clean all
        echo "Cleaning all build artifacts..."
        rm -rf build
        rm -rf rust/target
    fi
    echo "Clean complete."
    exit 0
fi

# Function to calculate MD5 of source files
function calculate_source_hash {
    # Calculate hash of relevant source files contents
    find rust python setup.sh run.sh -type f \( -not -path "*/__pycache__/*" -not -name "*.pyc" -not -name ".DS_Store" \) 2>/dev/null | sort | xargs cat | (md5 -q 2>/dev/null || md5sum | awk '{print $1}')
}

function build_mode {
    TARGET=$1
    echo "Checking build status for $TARGET..."

    HASH_FILE="build/.build_hash_$TARGET"
    CURRENT_HASH=$(calculate_source_hash)

    if [ -f "$HASH_FILE" ] && [ -d "build/$TARGET" ]; then
        STORED_HASH=$(cat "$HASH_FILE")
        if [ "$CURRENT_HASH" == "$STORED_HASH" ]; then
            echo "Source unchanged. Skipping build for $TARGET."
            return
        fi
    fi

    echo "Building for $TARGET..."

    cd rust
    DEST="../build/$TARGET"
    # Clean previous build
    rm -rf "$DEST"
    mkdir -p "$DEST/rust" "$DEST/python/server" "$DEST/assets/uploads"
    
    # Pre-flight checks
    if [ "$TARGET" == "prod" ]; then
        if ! docker info > /dev/null 2>&1; then
            echo "Error: Docker is not running. 'cross' requires Docker."
            exit 1
        fi
        # Raspberry Pi 3 usually runs 32-bit userland (armv7).
        # We use armv7-unknown-linux-gnueabihf to match Cross.toml configuration.
        RUST_TARGET="armv7-unknown-linux-gnueabihf" 
        # The old cross build and cp are removed here.
    else
        if ! command -v pkg-config &> /dev/null; then
             echo "Error: pkg-config is missing."
             exit 1
        fi
        if ! pkg-config --exists gdk-3.0; then
            echo "Error: GTK3 development libraries not found (gdk-3.0)."
            echo "On macOS: brew install gtk+3 pkg-config"
            exit 1
        fi
    fi

    # 1. Compile Rust
    echo "Compiling Rust..."
    if [ "$TARGET" == "prod" ]; then
        # Assumes 'cross' is installed and configured for Raspberry Pi (e.g., aarch64-unknown-linux-gnu or armv7-unknown-linux-gnueabihf)
        # Check Cross.toml for target if needed, or default to aarch64 which is common for Pi 3/4 with 64-bit OS.
        # If user is on 32-bit, they should change this.
        RUST_TARGET="armv7-unknown-linux-gnueabihf" # Ensure this matches the pre-flight check if needed
        # Run cross from project root (workspace will pick up 'rust' member)
        cross build --release --target "$RUST_TARGET"
        # Artifact is in target/ (root target dir for workspace)
        cp "target/$RUST_TARGET/release/photo_weather_app" "$DEST/rust/"
    else
        # For local build `cd rust` is fine and standard.
        cargo build
        cp target/debug/photo_weather_app "$DEST/rust/"
    fi
    
    # 2. Copy Python and Configs
    echo "Copying Python files and scripts..."
    cp -r ../python/* "$DEST/python/"
    
    # Copy setup and run scripts INTO the artifact so it is self-contained
    cp ../setup.sh "$DEST/"
    cp ../run.sh "$DEST/"
    
    # Copy requirements (it might be in python/ already due to cp -r python/* but let's be sure where setup looks for it)
    # The setup.sh expects it in python/requirement.txt, which is handled by cp -r python/*
    
    # 3. Copy Secrets (if they exist)
    if [ -d "../secrets" ]; then
        echo "Copying secrets..."
        cp -r ../secrets/* "$DEST/python/server/"
    fi
    
    # Copy .env template or actual .env if exists (for convenience, though deploy usually handles env)
    if [ -f "../secrets/.env" ]; then
        cp ../secrets/.env "$DEST/"
    fi
    
    # 4. Assets (Wind Dirs)
    echo "Generating assets..."
    export APP_WIND_DIRS_DIR="$DEST/assets/wind_dirs"
    # Ensure venv is used if available for generation
    if [ -f ../.venv/bin/activate ]; then
        source ../.venv/bin/activate
    fi
    # We need to make sure we run the script correctly
    python3 ../python/rotate_script.py
    
    # Save the new hash
    echo "Build for $TARGET complete. Artifacts in rust/$DEST"
    cd ..
    echo "$CURRENT_HASH" > "$HASH_FILE"
    
}

if [ "$MODE" == "dev" ] || [ "$MODE" == "all" ]; then
    build_mode dev
fi

if [ "$MODE" == "prod" ] || [ "$MODE" == "all" ]; then
    build_mode prod
fi
