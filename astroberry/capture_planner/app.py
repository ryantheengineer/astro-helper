"""
Ekos Session Planner
Imports targets from a Stellarium observing list JSON, lets you configure
both scheduler constraints and capture sequences per target, and exports
a .esl + per-target .esq files as a zip.

Run with: python app.py
"""

from flask import Flask, request, jsonify, send_file, render_template
import json
import io
import os
import re
import zipfile
from xml.etree.ElementTree import Element, SubElement, ElementTree, indent

app = Flask(__name__, template_folder=os.path.join(os.path.dirname(__file__), "templates"))

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

FRAME_W   = 6720   # Canon 60D sensor width (pixels)
FRAME_H   = 4480
FITS_DIR  = os.path.expanduser("~/AstroPictures")
PLANS_DIR = os.path.expanduser("~/plans")   # where .esq files live on the Pi

# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------

def parse_ra_to_hours(ra_str: str) -> float:
    """
    Accept multiple RA formats and return decimal hours.
      '00h42m44.4s'  →  0.7123
      '10.5'         →  10.5   (already decimal hours)
      '00:42:44.4'   →  0.7123
    """
    ra_str = ra_str.strip()
    # hms format
    m = re.match(r'(\d+)h\s*(\d+)m\s*([\d.]+)s', ra_str, re.I)
    if m:
        h, mn, s = float(m.group(1)), float(m.group(2)), float(m.group(3))
        return h + mn / 60 + s / 3600
    # colon-separated
    m = re.match(r'(\d+):(\d+):([\d.]+)', ra_str)
    if m:
        h, mn, s = float(m.group(1)), float(m.group(2)), float(m.group(3))
        return h + mn / 60 + s / 3600
    # plain decimal
    try:
        return float(ra_str)
    except ValueError:
        raise ValueError(f"Cannot parse RA: {ra_str!r}")


def parse_dec_to_deg(dec_str: str) -> float:
    """
    Accept multiple Dec formats and return decimal degrees.
      '+41°16\'09"'  →  41.2692
      '-05d30m00s'   → -5.5
      '-05:30:00'    → -5.5
      '41.2692'      →  41.2692
    """
    dec_str = dec_str.strip()
    sign = -1 if dec_str.startswith('-') else 1
    dec_str = dec_str.lstrip('+-')
    # degree/arcmin/arcsec with various separators
    m = re.match(r'(\d+)[°d]\s*(\d+)[\'m]\s*([\d.]+)[\"s]?', dec_str)
    if m:
        d, mn, s = float(m.group(1)), float(m.group(2)), float(m.group(3))
        return sign * (d + mn / 60 + s / 3600)
    # colon-separated
    m = re.match(r'(\d+):(\d+):([\d.]+)', dec_str)
    if m:
        d, mn, s = float(m.group(1)), float(m.group(2)), float(m.group(3))
        return sign * (d + mn / 60 + s / 3600)
    # plain decimal
    try:
        return sign * float(dec_str)
    except ValueError:
        raise ValueError(f"Cannot parse Dec: {dec_str!r}")


# ---------------------------------------------------------------------------
# Stellarium JSON parser
# ---------------------------------------------------------------------------

def parse_stellarium_json(text: str) -> list:
    """
    Parse a Stellarium observing list JSON export.
    Returns list of target dicts with normalised ra_hours and dec_deg.
    """
    data = json.loads(text)

    # Stellarium wraps lists under "observingLists" → first list → "objects"
    # Older bookmark files just have "bookmarks" as a dict of UUID → object
    targets = []

    if "observingLists" in data:
        for lst in data["observingLists"]:
            for obj in lst.get("objects", []):
                targets.append(_stellarium_obj(obj))
    elif "bookmarks" in data:
        for obj in data["bookmarks"].values():
            targets.append(_stellarium_obj(obj))
    else:
        raise ValueError("Unrecognised Stellarium JSON format")

    return targets


def _stellarium_obj(obj: dict) -> dict:
    name    = obj.get("name", "Unknown")
    ra_raw  = obj.get("ra", "0")
    dec_raw = obj.get("dec", "0")
    try:
        ra_h  = parse_ra_to_hours(ra_raw)
        dec_d = parse_dec_to_deg(dec_raw)
    except ValueError as e:
        ra_h  = 0.0
        dec_d = 0.0

    return {
        "name":          name,
        "ra_raw":        ra_raw,
        "dec_raw":       dec_raw,
        "ra_hours":      round(ra_h, 6),
        "dec_deg":       round(dec_d, 6),
        "type":          obj.get("type", obj.get("objType", "")),
        "magnitude":     obj.get("magnitude", ""),
        "constellation": obj.get("constellation", ""),
    }


