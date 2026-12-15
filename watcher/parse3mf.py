"""
Sliced 3MF parsing shared by the PrintBox watcher (watcher.py) and the cloud validator
Lambda (services/validator). Standard library only; no side effects on import.
"""
import html
import json
import logging
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

log = logging.getLogger("printbox")


def job_name(path: Path) -> str:
    name = path.name
    for suffix in (".gcode.3mf", ".3mf"):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


def fmt_duration(seconds: int) -> str:
    h, rem = divmod(int(seconds), 3600)
    m = rem // 60
    return f"{h}h {m:02d}m" if h else f"{m}m"


def _num(value, cast=float, default=None):
    try:
        return cast(value)
    except (TypeError, ValueError):
        return default


def _scalar(value):
    """project_settings values are sometimes 1-item lists."""
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def read_model_metadata(z: zipfile.ZipFile, names: set) -> dict:
    """<metadata name=...> values from the top of 3D/3dmodel.model (Application, Title, ...).

    Metadata comes before <resources>; MakerWorld descriptions can be long, so read up to
    there (capped at 4 MB) rather than a fixed small head.
    """
    if "3D/3dmodel.model" not in names:
        return {}
    head = b""
    with z.open("3D/3dmodel.model") as f:
        while len(head) < 4_000_000 and b"<resources" not in head:
            chunk = f.read(262144)
            if not chunk:
                break
            head += chunk
    text = head.decode("utf-8", "replace")
    return {k: html.unescape(v).strip()
            for k, v in re.findall(r'<metadata name="([^"]+)">([^<]*)</metadata>', text)}


def read_application(meta: dict) -> str | None:
    """Slicer name+version. OrcaSlicer writes Application="BambuStudio-<ver>" for
    compatibility and adds its own <metadata name="OrcaSlicer">2.5.1</metadata>."""
    if meta.get("OrcaSlicer"):
        return f"OrcaSlicer-{meta['OrcaSlicer']}"
    return meta.get("Application") or None


def parse_3mf(path: Path) -> dict:
    """Read Metadata/slice_info.config (+ project_settings.config) from a sliced 3MF."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if "Metadata/slice_info.config" not in names:
            raise ValueError(
                "No Metadata/slice_info.config - this is an unsliced project file. "
                "In the slicer use File > Export > 'Export plate sliced file' (.gcode.3mf)."
            )

        root = ET.fromstring(z.read("Metadata/slice_info.config"))
        header = {h.get("key"): h.get("value") for h in root.iter("header_item")}

        settings = {}
        if "Metadata/project_settings.config" in names:
            try:
                settings = json.loads(z.read("Metadata/project_settings.config"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                log.warning("project_settings.config present but not readable JSON")

        plates = []
        for plate in root.findall("plate"):
            md = {m.get("key"): m.get("value") for m in plate.findall("metadata")}
            idx = _num(md.get("index"), int, len(plates) + 1)
            filaments = [
                {
                    "slot": _num(f.get("id"), int),
                    "type": f.get("type"),
                    "color": f.get("color"),
                    "used_g": _num(f.get("used_g")),
                    "used_m": _num(f.get("used_m")),
                    "profile_id": f.get("tray_info_idx"),
                }
                for f in plate.findall("filament")
            ]
            prediction = _num(md.get("prediction"), int, 0)
            plates.append(
                {
                    "index": idx,
                    "print_time_s": prediction,
                    "print_time": fmt_duration(prediction),
                    "weight_g": _num(md.get("weight")),
                    "printer_model_id": md.get("printer_model_id"),
                    "nozzle_diameters": md.get("nozzle_diameters"),
                    "support_used": md.get("support_used"),
                    "filaments": filaments,
                    "warnings": [w.attrib for w in plate.findall("warning")],
                    "has_gcode": f"Metadata/plate_{idx}.gcode" in names,
                    "thumbnail_member": (
                        f"Metadata/plate_{idx}.png" if f"Metadata/plate_{idx}.png" in names else None
                    ),
                }
            )

        if not plates:
            raise ValueError("slice_info.config has no <plate> entries - nothing was sliced.")
        if not any(p["has_gcode"] for p in plates):
            raise ValueError(
                "No Metadata/plate_N.gcode inside - this is an unsliced project file. "
                "In the slicer use File > Export > 'Export plate sliced file' (.gcode.3mf)."
            )

        meta = read_model_metadata(z, names)
        return {
            "name": job_name(path),
            "title": meta.get("Title") or None,      # project title, e.g. from MakerWorld
            "source_file": path.name,
            "size_bytes": path.stat().st_size,
            "slicer": read_application(meta),       # e.g. "BambuStudio-02.03.01.51" / "OrcaSlicer-2.3.1"
            "slicer_version": header.get("OrcaSlicer-Version") or header.get("X-BBL-Client-Version"),
            "printer_model": _scalar(settings.get("printer_model")),
            "printer_variant": _scalar(settings.get("printer_variant")),
            "printer_settings_id": _scalar(settings.get("printer_settings_id")),
            "plate_count": len(plates),
            "total_print_time_s": sum(p["print_time_s"] for p in plates),
            "total_print_time": fmt_duration(sum(p["print_time_s"] for p in plates)),
            "total_weight_g": round(sum(p["weight_g"] or 0 for p in plates), 2),
            "materials": sorted({f["type"] for p in plates for f in p["filaments"] if f["type"]}),
            "plates": plates,
        }


def extract_thumbnails(path: Path, info: dict, dest_stem: Path) -> list[str]:
    saved = []
    with zipfile.ZipFile(path) as z:
        for p in info["plates"]:
            member = p.get("thumbnail_member")
            if member:
                out = dest_stem.with_name(f"{dest_stem.name}.plate{p['index']}.png")
                out.write_bytes(z.read(member))
                saved.append(out.name)
    return saved

