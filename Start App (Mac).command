#!/bin/bash
# ===========================================================
#  PulseWatch AI - Starting Up
#  Real-Time AI Monitoring & Incident Intelligence Center
#  Was made by Oleh Datsyk
# ===========================================================
set -e
cd "$(dirname "$0")"

echo "==========================================================="
echo " PulseWatch AI - Starting Up"
echo " Real-Time AI Monitoring & Incident Intelligence Center"
echo " Was made by Oleh Datsyk"
echo "==========================================================="
echo

if [ ! -f "app.py" ]; then
    echo "[ERROR] app.py was not found in this folder."
    echo "Please run this script from inside the pulsewatch-ai project folder."
    read -n 1 -s -r -p "Press any key to exit..."
    exit 1
fi
if [ ! -f "requirements.txt" ]; then
    echo "[ERROR] requirements.txt was not found in this folder."
    read -n 1 -s -r -p "Press any key to exit..."
    exit 1
fi

echo "[1/9] Looking for Python 3.11+..."
PYCMD=""
for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        PYCMD="$candidate"
        break
    fi
done

if [ -z "$PYCMD" ]; then
    echo "[ERROR] python3 was not found on this system."
    echo "Install Python 3.11+ from https://www.python.org/downloads/ or 'brew install python@3.11'"
    read -n 1 -s -r -p "Press any key to exit..."
    exit 1
fi

PYVER=$($PYCMD -c 'import sys; print("%d.%d" % sys.version_info[:2])')
PYMAJOR=$(echo "$PYVER" | cut -d. -f1)
PYMINOR=$(echo "$PYVER" | cut -d. -f2)
echo "      Found Python $PYVER ($PYCMD)"
if [ "$PYMAJOR" -lt 3 ] || { [ "$PYMAJOR" -eq 3 ] && [ "$PYMINOR" -lt 11 ]; }; then
    echo "[WARNING] Python 3.11+ is recommended. Found $PYVER. Attempting to continue..."
fi

echo "[2/9] Checking virtual environment..."
if [ ! -f "venv/bin/python" ]; then
    echo "      Creating a new virtual environment in ./venv ..."
    rm -rf venv
    "$PYCMD" -m venv venv
else
    echo "      Existing virtual environment looks OK."
fi

echo "[3/9] Activating virtual environment..."
# shellcheck disable=SC1091
source venv/bin/activate

echo "[4/9] Upgrading pip..."
python -m pip install --upgrade pip >/dev/null

echo "[5/9] Installing dependencies from requirements.txt (this can take a minute the first time)..."
python -m pip install -r requirements.txt

echo "[6/9] Checking .env configuration..."
if [ ! -f ".env" ]; then
    if [ -f ".env.example" ]; then
        cp .env.example .env
        echo "      Created .env from .env.example."
    else
        echo "      No .env.example found; continuing with default settings."
    fi
else
    echo "      .env already exists - leaving it as is."
fi
echo "      NOTE: OpenAI / Claude / Gemini API keys are OPTIONAL. Core monitoring,"
echo "      alerts, incidents, anomaly detection, logs, and the dashboard all work"
echo "      with no AI provider configured. Add keys to .env later if you want AI"
echo "      incident analysis, log analysis, and report generation."

echo "[7/9] Launching PulseWatch AI (Uvicorn)..."
uvicorn app:app --host 127.0.0.1 --port 8000 --reload &
UVICORN_PID=$!

cleanup() {
    echo
    echo "Stopping PulseWatch AI (pid $UVICORN_PID)..."
    kill "$UVICORN_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "[8/9] Waiting for the server to become healthy..."
READY=0
for i in $(seq 1 40); do
    if curl -s -o /dev/null -w "%{http_code}" http://localhost:8000/api/health 2>/dev/null | grep -q "200"; then
        READY=1
        break
    fi
    sleep 1
done
if [ "$READY" -eq 0 ]; then
    echo "[WARNING] Server did not respond within 40 seconds. Check the output above for errors."
else
    echo "      Server is healthy."
fi

echo "[9/9] Opening the dashboard in your browser..."
open "http://localhost:8000" 2>/dev/null || true

echo
echo "==========================================================="
echo " PulseWatch AI is running at http://localhost:8000"
echo " Health check:                http://localhost:8000/api/health"
echo " WebSocket feed:               ws://localhost:8000/ws/monitoring"
echo " Keep this Terminal window open while using the app."
echo " Press Ctrl+C here to stop the server."
echo "==========================================================="
echo
echo "First time running this script? You may need to make it executable once:"
echo "  chmod +x \"Start App (Mac).command\""
echo

wait "$UVICORN_PID"