# ---------------------------------------------------------------------------
# ESQ builder
# ---------------------------------------------------------------------------

def make_capture_job(target_name: str, exposure: float, count: int, filter_name: str) -> Element:
    job = Element("Job")

    def sub(tag, text, **attribs):
        el = SubElement(job, tag, **attribs)
        el.text = str(text)
        return el

    sub("Exposure",  exposure)
    sub("Format",    "FITS")
    sub("Encoding",  "FITS")

    binning = SubElement(job, "Binning")
    SubElement(binning, "X").text = "1"
    SubElement(binning, "Y").text = "1"

    frame = SubElement(job, "Frame")
    SubElement(frame, "X").text = "0"
    SubElement(frame, "Y").text = "0"
    SubElement(frame, "W").text = str(FRAME_W)
    SubElement(frame, "H").text = str(FRAME_H)

    sub("Temperature",  "0",      force="false")
    sub("Filter",       filter_name)
    sub("Type",         "Light")
    sub("Count",        count)
    sub("Delay",        "0")
    sub("TargetName",   target_name)
    sub("GuideDitherPerJob", "0")
    sub("FITSDirectory", FITS_DIR)
    sub("PlaceholderFormat",  "/%t/%T/%F/%t_%T_%F")
    sub("PlaceholderSuffix",  "3")
    sub("UploadMode",   "0")
    SubElement(job, "Properties")

    cal  = SubElement(job, "Calibration")
    pre  = SubElement(cal, "PreAction")
    SubElement(pre, "Type").text = "0"
    flat = SubElement(cal, "FlatDuration", dark="false")
    SubElement(flat, "Type").text = "Manual"

    return job


def build_esq(target_name: str, capture_jobs: list) -> str:
    root = Element("SequenceQueue", version="2.6")

    def gtag(tag, text, **attribs):
        el = SubElement(root, tag, **attribs)
        el.text = str(text)

    gtag("GuideDeviation",      "2",  enabled="false")
    gtag("GuideStartDeviation", "2",  enabled="false")

    hfr = SubElement(root, "HFRCheck", enabled="false")
    SubElement(hfr, "HFRDeviation").text    = "0.5"
    SubElement(hfr, "HFRCheckAlgorithm").text  = "0"
    SubElement(hfr, "HFRCheckThreshold").text  = "10"
    SubElement(hfr, "HFRCheckFrames").text     = "1"

    gtag("RefocusOnTemperatureDelta", "1",  enabled="false")
    gtag("RefocusEveryN",             "60", enabled="false")
    gtag("RefocusOnMeridianFlip",     "",   enabled="false")

    for j in capture_jobs:
        root.append(make_capture_job(target_name, j["exposure"], j["count"], j["filter"]))

    indent(root, space="  ")
    tree = ElementTree(root)
    buf  = io.BytesIO()
    tree.write(buf, encoding="utf-8", xml_declaration=True)
    return buf.getvalue().decode("utf-8")


# ---------------------------------------------------------------------------
# ESL builder
# ---------------------------------------------------------------------------

