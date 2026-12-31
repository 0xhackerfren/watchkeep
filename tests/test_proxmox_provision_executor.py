"""Offline tests for the creation-only provisioning executor. No network."""
from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from watchkeep.change_control import Change, ChangeError, execute
from watchkeep.executor.proxmox_provision import (
    UPID_RE, ProvisionRefused, ProxmoxProvisionExecutor, parse_recipe, parse_template_recipe,
    parse_vm_recipe,
)

# Real UPIDs observed from the lab's PVE 7.0.x build (Dec 3, 2026). The token
# user carries an exclamation mark and node-wide tasks carry an empty id; the
# regex must accept both or the executor refuses to track its own mutations.
LIVE_UPIDS = (
    "UPID:proxmox:0027ED32:059A79AC:6B11BFC1:vzstart:131:watchkeep-tf@pve!tf:",
    "UPID:proxmox:0027ECA7:059A6C07:6B11BF9E:vzstop:131:watchkeep-tf@pve!tf:",
    "UPID:proxmox:0027DE4D:059919EC:6B11BC3D:vncproxy:131:root@pam:",
    "UPID:proxmox:0025DE20:05574A1A:6B1113C2:aptupdate::root@pam:",
)


class UpidFormatTests(unittest.TestCase):
    def test_real_pve7_token_and_empty_id_upids_match(self):
        for upid in LIVE_UPIDS:
            self.assertIsNotNone(UPID_RE.match(upid), upid)

    def test_upid_with_path_or_injection_user_is_refused(self):
        for upid in (
            "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzstart:131:evil/../root:",
            "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzstart:131:user:x:",
        ):
            self.assertIsNone(UPID_RE.match(upid), upid)

RECIPE = ("vmid: 131\nhostname: uptime-kuma\ncores: 1\nmemory_mb: 1024\n"
          "disk_gb: 8\nbridge: vmbr0\nvlan_id: 0\n"
          "ostemplate: local:vztmpl/debian-12-standard_12.12-1_amd64.tar.zst\nstorage: local-lvm\n")


def fake_transport_factory(existing=None):
    existing = list(existing) if existing is not None else []
    calls = []
    fake_state = ["stopped"]

    def transport(method, path, query=None, form=None):
        calls.append((method, path, json.dumps(form, sort_keys=True) if form else None))
        if path == "/api2/json/cluster/resources" and method == "GET":
            return {"data": [dict(g, status=fake_state[0]) for g in existing]}
        if path.endswith("/lxc") and method == "POST":
            existing.append({"vmid": int(form["vmid"]), "name": form["hostname"]})
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:pctcreate:131:watchkeep-tf@pve:"}
        if "/tasks/" in path and path.endswith("/status"):
            return {"data": {"status": "stopped", "exitstatus": "OK"}}
        if path.endswith("/config") and method == "GET":
            return {"data": {"hostname": "uptime-kuma", "cores": 1, "memory": 1024,
                             "unprivileged": 1, "protection": 1,
                             "rootfs": "local-lvm:vm-131-disk-0,size=8"}}
        if path.endswith("/status/current") and method == "GET":
            return {"data": {"status": fake_state[0]}}
        if path.endswith("/status/start") and method == "POST":
            fake_state[0] = "running"
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzstart:131:watchkeep-tf@pve:"}
        if path.endswith("/status/stop") and method == "POST":
            fake_state[0] = "stopped"
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzstop:131:watchkeep-tf@pve:"}
        if path.endswith("/config") and method == "PUT":
            return {"data": None}
        if path.endswith("/131") and method == "DELETE":
            existing[:] = [g for g in existing if g.get("vmid") != 131]
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:pctdestroy:131:watchkeep-tf@pve:"}
        raise AssertionError(f"unexpected call {method} {path}")

    return transport, calls


def make_executor(existing=()):
    transport, calls = fake_transport_factory(existing)
    ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x", "proxmox",
                                  transport=transport, sleep=lambda s: None)
    return ex, calls


VM_RECIPE = ("vmid: 120\nname: watchkeep-nas\ncores: 2\nmemory_mb: 3072\n"
             "template_id: 9000\nbridge: vmbr0\nvlan_id: 30\nos_disk_gb: 24\n"
             "storage: local-lvm\ndata_disk_gb: 150\n"
             "ssh_public_key: ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeTestKey0000000000000000000000 watchkeep-agent-ct-access\n")


