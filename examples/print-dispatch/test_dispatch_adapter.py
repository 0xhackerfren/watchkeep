"""Offline tests for the dispatch adapter example (fake transport, no printer)."""
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pd = load_module("dispatch_adapter", HERE / "dispatch_adapter.py")

GCODE = b"gcode-bytes-for-dispatch-test"
GSHA = hashlib.sha256(GCODE).hexdigest()
UNIT = "11111111-1111-1111-1111-111111111111"
PRODUCT = "22222222-2222-2222-2222-222222222222"


def slice_rec(**over):
    rec = {"material": "pla", "toolpath_sha256": GSHA,
           "evidence_sha256": "e" * 64, "used_tools": [0],
           "estimates": {"total_filament_used_g": 3.68,
                         "filament_used_g_list": [3.68],
                         "estimated_time": "0d 0h 15m 13s",
                         "slicer_version": "2.5.4"}}
    rec.update(over)
    return rec


def evidence(**over):
    ev = {"version": 1, "printer": "Flashforge Creator 5 Pro",
          "gcode_sha256": GSHA, "material": "pla", "material_type": "PLA",
          "used_tools": [0],
          "profiles": {"machine": {"name": "WK Creator 5 Pro 0.4 nozzle",
                                   "sha256": "a" * 64}}}
    ev.update(over)
    return ev


def plan(**over):
    p = {"model_id": "a" * 32, "revision": 1, "source_sha256": "b" * 64,
         "material": "pla", "toolheads": [0], "grams_total": 3.68,
         "print_time": "0d 0h 15m 13s", "toolpath_sha256": GSHA,
         "evidence_sha256": "e" * 64}
    p.update(over)
    return p


class FakeTransport:
    def __init__(self, fail_upload=False, fail_start=False):
        self.calls = []
        self.fail_upload = fail_upload
        self.fail_start = fail_start

    def upload(self, plan, serial, checkcode):
        self.calls.append(("upload", plan["job_id"]))
        if self.fail_upload:
            raise TimeoutError("upload timed out")
        return {"status": 200}

    def start(self, plan, serial, checkcode):
        self.calls.append(("start", plan["job_id"]))
        if self.fail_start:
            raise TimeoutError("start timed out")
        return {"status": 200}


class BuildPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gcode = Path(self.tmp.name) / "plate.gcode"
        self.gcode.write_bytes(GCODE)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, **kw):
        args = dict(slice_rec=slice_rec(), evidence=evidence(), plan=plan(),
                    gcode_path=self.gcode, unit=UNIT, product=PRODUCT,
                    attempt=1, machine_model="Flashforge Creator 5 Pro",
                    filament_confirmed="PLA spool A loaded on T0",
                    plate_clear=True)
        args.update(kw)
        return pd.build_dispatch_plan(**args)

    def test_good_plan(self):
        p = self.build()
        self.assertEqual(p["toolpath_sha256"], GSHA)
        self.assertEqual(p["gcode_sha256"], GSHA)
        self.assertEqual(p["seconds"], 913)
        self.assertEqual(p["toolheads"], [0])
        self.assertFalse(p["readiness"]["verified"])
        self.assertEqual(len(p["job_id"]), 32)

    def test_gcode_file_mismatch_rejected(self):
        self.gcode.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            self.build()

    def test_evidence_toolpath_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            self.build(evidence=evidence(gcode_sha256="f" * 64))

    def test_wrong_machine_rejected(self):
        with self.assertRaises(ValueError):
            self.build(machine_model="Prusa MK4")
        with self.assertRaises(ValueError):
            self.build(evidence=evidence(printer="Some Other Printer"))

    def test_multicolor_and_wrong_tool_rejected(self):
        with self.assertRaises(ValueError):
            self.build(slice_rec=slice_rec(used_tools=[0, 1]),
                       plan=plan(toolheads=[0, 1]))
        with self.assertRaises(ValueError):
            self.build(slice_rec=slice_rec(used_tools=[1]),
                       plan=plan(toolheads=[1]))

    def test_confirmations_required(self):
        with self.assertRaises(ValueError):
            self.build(filament_confirmed="")
        with self.assertRaises(ValueError):
            self.build(plate_clear=False)

    def test_readiness_shapes(self):
        ok, why = pd.evaluate_readiness({"state": "idle"})
        self.assertTrue(ok, why)
        ok, why = pd.evaluate_readiness({"printStatus": "printing"})
        self.assertFalse(ok)
        ok, why = pd.evaluate_readiness({"mystery": 1})
        self.assertFalse(ok)
        ok, why = pd.evaluate_readiness({"code": -2, "state": "idle"})
        self.assertFalse(ok)
        ok, why = pd.evaluate_readiness(None)
        self.assertFalse(ok)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.gcode = Path(self.tmp.name) / "plate.gcode"
        self.gcode.write_bytes(GCODE)
        self.ledger = Path(self.tmp.name) / "ledger.jsonl"
        self.plan = pd.build_dispatch_plan(
            slice_rec=slice_rec(), evidence=evidence(), plan=plan(),
            gcode_path=self.gcode, unit=UNIT, product=PRODUCT, attempt=1,
            machine_model="Flashforge Creator 5 Pro",
            filament_confirmed="PLA spool A loaded on T0",
            plate_clear=True,
            readiness_detail={"state": "idle"})
        self.live_env = {"WATCHKEEP_PRINTER_LIVE": "1",
                         "WATCHKEEP_PRINTER_SERIAL": "SERIAL",
                         "WATCHKEEP_PRINTER_CHECKCODE": "1234"}

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_records_prepared_only(self):
        t = FakeTransport()
        result = pd.dispatch(self.plan, self.ledger, live=False, env={},
                             transport=t)
        self.assertEqual(result["state"], "PREPARED")
        self.assertEqual(t.calls, [])
        entries = pd.load_ledger(self.ledger)
        self.assertEqual([e["state"] for e in entries], ["PREPARED"])

    def test_live_gates_refuse_before_transport(self):
        t = FakeTransport()
        with self.assertRaises(ValueError):
            pd.dispatch(self.plan, self.ledger, live=True, env={}, transport=t)
        self.assertEqual(t.calls, [])

    def test_live_happy_path(self):
        t = FakeTransport()
        result = pd.dispatch(self.plan, self.ledger, live=True,
                             env=self.live_env, transport=t)
        self.assertEqual(result["state"], "STARTED")
        self.assertEqual([c[0] for c in t.calls], ["upload", "start"])
        states = [e["state"] for e in pd.load_ledger(self.ledger)]
        self.assertEqual(states, ["PREPARED", "UPLOADED", "STARTED"])

    def test_ambiguous_start_never_retried(self):
        t = FakeTransport(fail_start=True)
        with self.assertRaises(pd.DispatchAmbiguous):
            pd.dispatch(self.plan, self.ledger, live=True,
                        env=self.live_env, transport=t)
        states = [e["state"] for e in pd.load_ledger(self.ledger)]
        self.assertEqual(states[-1], "UNKNOWN")
        calls_after = list(t.calls)
        # A fresh plan for the same unit/attempt/toolpath must refuse.
        plan2 = pd.build_dispatch_plan(
            slice_rec=slice_rec(), evidence=evidence(), plan=plan(),
            gcode_path=self.gcode, unit=UNIT, product=PRODUCT, attempt=1,
            machine_model="Flashforge Creator 5 Pro",
            filament_confirmed="PLA spool A loaded on T0",
            plate_clear=True, readiness_detail={"state": "idle"})
        with self.assertRaises(ValueError):
            pd.dispatch(plan2, self.ledger, live=True, env=self.live_env,
                        transport=t)
        self.assertEqual(t.calls, calls_after)

    def test_ambiguous_upload_never_retried(self):
        t = FakeTransport(fail_upload=True)
        with self.assertRaises(pd.DispatchAmbiguous):
            pd.dispatch(self.plan, self.ledger, live=True,
                        env=self.live_env, transport=t)
        states = [e["state"] for e in pd.load_ledger(self.ledger)]
        self.assertEqual(states[-1], "UNKNOWN")
        self.assertEqual([c[0] for c in t.calls], ["upload"])


if __name__ == "__main__":
    unittest.main()
