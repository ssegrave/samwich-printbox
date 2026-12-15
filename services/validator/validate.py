"""Checks for an uploaded sliced 3MF (docs/CLOUD.md stage 4.4, docs/INTAKE_SPEC.md Phase 1).

Pure functions, no AWS: `check_file(path)` returns (info, checks) where `checks` is a list of
{"name", "ok", "detail"} and `info` is parse_3mf's result (None if the file couldn't be parsed).
First version: container safety, sliced structure, printer + nozzle allowlist. The deep G-code
scan (temperatures, build volume, start/end G-code) comes later.
"""
import os
import zipfile
from pathlib import Path, PurePosixPath

from parse3mf import parse_3mf

MAX_FILE_BYTES = int(os.environ.get("MAX_FILE_MB", "200")) * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = int(os.environ.get("MAX_UNCOMPRESSED_MB", "1024")) * 1024 * 1024
MAX_ENTRIES = int(os.environ.get("MAX_ZIP_ENTRIES", "2000"))
ALLOWED_PRINTERS = {
    p.strip() for p in os.environ.get(
        "ALLOWED_PRINTERS", "Bambu Lab P1S,Bambu Lab H3C,Bambu Lab A1").split(",") if p.strip()
}
ALLOWED_NOZZLES = {
    n.strip() for n in os.environ.get("ALLOWED_NOZZLES", "0.2,0.4,0.6,0.8").split(",") if n.strip()
}


def _check(checks, name, ok, detail=""):
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return ok


def _unsafe_member(name: str) -> bool:
    p = PurePosixPath(name.replace("\\", "/"))
    return p.is_absolute() or ".." in p.parts or (len(name) > 1 and name[1] == ":")


def check_container(path: Path, checks: list) -> bool:
    size = path.stat().st_size
    if not _check(checks, "size", size <= MAX_FILE_BYTES, f"{size} bytes (max {MAX_FILE_BYTES})"):
        return False
    with open(path, "rb") as fh:
        magic = fh.read(4)
    if not _check(checks, "zip", magic == b"PK\x03\x04" and zipfile.is_zipfile(path),
                  "is a ZIP/3MF" if magic == b"PK\x03\x04" else "not a ZIP/3MF file"):
        return False
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except zipfile.BadZipFile as e:
        return _check(checks, "zip", False, f"damaged ZIP: {e}")
    if not _check(checks, "entries", len(infos) <= MAX_ENTRIES, f"{len(infos)} entries (max {MAX_ENTRIES})"):
        return False
    total = sum(i.file_size for i in infos)
    if not _check(checks, "uncompressed", total <= MAX_UNCOMPRESSED_BYTES,
                  f"{total} bytes uncompressed (max {MAX_UNCOMPRESSED_BYTES})"):
        return False
    bad = [i.filename for i in infos if _unsafe_member(i.filename)]
    return _check(checks, "paths", not bad, f"unsafe paths: {bad[:5]}" if bad else "all entry paths safe")


def _nozzles(info: dict) -> set:
    found = set()
    for plate in info["plates"]:
        for n in str(plate.get("nozzle_diameters") or "").replace(",", " ").split():
            found.add(n.rstrip("0").rstrip(".") if "." in n else n)
    return found


def check_file(path: Path):
    """Run every check. Returns (info or None, checks)."""
    path = Path(path)
    checks: list = []
    if not check_container(path, checks):
        return None, checks
    try:
        info = parse_3mf(path)
    except Exception as e:  # ValueError for unsliced files, anything else = malformed
        _check(checks, "sliced", False, str(e))
        return None, checks
    _check(checks, "sliced", True, f"{info['plate_count']} plate(s) with G-code")

    model = info.get("printer_model") or ""
    _check(checks, "printer", model in ALLOWED_PRINTERS,
           f"{model or 'unknown printer'}" + ("" if model in ALLOWED_PRINTERS
                                              else f" (allowed: {', '.join(sorted(ALLOWED_PRINTERS))})"))
    allowed = {n.rstrip("0").rstrip(".") for n in ALLOWED_NOZZLES}
    nozzles = _nozzles(info)
    _check(checks, "nozzle", nozzles and nozzles <= allowed,
           f"{', '.join(sorted(nozzles)) or 'unknown'} mm" + ("" if nozzles and nozzles <= allowed
                                                              else f" (allowed: {', '.join(sorted(allowed))})"))
    return info, checks


def passed(checks: list) -> bool:
    return bool(checks) and all(c["ok"] for c in checks)


def reasons(checks: list) -> list:
    return [f"{c['name']}: {c['detail']}" for c in checks if not c["ok"]]