class VmFakeTransport:
    """QEMU-side fake: template, clone, config PUT/GET, resize, status."""

    def __init__(self, existing=None, templates=()):
        self.existing = list(existing) if existing is not None else []
        self.templates = list(templates)
        self.calls = []
        self.configs: dict[int, dict] = {}

    def __call__(self, method, path, query=None, form=None):
        self.calls.append((method, path, json.dumps(form, sort_keys=True) if form else None))
        if path == "/api2/json/cluster/resources" and method == "GET":
            return {"data": self.existing + [dict(t) for t in self.templates]}
        if path.endswith("/status/current") and method == "GET":
            vmid = int(path.split("/")[6])
            return {"data": {"status": "stopped"}}
        if "/clone" in path and method == "POST":
            newid = int(form["newid"])
            self.existing.append({"vmid": newid, "name": form["name"]})
            self.configs[newid] = {"name": form["name"]}
            return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzclone:"
                            f"{newid}:watchkeep-tf@pve!tf:"}
        if path.endswith("/config") and method == "PUT":
            vmid = int(path.split("/")[6])
            merged = dict(form or {})
            for key in ("cores", "memory", "protection", "unprivileged"):
                if key in merged and merged[key] is not None:
                    merged[key] = int(merged[key])
            # PVE expands "storage:size" disk forms into volume references.
            for key in ("scsi0", "scsi1", "scsi2", "virtio0", "sata0"):
                if key in merged and re.match(r"^[A-Za-z0-9_.-]+:\d+$", str(merged[key])):
                    storage, size = str(merged[key]).split(":", 1)
                    merged[key] = f"{storage}:vm-{vmid}-disk-{key[-1]},size={size}G"
            self.configs.setdefault(vmid, {}).update(merged)
            return {"data": None}
        if path.endswith("/config") and method == "GET":
            vmid = int(path.split("/")[6])
            return {"data": self.configs.get(vmid, {})}
        if path.endswith("/resize") and method == "POST":
            vmid = int(path.split("/")[6])
            disk = (query or {}).get("disk")
            size = (query or {}).get("size")
            self.configs.setdefault(vmid, {})[disk] = f"local-lvm:vm-{vmid}-disk-0,size={size}"
            return {"data": None}
        if "/tasks/" in path and path.endswith("/status"):
            return {"data": {"status": "stopped", "exitstatus": "OK"}}
        raise AssertionError(f"Unexpected call {method} {path}")


class VmCreateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "vm.jsonl"
        self.change = Change("g2-nas:proxmox:vm:120:create", "proxmox:vm:120", "create", VM_RECIPE)
        self.template = {"vmid": 9000, "name": "debian-12-cloud", "template": 1}

    def tearDown(self):
        self._tmp.cleanup()

    def test_vm_clone_flow_applies_and_verifies(self):
        fake = VmFakeTransport(templates=[self.template])
        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=fake, sleep=lambda s: None)
        result = execute(self.change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        clones = [c for c in fake.calls if c[0] == "POST" and "/clone" in c[1]]
        self.assertEqual(len(clones), 1)
        form = json.loads(clones[0][2])
        self.assertEqual(form["newid"], "120")
        self.assertEqual(form["name"], "watchkeep-nas")
        self.assertEqual(form["storage"], "local-lvm")
        config_puts = [c for c in fake.calls if c[0] == "PUT" and c[1].endswith("/config")]
        self.assertEqual(len(config_puts), 1)
        put_form = json.loads(config_puts[0][2])
        self.assertEqual(put_form["protection"], "1")
        self.assertEqual(put_form["ciuser"], "root")
        self.assertIn("tag=30", put_form["net0"])
        self.assertIn("bridge=vmbr0", put_form["net0"])
        self.assertIn("scsi1", put_form)
        resizes = [c for c in fake.calls if c[0] == "POST" and c[1].endswith("/resize")]
        self.assertEqual(len(resizes), 1)
        self.assertIn("/qemu/120/resize", resizes[0][1])
        self.assertTrue(ex.verify(self.change))

    def test_vm_create_refuses_existing_guest(self):
        fake = VmFakeTransport(existing=[{"vmid": 120, "name": "watchkeep-nas"}],
                               templates=[self.template])
        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=fake, sleep=lambda s: None)
        with self.assertRaises(ChangeError):
            execute(self.change, ex, self.journal)
        self.assertFalse(any("/clone" in c[1] for c in fake.calls))

    def test_vm_create_refuses_missing_template(self):
        fake = VmFakeTransport(templates=[])
        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=fake, sleep=lambda s: None)
        with self.assertRaises(ChangeError):
            execute(self.change, ex, self.journal)
        self.assertFalse(any("/clone" in c[1] for c in fake.calls))

    def test_vm_recipe_unknown_key_refused(self):
        with self.assertRaises(ProvisionRefused):
            parse_vm_recipe(VM_RECIPE + "root_password: hunter2\n")

    def test_vm_recipe_missing_key_refused(self):
        without_template = "\n".join(
            line for line in VM_RECIPE.splitlines() if not line.startswith("template_id:"))
        with self.assertRaises(ProvisionRefused):
            parse_vm_recipe(without_template)


