#!/usr/bin/env python3
"""Printer dispatch adapter example: dry-run by default, never auto-retries.

This is the reference implementation of WATCHKEEP's physical-actuator gate
pattern, extracted as a standalone example:

  - the exact approved artifact is verified by SHA-256 before anything is sent
  - machine model, single toolhead, operator filament confirmation and a clear
    plate are hard gates, not suggestions
  - every job gets a unique ID recorded in an append-only ledger
  - an ambiguous upload or start outcome is recorded UNKNOWN and refuses all
    later dispatches for that unit/attempt/toolpath: check the physical
    device, never retry blindly
  - live dispatch is triple-gated (--live + WATCHKEEP_PRINTER_LIVE=1 +
    credentials from the environment, never the command line)

The example targets a Flashforge Creator 5 Pro over its LAN HTTP interface,
but the gate pattern applies to any device that must not receive a model's
impulses directly. The pipeline that prepares slice records, evidence and
plan files (the caller side of build_dispatch_plan) lives in the print
project that uses this pattern; the adapter itself is deliberately
self-contained and depends on nothing but the standard library.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

PRINTER_MODEL = "Flashforge Creator 5 Pro"
CONFIRMATION_MODEL = "Creator 5 Pro"
BLOCKING_STATES = {"STARTED", "UNKNOWN", "UPLOADED"}
READY_TOKENS = {"idle", "ready", "standby", "available"}
LEDGER_DEFAULT = Path.home() / ".watchkeep-example" / "print-dispatch" / "ledger.jsonl"

FILAMENTS = {
    "pla": {"material_type": "PLA"},
    "petg": {"material_type": "PETG"},
}
DEFAULT_MATERIAL = "pla"

_RE_DURATION = re.compile(r"(\d+)\s*([dhms])")


class DispatchAmbiguous(RuntimeError):
    """Upload/start outcome unknown; manual physical check required."""

    def __init__(self, job_id, stage, error):
        super().__init__(
            f"ambiguous {stage} for job {job_id}: {error}; "
            f"DO NOT RETRY, check the printer physically")
        self.job_id = job_id
        self.stage = stage


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def parse_duration_seconds(text):
    """Duration string ('0d 2h 8m 45s', '15m 13s') -> int seconds, or None."""
    if not text:
        return None
    weights = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    parts = _RE_DURATION.findall(str(text))
    if not parts:
        return None
    return sum(int(n) * weights[u] for n, u in parts)


def _gather_states(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in ("state", "status", "printstatus", "statustext") \
                    and isinstance(v, str):
                out.append(v)
            else:
                _gather_states(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _gather_states(v, out)


def evaluate_readiness(detail):
    """(verified, reason) from a captured /detail response object."""
    if detail is None:
        return False, "no /detail capture supplied (UNVERIFIED)"
    if not isinstance(detail, dict):
        return False, "/detail capture is not a JSON object"
    code = detail.get("code")
    if code not in (None, 0, "0"):
        return False, f"printer error code {code!r}"
    states = []
    _gather_states(detail, states)
    if not states:
        return False, "unrecognized /detail shape (no state/status field)"
    for s in states:
        if s.strip().lower() in READY_TOKENS:
            return True, f"/detail state {s!r}"
    return False, f"printer not ready: states={states!r}"


def build_dispatch_plan(*, slice_rec, evidence, plan, gcode_path, unit,
                        product, attempt, machine_model, filament_confirmed,
                        plate_clear, readiness_detail=None, job_id=None):
    """Verify every gate (pure except the G-code file hash). Raises ValueError."""
    problems = []
    gcode_path = Path(gcode_path)
    gcode_sha = None
    if not gcode_path.exists():
        problems.append(f"gcode file missing: {gcode_path}")
    else:
        gcode_sha = sha256_hex(gcode_path.read_bytes())
    for label, want in (("slice record", slice_rec.get("toolpath_sha256")),
                        ("plan", plan.get("toolpath_sha256")),
                        ("evidence", evidence.get("gcode_sha256"))):
        if not want:
            problems.append(f"{label} toolpath hash missing")
        elif gcode_sha and want != gcode_sha:
            problems.append(f"{label} toolpath {want[:12]}... != gcode file {gcode_sha[:12]}...")
    material = plan.get("material") or slice_rec.get("material")
    if slice_rec.get("material") != material or plan.get("material") != material:
        problems.append("slice/plan material mismatch")
    mtype = FILAMENTS.get(material, {}).get("material_type")
    if not mtype:
        problems.append(f"unknown material key {material!r}")
    elif evidence.get("material_type") not in (None, mtype):
        problems.append(
            f"evidence material_type {evidence.get('material_type')!r} != {mtype!r}")
    est = slice_rec.get("estimates", {})
    used = slice_rec.get("used_tools") or plan.get("toolheads") or [
        i for i, g in enumerate(est.get("filament_used_g_list") or []) if g > 0]
    if len(used) != 1:
        problems.append(
            f"expected exactly one toolhead (pilot MVP), slice uses {used}")
    elif used[0] != 0:
        problems.append(f"pilot MVP dispatches from toolhead T0 only, slice uses T{used[0]}")
    ev_printer = evidence.get("printer") or ""
    machine_name = (((evidence.get("profiles") or {}).get("machine") or {}).get("name") or "")
    if machine_model != PRINTER_MODEL or CONFIRMATION_MODEL not in ev_printer \
            or CONFIRMATION_MODEL not in machine_name:
        problems.append(
            f"machine mismatch: plan={machine_model!r} evidence printer={ev_printer!r} "
            f"machine profile={machine_name!r} (want {PRINTER_MODEL!r})")
    grams = plan.get("grams_total")
    if not grams:
        grams = est.get("total_filament_used_g") or est.get("filament_used_g")
    if not grams:
        problems.append("grams missing in slice/plan")
    seconds = parse_duration_seconds(
        plan.get("print_time") or est.get("estimated_time"))
    if seconds is None:
        problems.append("print time missing/unparseable in slice/plan")
    if not (isinstance(filament_confirmed, str) and filament_confirmed.strip()):
        problems.append("filament confirmation missing (operator must confirm loaded spool)")
    if plate_clear is not True:
        problems.append("plate clear not confirmed by operator")
    try:
        unit_s = str(uuid.UUID(str(unit)))
        product_s = str(uuid.UUID(str(product)))
    except (ValueError, AttributeError, TypeError):
        problems.append("unit/product must be UUIDs")
        unit_s = product_s = ""
    if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
        problems.append("attempt must be int >= 1")
    if problems:
        raise ValueError("dispatch plan refused: " + "; ".join(problems))
    verified, why = evaluate_readiness(readiness_detail)
    return {
        "job_id": job_id or uuid.uuid4().hex,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "unit": unit_s,
        "product": product_s,
        "attempt": attempt,
        "model_id": plan.get("model_id"),
        "revision": plan.get("revision"),
        "source_sha256": plan.get("source_sha256") or slice_rec.get("source_sha256"),
        "material": material,
        "material_type": mtype,
        "toolheads": [0],
        "grams_total": grams,
        "seconds": seconds,
        "machine_model": machine_model,
        "toolpath_sha256": gcode_sha,
        "gcode_sha256": gcode_sha,
        "gcode_path": str(gcode_path),
        "evidence_sha256": plan.get("evidence_sha256") or slice_rec.get("evidence_sha256"),
        "filament_confirmed": filament_confirmed.strip(),
        "plate_clear": True,
        "readiness": {"verified": verified, "detail": why},
    }


def load_ledger(path):
    p = Path(path)
    if not p.exists():
        return []
    entries = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            entries.append(json.loads(line))
    return entries


def _append_ledger(path, entry):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _latest_by_job(entries):
    latest = {}
    for e in entries:
        latest[e.get("job_id")] = e
    return latest


def assert_dispatchable(entries, plan):
    latest = _latest_by_job(entries)
    if plan["job_id"] in latest:
        raise ValueError(f"duplicate job_id {plan['job_id']} already in ledger")
    for e in latest.values():
        if (e.get("unit") == plan["unit"] and e.get("attempt") == plan["attempt"]
                and e.get("toolpath_sha256") == plan["toolpath_sha256"]
                and e.get("state") in BLOCKING_STATES):
            raise ValueError(
                f"unit {plan['unit']} attempt {plan['attempt']} toolpath "
                f"{plan['toolpath_sha256'][:12]}... already {e.get('state')} "
                f"(job {e.get('job_id')}); never retry an ambiguous/started dispatch")


def _entry(plan, state, **extra):
    e = {"job_id": plan["job_id"], "unit": plan["unit"],
         "product": plan["product"], "attempt": plan["attempt"],
         "toolpath_sha256": plan["toolpath_sha256"], "state": state,
         "ts": time.time()}
    e.update(extra)
    return e


def dispatch(plan, ledger_path, *, live, env, transport):
    """Record PREPARED, then (only when live-gated) upload + start once."""
    entries = load_ledger(ledger_path)
    assert_dispatchable(entries, plan)
    _append_ledger(ledger_path, _entry(plan, "PREPARED"))
    if not live:
        return {"state": "PREPARED", "job_id": plan["job_id"], "dry_run": True}
    if env.get("WATCHKEEP_PRINTER_LIVE") != "1":
        raise ValueError("live dispatch gated off: WATCHKEEP_PRINTER_LIVE!=1")
    serial = (env.get("WATCHKEEP_PRINTER_SERIAL") or "").strip()
    checkcode = (env.get("WATCHKEEP_PRINTER_CHECKCODE") or "").strip()
    if not serial or not checkcode:
        raise ValueError("live dispatch needs WATCHKEEP_PRINTER_SERIAL/_CHECKCODE env")
    if not plan["readiness"]["verified"]:
        raise ValueError(
            f"printer readiness UNVERIFIED ({plan['readiness']['detail']}); "
            "capture /detail at dispatch time first")
    if transport is None:
        raise ValueError("live dispatch needs a transport")
    for stage, fn in (("upload", transport.upload), ("start", transport.start)):
        try:
            resp = fn(plan, serial, checkcode)
        except Exception as exc:  # noqa: BLE001 - outcome unknown by definition
            _append_ledger(ledger_path,
                           _entry(plan, "UNKNOWN", stage=stage, error=str(exc)[:300]))
            raise DispatchAmbiguous(plan["job_id"], stage, exc) from exc
        status = resp.get("status") if isinstance(resp, dict) else None
        if isinstance(status, int) and status >= 400:
            _append_ledger(ledger_path,
                           _entry(plan, "FAILED", stage=stage, response=str(resp)[:300]))
            raise RuntimeError(f"printer refused {stage}: HTTP {status} {str(resp)[:200]}")
        _append_ledger(ledger_path,
                       _entry(plan, "UPLOADED" if stage == "upload" else "STARTED",
                              stage=stage, response=str(resp)[:300]))
    return {"state": "STARTED", "job_id": plan["job_id"], "dry_run": False}


class HttpTransport:
    """Flashforge Creator 5 Pro HTTP REST transport (TCP 8898).

    Single attempt per call, no retries. HTTP error responses are
    returned as {"status": code, ...} (printer answered, unambiguous);
    network failures/timeouts raise (ambiguous). The materialMappings
    shape is UNVERIFIED until a day-one live capture confirms it.
    """

    def __init__(self, ip, port=8898, timeout=60, upload_timeout=300):
        self.base = f"http://{ip}:{port}"
        self.timeout = timeout
        self.upload_timeout = upload_timeout

    def _post(self, path, body, content_type, timeout):
        req = urllib.request.Request(
            self.base + path, data=body, method="POST",
            headers={"Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return {"status": r.status, "body": r.read().decode("utf-8", "replace")[:500]}
        except urllib.error.HTTPError as e:
            return {"status": e.code, "body": e.read().decode("utf-8", "replace")[:500]}

    def upload(self, plan, serial, checkcode):
        boundary = "wk" + uuid.uuid4().hex
        file_bytes = Path(plan["gcode_path"]).read_bytes()
        fname = f"{plan['toolpath_sha256']}.gcode"
        parts = []
        for key, val in (("serialNumber", serial), ("checkCode", checkcode),
                         ("printNow", "false")):
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f"name=\"{key}\"\r\n\r\n{val}\r\n".encode())
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f"name=\"file\"; filename=\"{fname}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n".encode()
            + file_bytes + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        return self._post("/uploadGcode", b"".join(parts),
                          f"multipart/form-data; boundary={boundary}",
                          self.upload_timeout)

    def start(self, plan, serial, checkcode):
        payload = {
            "serialNumber": serial,
            "checkCode": checkcode,
            "fileName": f"{plan['toolpath_sha256']}.gcode",
            "levelingBeforePrint": True,
            "flowCalibration": False,
            "materialMappings": [
                {"toolhead": 0, "filamentType": plan["material_type"]}],
        }
        return self._post("/printGcode", json.dumps(payload).encode(),
                          "application/json", self.timeout)

    def detail(self, serial, checkcode):
        payload = {"serialNumber": serial, "checkCode": checkcode}
        req = urllib.request.Request(
            self.base + "/detail", data=json.dumps(payload).encode(),
            method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))


def _load_json(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"{what} file unreadable: {path}") from exc
    except ValueError as exc:
        raise ValueError(f"{what} file is not valid JSON: {path}") from exc


def cmd_plan(args):
    slice_rec = _load_json(args.slice_json, "slice record")
    evidence = _load_json(args.evidence_json, "evidence")
    plan_in = _load_json(args.plan_json, "plan")
    if not args.gcode:
        raise ValueError("--gcode is required")
    detail = None
    if args.detail_json:
        detail = _load_json(args.detail_json, "/detail capture")
    built = build_dispatch_plan(
        slice_rec=slice_rec, evidence=evidence, plan=plan_in,
        gcode_path=args.gcode,
        unit=args.unit, product=args.product, attempt=args.attempt,
        machine_model=args.machine, filament_confirmed=args.filament_confirmed,
        plate_clear=args.plate_clear, readiness_detail=detail)
    print(json.dumps(built, indent=2, sort_keys=True))
    transport = None
    if args.live:
        if not args.yes:
            print("refusing: --live also requires --yes (owner confirmation)")
            return 2
        if not args.printer_ip:
            print("refusing: --live requires --printer-ip")
            return 2
        transport = HttpTransport(args.printer_ip)
    result = dispatch(built, args.ledger, live=args.live, env=os.environ,
                      transport=transport)
    print(json.dumps(result, sort_keys=True))
    return 0


def cmd_detail(args):
    serial = (os.environ.get("WATCHKEEP_PRINTER_SERIAL") or "").strip()
    checkcode = (os.environ.get("WATCHKEEP_PRINTER_CHECKCODE") or "").strip()
    if not serial or not checkcode:
        print("refusing: set WATCHKEEP_PRINTER_SERIAL/_CHECKCODE env first",
              file=sys.stderr)
        return 2
    detail = HttpTransport(args.printer_ip).detail(serial, checkcode)
    print(json.dumps(detail, indent=2, sort_keys=True))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Printer dispatch adapter example (dry-run unless triple-gated --live)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="verify gates, print plan, record ledger entry")
    p.add_argument("--gcode", required=True, help="path to the archived G-code file")
    p.add_argument("--slice-json", required=True, help="slice record JSON")
    p.add_argument("--evidence-json", required=True, help="slice evidence JSON")
    p.add_argument("--plan-json", required=True, help="approved plan JSON")
    p.add_argument("--material", choices=sorted(FILAMENTS), default=DEFAULT_MATERIAL)
    p.add_argument("--unit", required=True)
    p.add_argument("--product", required=True)
    p.add_argument("--attempt", type=int, required=True)
    p.add_argument("--machine", default=PRINTER_MODEL)
    p.add_argument("--filament-confirmed", required=True,
                   help="operator attestation, e.g. 'PLA spool A on T0'")
    p.add_argument("--plate-clear", action="store_true")
    p.add_argument("--detail-json", help="captured /detail response JSON file")
    p.add_argument("--ledger", default=str(LEDGER_DEFAULT))
    p.add_argument("--printer-ip")
    p.add_argument("--live", action="store_true",
                   help="attempt live dispatch (also needs env gates + --yes)")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser("detail", help="capture live /detail response (day-one only)")
    p.add_argument("--printer-ip", required=True)
    p.set_defaults(fn=cmd_detail)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except DispatchAmbiguous as exc:
        print(f"AMBIGUOUS: {exc}", file=sys.stderr)
        return 3
    except ValueError as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
