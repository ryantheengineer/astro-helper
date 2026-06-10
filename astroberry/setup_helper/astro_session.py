"""
Astro Session Starter — Flask prototype
Run with: python astro_session.py
Then open http://localhost:5000 on your phone (same network) or browser.

Locations are loaded from locations.yaml in the same directory.
On the Pi, the stub functions below get replaced with real D-Bus calls
and system clock commands. For now they just print and return success.
"""

from flask import Flask, request, jsonify, render_template
import json
import os
import yaml

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Config — edit these to match your setup
# ---------------------------------------------------------------------------

# Load observing site coordinates from locations.yaml
_LOCATIONS_FILE = os.path.join(os.path.dirname(__file__), "locations.yaml")

def load_locations() -> dict:
    """Load saved locations from locations.yaml. Returns an empty dict on error."""
    try:
        with open(_LOCATIONS_FILE, "r") as f:
            data = yaml.safe_load(f)
        return data.get("locations", {})
    except FileNotFoundError:
        print(f"[WARN] {_LOCATIONS_FILE} not found — no saved locations loaded.")
        return {}
    except yaml.YAMLError as e:
        print(f"[WARN] Could not parse locations.yaml: {e}")
        return {}

SAVED_LOCATIONS = load_locations()

EKOS_PROFILES = [
    "AVX + Canon 60D + ASI120MM",
    "AVX + Canon 60D (no guide)",
]

# On the Pi this points to wherever Ekos expects .esl scheduler files
PLANS_DIR = os.path.expanduser("~/plans")

# ---------------------------------------------------------------------------
# Stub functions — replace with real implementations on the Pi
# ---------------------------------------------------------------------------

def sync_time(iso_time: str):
    """On the Pi: subprocess.run(['sudo', 'date', '-s', iso_time])"""
    print(f"[STUB] Would sync system time to: {iso_time}")

def sync_location(lat: float, lon: float):
    """On the Pi: write lat/lon into ~/.config/kstarsrc [Location] block"""
    print(f"[STUB] Would set KStars location to: {lat}, {lon}")

def start_ekos_profile(profile: str):
    """On the Pi: D-Bus call to ekos.setProfile(profile) then ekos.start()"""
    print(f"[STUB] Would load Ekos profile: {profile}")

def connect_devices():
    """On the Pi: D-Bus call to ekos.connectDevices()"""
    print("[STUB] Would connect INDI devices")

def start_polar_align():
    """On the Pi: D-Bus call to open Ekos polar alignment module"""
    print("[STUB] Would start Ekos polar alignment mode")

def load_plan(filename: str):
    """On the Pi: D-Bus call to scheduler.loadScheduler(path)"""
    path = os.path.join(PLANS_DIR, filename)
    print(f"[STUB] Would load plan into Ekos scheduler: {path}")

def list_plans():
    """Return .esl files from the plans directory, or mock data if it doesn't exist."""
    if os.path.isdir(PLANS_DIR):
        files = [f for f in os.listdir(PLANS_DIR) if f.endswith(".esl")]
        return [{"name": f, "modified": "recently"} for f in sorted(files)]
    # Mock data for prototyping
    return [
        {"name": "M31_Andromeda_2hr_Ha.esl",  "modified": "Jun 8"},
        {"name": "NGC7000_LRGB_mosaic.esl",    "modified": "Jun 5"},
        {"name": "M42_Orion_Nebula.esl",        "modified": "May 30"},
    ]

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template(
        "index.html",
        saved_locations=json.dumps(SAVED_LOCATIONS),
        saved_locations_items=SAVED_LOCATIONS.items(),
        ekos_profiles=EKOS_PROFILES,
        plans=list_plans(),
    )

@app.route("/set_location", methods=["POST"])
def set_location():
    data = request.get_json()
    lat  = float(data.get("lat", 0))
    lon  = float(data.get("lon", 0))
    t    = data.get("time", "")
    sync_location(lat, lon)
    sync_time(t)
    return jsonify({
        "ok": True,
        "lat": round(lat, 4),
        "lon": round(lon, 4),
        "time": t,
    })

@app.route("/start_profile", methods=["POST"])
def start_profile():
    data    = request.get_json()
    profile = data.get("profile", "")
    start_ekos_profile(profile)
    connect_devices()
    return jsonify({"ok": True, "profile": profile})

@app.route("/polar_align", methods=["POST"])
def polar_align():
    start_polar_align()
    return jsonify({"ok": True})

@app.route("/load_plan", methods=["POST"])
def load_plan_route():
    data     = request.get_json()
    filename = data.get("filename", "")
    load_plan(filename)
    return jsonify({"ok": True, "filename": filename})

@app.route("/plans")
def plans():
    return jsonify(list_plans())

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # host="0.0.0.0" makes it reachable from your phone on the same network
    app.run(host="0.0.0.0", port=5000, debug=True)
