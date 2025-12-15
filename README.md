# Photo Weather App

A digital photo frame and weather dashboard application designed for Raspberry Pi 3. It cycles through your photo collection while displaying real-time weather and air quality information fetched from IQAir.

## Features

- **Photo Slideshow**: Automatically cycles through photos from a specified directory.
- **Weather & Air Quality**: Displays approximate weather conditions and Air Quality Index (AQI) based on a target location.
- **IQAir Integration**: Fetches data from multiple IQAir stations within a defined bounding box and approximates values for your exact location using Inverse Distance Weighting (IDW).
- **Wind Visualization**: Shows wind speed and direction.
- **Google Photos Integration**: Includes a web interface with Google Photos Picker to easily select and upload photos from your Google Photos library directly to the device.
- **Raspberry Pi Optimized**: Built with Rust for performance and low resource usage, targeting Raspberry Pi 3 (armv7).

## Prerequisites

- **Build Machine**:
  - Rust (stable)
  - Python 3
  - Docker (for cross-compiling to Raspberry Pi)
  - `pkg-config`, `gtk+3` (for local development)
- **Target (Raspberry Pi)**:
  - Raspberry Pi 3 or newer
  - Python 3
  - GTK3 libraries

## Setup

1.  **Clone the repository**:
    ```bash
    git clone <repository_url>
    cd photo_weather_app
    ```

2.  **Configuration**:
    Create a `secrets/.env` file based on `secrets.template/.env.template`:
    ```bash
    mkdir -p secrets
    cp secrets.template/.env.template secrets/.env
    nano secrets/.env
    ```
    Fill in the required variables:
    - `APP_WEATHER_MAP_BOX`: Bounding box coordinates (lat/lon) to search for IQAir stations.
    - `APP_WEATHER_TARGET_PLACE`: Your exact coordinates for weather approximation.
    - `APP_PYTHON_SERVER_URL`: URL for the backend server (if applicable).
    - **Google Photos (Optional)**:
      - `APP_GOOGLE_CLIENT_ID`: OAuth 2.0 Client ID from Google Cloud Console.
      - `APP_GOOGLE_CLIENT_SECRET_FILE`: Name of the JSON file with client secrets (downloaded from Google Console). Place client secret JSON in the `secrets/` directory or put a full path to the json file in this variable.

## Building

The project includes a `build.sh` script to handle local development builds and cross-compilation for Raspberry Pi.

### Local Development (macOS/Linux)
Builds and runs the application on your local machine.
```bash
./build.sh dev
# To run after building:
cd build/dev
./run.sh
```

### Production (Raspberry Pi 3)

The project uses **Cross-Compilation** to build the application on your powerful local machine (via Docker) and deploy the resulting binary to the Raspberry Pi.

```bash
./build.sh prod
```

#### Why Cross-Compile?
Building directly on a Raspberry Pi is possible but not recommended for this project:
1.  **Speed**: Compiling Rust (especially with GUI libraries like `GTK` and `egui`) is CPU and RAM intensive. It can take 30+ minutes on a Pi 3, versus <2 minutes on a Macbook/PC.
2.  **Resources**: The Pi 3 has limited RAM (1GB). Large builds often crash due to OOM (Out Of Memory) or wear out the SD card with swapping.
3.  **Stability**: Cross-compilation guarantees a clean build environment (defined in `Dockerfile`) that matches the target architecture (`armv7`), eliminating "works on my machine" issues related to mismatched system libraries.

**How it works:**
1.  `build.sh prod` detects the `prod` target.
2.  It uses `cross` (a Rust tool) which spins up a Docker container with the correct ARM compiler toolchain and pre-installed dependencies (GTK3, etc.).
3.  The binary is compiled inside Docker for `armv7-unknown-linux-gnueabihf`.
4.  The final artifacts are placed in `build/prod`.
5.  `deploy.sh` simply copies these ready-to-run files to the Pi.

### Cleaning
To clean build artifacts:
```bash
./build.sh clean       # Clean all
./build.sh clean-dev   # Clean dev only
./build.sh clean-prod  # Clean prod only
```

## Deployment

Use the `deploy.sh` script to sync the production build to your Raspberry Pi.

```bash
# Usage: ./deploy.sh <user@host> <destination_path>
./deploy.sh $RASPBERRY_USER@$RASPBERRY_HOST $RASPBERRY_APP_PATH
```

This script will:
1.  Connect to the remote host.
2.  **Backs up** existing `uploads` content to `uploads_backup` folder on the server (safety measure).
3.  Syncs the new build artifacts.

## Server Port & Privileges

By default, the Python server runs on **port 443 (HTTPS)** to be compatible with Google's strict redirect URI requirements.
- **Port 443 requires `sudo`**: You don't need `sudo` to start `./run.sh`, but the script will internally prompt for `sudo` to bind the server to privileged ports (< 1024).
- **Changing Port**: You can change `APP_PORT` in `.env`.
    - If you choose a non-privileged port (e.g., 8080), you *might* not need `sudo`.
    - **Important**: If you change the port, you **MUST** update your **Authorized redirect URIs** in the Google Cloud Console to match (e.g., `https://my-pi.local:8080/...`) if using Google Photos login.

## Running on Raspberry Pi

After deployment, you can run the application using the provided script:

```bash
cd $RASPBERRY_APP_PATH
./setup.sh  # Run once to set up Python venv and dependencies
./run.sh    # Start the application
```

For automatic startup, consider creating a systemd service pointing to `run.sh`.