def build_esl(scheduler_jobs: list) -> str:
    """
    scheduler_jobs: list of dicts with keys:
      name, ra_hours, dec_deg, esq_path,
      startup_type ('ASAP' | 'At'), startup_value (ISO datetime string if 'At'),
      min_altitude (float), enforce_twilight (bool),
      completion_type ('Sequence' | 'FinishAt' | 'Loop'),
      completion_value (HH:MM:SS string if 'FinishAt'),
      steps: list of str from ['Track','Focus','Align','Guide']
    """
    root = Element("SchedulerList", version="1.6")

    profile = SubElement(root, "Profile")
    profile.text = "Default"

    for j in scheduler_jobs:
        job = SubElement(root, "Job")

        name_el = SubElement(job, "Name")
        name_el.text = j["name"]

        group_el = SubElement(job, "Group")
        group_el.text = ""

        coords = SubElement(job, "Coordinates")
        SubElement(coords, "J2000RA").text  = str(round(j["ra_hours"],  6))
        SubElement(coords, "J2000DE").text  = str(round(j["dec_deg"],   6))

        pa = SubElement(job, "PositionAngle")
        pa.text = str(j.get("position_angle", -181))

        seq = SubElement(job, "Sequence")
        seq.text = j["esq_path"]

        # Startup condition
        startup = SubElement(job, "StartupCondition")
        cond    = SubElement(startup, "Condition")
        if j.get("startup_type") == "At" and j.get("startup_value"):
            cond.set("value", j["startup_value"])
            cond.text = "At"
        else:
            cond.text = "ASAP"

        # Constraints
        constraints = SubElement(job, "Constraints")
        alt_c = SubElement(constraints, "Constraint", value=str(int(j.get("min_altitude", 30))))
        alt_c.text = "MinimumAltitude"
        if j.get("enforce_twilight", True):
            SubElement(constraints, "Constraint").text = "EnforceTwilight"
        if j.get("enforce_horizon", True):
            SubElement(constraints, "Constraint").text = "EnforceArtificialHorizon"

        # Completion condition
        completion = SubElement(job, "CompletionCondition")
        comp_cond  = SubElement(completion, "Condition")
        ct = j.get("completion_type", "Sequence")
        if ct == "FinishAt" and j.get("completion_value"):
            comp_cond.set("value", j["completion_value"])
            comp_cond.text = "FinishAt"
        elif ct == "Loop":
            comp_cond.text = "Loop"
        else:
            comp_cond.text = "Sequence"

        # Steps
        steps_el = SubElement(job, "Steps")
        for step in j.get("steps", ["Track", "Focus", "Align", "Guide"]):
            SubElement(steps_el, "Step").text = step

    # Scheduler-level settings
    SubElement(root, "SchedulerAlgorithm", value="1")
    err = SubElement(root, "ErrorHandlingStrategy", value="1")
    SubElement(err, "delay").text = "0"
    SubElement(root, "StartupProcedure")
    SubElement(root, "ShutdownProcedure")

    indent(root, space="  ")
    tree = ElementTree(root)
    buf  = io.BytesIO()
    tree.write(buf, encoding="utf-8", xml_declaration=True)
    return buf.getvalue().decode("utf-8")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/parse_stellarium", methods=["POST"])
def parse_stellarium():
    data = request.get_json()
    try:
        targets = parse_stellarium_json(data.get("json_text", ""))
        return jsonify({"ok": True, "targets": targets})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@app.route("/preview_esq", methods=["POST"])
def preview_esq():
    data        = request.get_json()
    target_name = data.get("target_name", "Target")
    jobs        = data.get("jobs", [])
    if not jobs:
        return jsonify({"ok": False, "error": "No capture jobs"}), 400
    try:
        return jsonify({"ok": True, "xml": build_esq(target_name, jobs)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/preview_esl", methods=["POST"])
def preview_esl():
    data = request.get_json()
    jobs = data.get("jobs", [])
    if not jobs:
        return jsonify({"ok": False, "error": "No scheduler jobs"}), 400
    try:
        return jsonify({"ok": True, "xml": build_esl(jobs)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/export_session", methods=["POST"])
def export_session():
    """
    Accepts the full session definition and returns a zip containing:
      - session.esl
      - <TargetName>.esq  for each target
    """
    data    = request.get_json()
    targets = data.get("targets", [])
    if not targets:
        return jsonify({"ok": False, "error": "No targets"}), 400

    plans_base = data.get("plans_dir", PLANS_DIR)

    zip_buf = io.BytesIO()
    scheduler_jobs = []

    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for t in targets:
            safe = re.sub(r'[^\w\- ]', '_', t["name"]).strip()
            esq_filename = f"{safe}.esq"
            esq_path     = os.path.join(plans_base, esq_filename)

            # Write .esq
            esq_xml = build_esq(t["name"], t.get("capture_jobs", []))
            zf.writestr(esq_filename, esq_xml)

            # Collect scheduler entry
            scheduler_jobs.append({
                "name":             t["name"],
                "ra_hours":         t["ra_hours"],
                "dec_deg":          t["dec_deg"],
                "esq_path":         esq_path,
                "position_angle":   t.get("position_angle", -181),
                "startup_type":     t.get("startup_type", "ASAP"),
                "startup_value":    t.get("startup_value", ""),
                "min_altitude":     t.get("min_altitude", 30),
                "enforce_twilight": t.get("enforce_twilight", True),
                "enforce_horizon":  t.get("enforce_horizon", True),
                "completion_type":  t.get("completion_type", "Sequence"),
                "completion_value": t.get("completion_value", ""),
                "steps":            t.get("steps", ["Track", "Focus", "Align", "Guide"]),
            })

        esl_xml = build_esl(scheduler_jobs)
        zf.writestr("session.esl", esl_xml)

    zip_buf.seek(0)
    return send_file(
        zip_buf,
        mimetype="application/zip",
        as_attachment=True,
        download_name="ekos_session.zip",
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