import hashlib  # noqa: E402

TEMPLATE_RECIPE = ("vmid: 9000\nname: debian-12-cloud\ncores: 1\nmemory_mb: 512\n"
                   "bridge: vmbr0\nstorage: local-lvm\n"
                   "image_url: https://cloud.debian.org/images/cloud/bookworm/latest/"
                   "debian-12-generic-amd64.qcow2\n"
                   "image_sha512: "
                   "2be00f35e3004397f884aa62727c6e5821a4e1977ea11fd6d981b9478c9b33244"
                   "251fa9fed664b2801407757459ec6f34f48b677c602adb84facbb0b243e6159\n"
                   "image_bytes: 437649408\n")


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "conf.jsonl"
        self.backup_dir = Path(self._tmp.name) / "cfg-backups"

    def tearDown(self):
        self._tmp.cleanup()

    RECIPE = "ipconfig0: ip=192.168.10.120/24,gw=192.168.10.1\nonboot: 1\n"

    def _executor(self, initial_config):
        calls = []
        state = dict(initial_config)

        def transport(method, path, query=None, form=None):
            calls.append((method, path, json.dumps(form, sort_keys=True) if form else None))
            if path == "/api2/json/cluster/resources" and method == "GET":
                return {"data": [{"vmid": 120, "name": "watchkeep-nas", "type": "qemu"}]}
            if path.endswith("/qemu/120/config") and method == "GET":
                return {"data": dict(state)}
            if path.endswith("/config") and method == "GET":
                return {"data": dict(state)}
            def put_config(form):
                if form and "delete" in form:
                    for key in form["delete"].split(","):
                        state.pop(key, None)
                for key, value in (form or {}).items():
                    if key == "delete":
                        continue
                    # PVE stores a created disk as <storage>:vm-<id>-disk-<n>,
                    # size=<gb>G, never the create spec the recipe carried.
                    m = (re.match(r"^([A-Za-z0-9_.-]+):(\d{1,6})(,discard=on)?$",
                                  str(value))
                         if key in ("scsi2", "scsi3") else None)
                    state[key] = (f"{m.group(1)}:vm-120-disk-1,size={m.group(2)}G"
                                  if m else value)
                return {"data": None}

            if path.endswith("/config") and method == "PUT":
                return put_config(form)
            if path.endswith("/qemu/120/config") and method == "PUT":
                return put_config(form)
            raise AssertionError(f"Unexpected call {method} {path}")

        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=transport, sleep=lambda s: None,
                                      )
        os.environ["WATCHKEEP_CONFIG_BACKUP_DIR"] = str(self.backup_dir)
        return ex, calls, state

    def tearDown(self):
        os.environ.pop("WATCHKEEP_CONFIG_BACKUP_DIR", None)
        self._tmp.cleanup()

    def test_configure_flow_backup_apply_verify_and_rollback(self):
        initial = {"name": "watchkeep-nas", "cores": 2, "net0": "virtio,bridge=vmbr0"}
        ex, calls, state = self._executor(initial)
        change = Change("g2-nas:proxmox:vm:120:configure-static-ip", "proxmox:vm:120",
                        "configure", self.RECIPE)
        result = execute(change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        self.assertEqual(state.get("ipconfig0"), "ip=192.168.10.120/24,gw=192.168.10.1")
        self.assertEqual(state.get("onboot"), "1")

        # Rollback: restore the saved config and verify the restore itself.
        backup_id = result["backup_id"]
        self.assertTrue(backup_id.startswith("config-prestate:"))
        ex.restore(backup_id)
        self.assertNotIn("ipconfig0", state)
        self.assertNotIn("onboot", state)

    def test_configure_attach_new_disk_flow_and_rollback_detaches(self):
        initial = {"name": "watchkeep-nas", "cores": 2}
        ex, calls, state = self._executor(initial)
        change = Change("attach-print-disk", "proxmox:vm:120", "configure",
                        "scsi2: local-lvm:512\n")
        result = execute(change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        # The fake (like PVE) stored the created volume, not the create spec.
        self.assertEqual(state.get("scsi2"), "local-lvm:vm-120-disk-1,size=512G")
        self.assertTrue(ex.verify(change))
        state["scsi2"] = "local-lvm:vm-120-disk-1,size=256G"
        self.assertFalse(ex.verify(change))
        # Attaching an existing volume by reference verifies the same way.
        ref_change = Change("attach-existing-disk", "proxmox:vm:120",
                            "configure", "scsi2: local-lvm:vm-120-disk-1\n")
        state["scsi2"] = "local-lvm:vm-120-disk-1,size=512G"
        self.assertTrue(ex.verify(ref_change))
        # Rollback deletes the config key (detach); the volume survives.
        ex.restore(result["backup_id"])
        self.assertNotIn("scsi2", state)

    def test_configure_net_slot_flow_and_verify_forms(self):
        initial = {"name": "watchkeep-nas",
                   "net0": "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0"}
        ex, calls, state = self._executor(initial)
        change = Change("add-nic1", "proxmox:vm:120", "configure",
                        "net1: virtio,bridge=vmbr0,tag=30\n")
        result = execute(change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        # PVE reports virtio=<mac>,bridge=... form, never the recipe grammar.
        state["net1"] = "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0,tag=30"
        self.assertTrue(ex.verify(change))
        state["net1"] = "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0"
        self.assertFalse(ex.verify(change))
        ex.restore(result["backup_id"])
        self.assertNotIn("net1", state)

    def test_configure_net_refused_for_lxc(self):
        ex, calls, state = self._executor({"name": "watchkeep-nas"})
        change = Change("x", "proxmox:ct:120", "configure",
                        "net1: virtio,bridge=vmbr0\n")
        with self.assertRaises(ChangeError):
            execute(change, ex, self.journal)

    def test_configure_disk_spec_refused_for_lxc(self):
        ex, calls, state = self._executor({"name": "watchkeep-nas"})
        change = Change("x", "proxmox:ct:120", "configure",
                        "scsi2: local-lvm:512\n")
        with self.assertRaises(ChangeError):
            execute(change, ex, self.journal)

    def test_configure_refuses_unknown_keys(self):
        ex, calls, state = self._executor({"name": "watchkeep-nas"})
        change = Change("x", "proxmox:vm:120", "configure", "root_password: hunter2\n")
        with self.assertRaises(ChangeError):
            execute(change, ex, self.journal)
        self.assertIsNone(state.get("root_password"))

    def test_configure_startup_and_onboot_flow(self):
        initial = {"name": "watchkeep-nas", "cores": 2}
        ex, calls, state = self._executor(initial)
        change = Change("autostart-nas", "proxmox:vm:120", "configure",
                        "onboot: 1\nstartup: order=2,up=15,down=60\n")
        result = execute(change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        self.assertEqual(state.get("onboot"), "1")
        self.assertEqual(state.get("startup"), "order=2,up=15,down=60")
        self.assertTrue(ex.verify(change))
        ex.restore(result["backup_id"])
        self.assertNotIn("onboot", state)
        self.assertNotIn("startup", state)

    def test_configure_startup_rejects_hostile_value(self):
        ex, calls, state = self._executor({"name": "watchkeep-nas"})
        for diff in ("startup: order=1; rm -rf /\n",
                     "startup: order=9999\n",
                     "startup: \n"):
            change = Change("x", "proxmox:vm:120", "configure", diff)
            with self.assertRaises(ChangeError):
                execute(change, ex, self.journal)
            self.assertNotIn("startup", state)

    def test_configure_refuses_missing_guest(self):
        def transport(method, path, query=None, form=None):
            if path == "/api2/json/cluster/resources" and method == "GET":
                return {"data": []}
            raise AssertionError("no calls for a missing guest")
        os.environ["WATCHKEEP_CONFIG_BACKUP_DIR"] = str(self.backup_dir)
        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=transport, sleep=lambda s: None)
        change = Change("x", "proxmox:vm:120", "configure", self.RECIPE)
        with self.assertRaises(ChangeError):
            execute(change, ex, self.journal)


class TemplateRecipeParseTests(unittest.TestCase):
    def test_valid_template_recipe_parses(self):
        recipe = parse_template_recipe(TEMPLATE_RECIPE)
        self.assertEqual(recipe["vmid"], "9000")
        self.assertEqual(recipe["image_bytes"], "437649408")

    def test_non_debian_url_refused(self):
        hostile = TEMPLATE_RECIPE.replace("https://cloud.debian.org", "https://evil.example")
        with self.assertRaises(ProvisionRefused):
            parse_template_recipe(hostile)

    def test_unknown_key_refused(self):
        with self.assertRaises(ProvisionRefused):
            parse_template_recipe(TEMPLATE_RECIPE + "data_disk_gb: 10\n")


class TemplateBuildTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "tmpl.jsonl"
        self.change = Change("g2-nas:proxmox:vm:9000:create-template",
                             "proxmox:vm:9000", "create", TEMPLATE_RECIPE)
        self.image_bytes = b"fake-cloud-image-payload" * 8
        self.image_sha512 = hashlib.sha512(self.image_bytes).hexdigest()

    def tearDown(self):
        self._tmp.cleanup()

    def _fake_downloader(self):
        calls = []

        def downloader(url, expected_sha512, expected_bytes, dest_dir):
            calls.append(url)
            # The pinned size/checksum describe the REAL image; the test feeds
            # its own fake payload by patching the recipe values instead.
            payload = self.image_bytes
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / url.rsplit("/", 1)[-1]
            dest.write_bytes(payload)
            import hashlib as _h
            if _h.sha512(payload).hexdigest() != expected_sha512:
                raise ProvisionRefused("test image does not match the pinned sha512")
            return dest
        return downloader, calls

    def _recipe_for_fake(self):
        return self.change.diff.replace(
            "image_bytes: 437649408", f"image_bytes: {len(self.image_bytes)}").replace(
            "2be00f35e3004397f884aa62727c6e5821a4e1977ea11fd6d981b9478c9b33244"
            "251fa9fed664b2801407757459ec6f34f48b677c602adb84facbb0b243e6159",
            hashlib.sha512(self.image_bytes).hexdigest())

    def _fake_transport(self):
        calls = []
        configs: dict[int, dict] = {}

        def transport(method, path, query=None, form=None):
            calls.append((method, path))
            if path == "/api2/json/cluster/resources" and method == "GET":
                entries = [{"vmid": 9000, "name": "debian-12-cloud", "template": 1}] \
                    if configs.get(9000) else []
                return {"data": entries}
            if path.endswith("/upload") and method == "POST":
                return {"data": {"upid": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:"
                                          "download:0:watchkeep-tf@pve!tf:"}}
            if "/tasks/" in path and path.endswith("/status"):
                return {"data": {"status": "stopped", "exitstatus": "OK"}}
            if path.endswith("/storage/local/content"):
                return {"data": [{"volid": "local:import/debian-12-generic-amd64.qcow2",
                                  "size": 437649408}]}
            if path == "/api2/json/nodes/proxmox/qemu" and method == "POST":
                stored = dict(form)
                for key in ("cores", "memory", "agent"):
                    if key in stored:
                        stored[key] = int(stored[key])
                configs[int(form["vmid"])] = stored
                return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmcreate:"
                                f"{form['vmid']}:watchkeep-tf@pve!tf:"}
            if path.endswith("/qemu/9000/config") and method == "PUT":
                merged = dict(form or {})
                for key in ("template", "agent"):
                    if key in merged:
                        merged[key] = int(merged[key])
                configs.setdefault(9000, {}).update(merged)
                return {"data": None}
            if path.endswith("/qemu/9000/config") and method == "GET":
                return {"data": configs.get(9000, {})}
            if path.endswith("/qemu/9000/status/current") and method == "GET":
                return {"data": {"status": "stopped"}}
            if path == "/api2/json/nodes/proxmox/qemu/9000" and method == "DELETE":
                configs.pop(9000, None)
                return {"data": "UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:qmdestroy:"
                                "9000:watchkeep-tf@pve!tf:"}
            raise AssertionError(f"Unexpected call {method} {path}")

        return transport, calls

    def test_template_build_flow_applies_and_verifies(self):
        downloader, dl_calls = self._fake_downloader()
        uploads = []

        def uploader(storage, filename, filepath):
            uploads.append((storage, filename, filepath.stat().st_size))
            return f"{storage}:import/{filename}"

        transport, calls = self._fake_transport()
        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=transport, sleep=lambda s: None,
                                      downloader=downloader, uploader=uploader)
        change = Change(self.change.change_id, self.change.target, self.change.action,
                        self._recipe_for_fake())
        result = execute(change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        self.assertEqual(len(dl_calls), 1)
        self.assertIn("cloud.debian.org", dl_calls[0])
        self.assertEqual(uploads[0][0], "local")
        self.assertEqual(uploads[0][1], "debian-12-generic-amd64.qcow2")
        creates = [c for c in calls if c == ("POST", "/api2/json/nodes/proxmox/qemu")]
        self.assertEqual(len(creates), 1)
        self.assertTrue(ex.verify(change))

    def test_checksum_mismatch_refuses_download(self):
        def bad_downloader(url, expected_sha512, expected_bytes, dest_dir):
            dest = dest_dir / url.rsplit("/", 1)[-1]
            dest.write_bytes(b"tampered")
            raise ProvisionRefused("downloaded image does not match the pinned sha512")

        transport, calls = self._fake_transport()
        ex = ProxmoxProvisionExecutor("https://pve.invalid:8006", "watchkeep-tf@pve!tf=x",
                                      "proxmox", transport=transport, sleep=lambda s: None,
                                      downloader=bad_downloader)
        with self.assertRaises(ChangeError):
            execute(self.change, ex, self.journal)
        qm_creates = [c for c in calls if c == ("POST", "/api2/json/nodes/proxmox/qemu")]
        self.assertEqual(qm_creates, [])


class RecipeParseTests(unittest.TestCase):
    def test_valid_recipe_parses(self):
        recipe = parse_recipe(RECIPE)
        self.assertEqual(recipe["vmid"], "131")
        self.assertEqual(recipe["hostname"], "uptime-kuma")
        self.assertEqual(recipe["storage"], "local-lvm")

    def test_unknown_key_refused(self):
        with self.assertRaises(ProvisionRefused):
            parse_recipe(RECIPE + "root_password: hunter2\n")

    def test_missing_key_refused(self):
        with self.assertRaises(ProvisionRefused):
            parse_recipe("\n".join(l for l in RECIPE.splitlines() if not l.startswith("cores:")) + "\n")

    def test_bad_value_refused(self):
        with self.assertRaises(ProvisionRefused):
            parse_recipe(RECIPE.replace("bridge: vmbr0", "bridge: wan0"))


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "prov.jsonl"
        self.change = Change("g2-uptime-monitor:proxmox:ct:131:create", "proxmox:ct:131", "create", RECIPE)

    def tearDown(self):
        self._tmp.cleanup()

    def test_create_refuses_existing_guest(self):
        ex, calls = make_executor(existing=[{"vmid": 131, "name": "uptime-kuma"}])
        with self.assertRaises(ChangeError):
            execute(self.change, ex, self.journal)
        self.assertFalse(any(c[0] == "POST" and c[1].endswith("/lxc") for c in calls))

    def test_create_flow_applies_and_verifies(self):
        ex, calls = make_executor(existing=[])
        result = execute(self.change, ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        posts = [c for c in calls if c[0] == "POST" and c[1].endswith("/lxc")]
        self.assertEqual(len(posts), 1)
        form = json.loads(posts[0][2])
        self.assertEqual(form["vmid"], "131")
        self.assertEqual(form["unprivileged"], "1")
        self.assertEqual(form["protection"], "1")
        self.assertEqual(form["rootfs"], "local-lvm:8")
        self.assertEqual(form["net0"], "name=eth0,bridge=vmbr0,firewall=1,ip=dhcp")

    def test_verify_failure_rolls_back_by_destroying(self):
        ex, calls = make_executor(existing=[])
        original_verify = ex.verify

        def failing_verify(change):
            return False

        ex.verify = failing_verify
        with self.assertRaises(Exception):
            execute(self.change, ex, self.journal)
        deletes = [c for c in calls if c[0] == "DELETE" and c[1].endswith("/131")]
        self.assertEqual(len(deletes), 1)

    def test_modify_action_refused(self):
        ex, calls = make_executor(existing=[{"vmid": 131}])
        change = Change("x", "proxmox:ct:131", "configure", RECIPE)
        with self.assertRaises(ChangeError):
            execute(change, ex, self.journal)
        self.assertFalse(any(c[0] == "POST" for c in calls))

    def test_journal_has_no_recipe_values(self):
        ex, _ = make_executor(existing=[])
        execute(self.change, ex, self.journal)
        text = self.journal.read_text()
        self.assertNotIn("uptime-kuma", text)
        self.assertIn("applied_verified", text)

    def test_task_status_path_percent_encodes_upid(self):
        ex, calls = make_executor(existing=[])
        ex._wait_for_task("UPID:proxmox:0000ABCD:0000ABCD:0000ABCD:vzcreate:131:watchkeep-tf@pve:")
        status_paths = [c[1] for c in calls if "/tasks/" in c[1]]
        self.assertEqual(len(status_paths), 1)
        self.assertIn("%3A", status_paths[0])
        self.assertNotIn("UPID:", status_paths[0].split("/tasks/")[1].split("/status")[0])


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.journal = Path(self._tmp.name) / "lifecycle.jsonl"

    def tearDown(self):
        self._tmp.cleanup()

    def _change(self, action):
        return Change(f"g2-uptime-monitor:proxmox:ct:131:{action}", "proxmox:ct:131",
                      action, "start the uptime-kuma container")

    def test_start_runs_and_verifies_running(self):
        ex, calls = make_executor(existing=[{"vmid": 131}])
        result = execute(self._change("start"), ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        self.assertTrue(any(c[1].endswith("/status/start") and c[0] == "POST" for c in calls))

    def test_stop_runs_and_verifies_stopped(self):
        ex, calls = make_executor(existing=[{"vmid": 131}])
        result = execute(self._change("stop"), ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        self.assertTrue(any(c[1].endswith("/status/stop") and c[0] == "POST" for c in calls))

    def test_lifecycle_refuses_missing_guest(self):
        ex, calls = make_executor(existing=[])
        with self.assertRaises(ChangeError):
            execute(self._change("start"), ex, self.journal)
        self.assertFalse(any(c[1].endswith("/status/start") for c in calls))

    def test_stop_on_stopped_guest_is_idempotent_success(self):
        """PVE 7 answers 500 'CT not running' for a redundant stop; treat as done."""
        def transport(method, path, query=None, form=None):
            if path.endswith("/status/stop") and method == "POST":
                from urllib.error import HTTPError
                raise HTTPError("https://pve.invalid:8006", 500,
                                "CT 131 not running", None, None)
            if path.endswith("/status/current") and method == "GET":
                return {"data": {"status": "stopped"}}
            if path == "/api2/json/cluster/resources" and method == "GET":
                return {"data": [{"vmid": 131}]}
            raise AssertionError(f"Unexpected call {method} {path}")

        ex = ProxmoxProvisionExecutor(
            "https://pve.invalid:8006", "watchkeep@pve!tf=dummy", "proxmox",
            transport=transport)
        result = execute(self._change("stop"), ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")

    def test_lifecycle_rollback_is_noop(self):
        ex, _ = make_executor(existing=[{"vmid": 131}])
        ex.restore("prestate-exists:131")  # must not raise

    def test_destroy_removes_guest_and_verifies_absent(self):
        ex, calls = make_executor(existing=[{"vmid": 131}])
        result = execute(self._change("destroy"), ex, self.journal)
        self.assertEqual(result["status"], "applied_verified")
        self.assertTrue(any(c[0] == "DELETE" for c in calls))

    def test_destroy_refuses_missing_guest(self):
        ex, _ = make_executor(existing=[])
        with self.assertRaises(ChangeError):
            execute(self._change("destroy"), ex, self.journal)


if __name__ == "__main__":
    unittest.main()