#!/bin/sh
# WATCHKEEP pfSense shim installer: deploys the allowlisted dispatcher and
# authorizes its restrict+ForceCommand key. Idempotent; appends one
# authorized_keys line; nothing else is modified.
set -eu
SHIM_KEY="REPLACE_WITH_YOUR_AGENT_SSH_PUBLIC_KEY watchkeep-pfsense-shim"
SHIM_PATH=/usr/local/bin/watchkeep-pfsense-shim

echo "=== shim deploy ==="
if [ -f "$SHIM_PATH" ]; then
    echo "shim exists - replacing with the git version"
fi
cat > "$SHIM_PATH" <<'EOF_SHIM'
#!/usr/local/bin/php
<?php
/* WATCHKEEP pfSense shim: allowlisted firewall operations for the executor.
 *
 * Invoked ONLY through a restrict+ForceCommand SSH key: no interactive shell
 * is possible with this key. Each invocation reads ONE JSON recipe from
 * stdin: {"op": "...", "params": {...}}. Ops are allowlisted, parameters are
 * regex-validated, and every invocation is journaled with a hash of the
 * input - never the input itself.
 *
 * Safety invariants enforced here, not by callers:
 *   - only rules whose descr starts with "WATCHKEEP:" can be added/removed
 *   - the operator's admin-SSH rule can never be removed
 *   - no rule may block 10.20.10.0/24 from reaching the firewall itself
 *   - every mutation is preceded by an automatic /conf/config.xml backup
 */

$SHIM_LOG = '/root/watchkeep-shim.log';
$BACKUP_DIR = '/root/watchkeep-backups';
$MAX_INPUT = 8192;

function journal($record) {
    global $SHIM_LOG;
    $record['ts'] = gmdate('Y-m-d\TH:i:s\Z');
    file_put_contents($SHIM_LOG, json_encode($record) . PHP_EOL, FILE_APPEND | LOCK_EX);
}

function out($payload) {
    echo json_encode($payload), PHP_EOL;
}

stream_set_timeout(STDIN, 10);
$raw = stream_get_contents(STDIN, $MAX_INPUT + 1);
if (strlen($raw) > $MAX_INPUT) { out(array("ok" => false, "error" => "input too large")); exit(2); }
$request = json_decode($raw, true);
$op = is_array($request) && isset($request["op"]) ? $request["op"] : null;

try {
    if (!is_array($request)) { throw new Exception("input must be a JSON object"); }
    $params = isset($request["params"]) && is_array($request["params"]) ? $request["params"] : array();

    require_once "/etc/inc/config.inc";
    require_once "/etc/inc/filter.inc";
    require_once "/etc/inc/util.inc";

    if ($op === "rule.list") {
        $rules = array();
        foreach ($config["filter"]["rule"] as $r) {
            if (strpos((string)$r["descr"], "WATCHKEEP:") === 0) {
                $rules[] = array("descr" => $r["descr"],
                                 "interface" => $r["interface"],
                                 "source" => isset($r["source"]["address"]) ? $r["source"]["address"] : "",
                                 "destination" => $r["destination"],
                                 "port" => isset($r["destination"]["port"]) ? $r["destination"]["port"] : "");
            }
        }
        journal(array("event" => "shim_op", "op" => "rule.list", "count" => count($rules)));
        out(array("ok" => true, "rules" => $rules));
        exit(0);
    }

    if ($op === "rule.add") {
        $need = array("interface", "source", "port", "descr");
        foreach ($need as $k) {
            if (!isset($params[$k]) || !is_string($params[$k]) || strlen($params[$k]) > 96) {
                throw new Exception("missing or invalid parameter: " . $k);
            }
        }
        if (strpos($params["descr"], "WATCHKEEP:") !== 0) {
            throw new Exception("descr must start with WATCHKEEP:");
        }
        if (!preg_match('/^(lan|opt\d{1,2})$/', $params["interface"])) { throw new Exception("invalid interface"); }
        if (!preg_match('#^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$#', $params["source"])) { throw new Exception("invalid source CIDR"); }
        if (!preg_match('#^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$#', $params["destination"])) { throw new Exception("invalid destination CIDR"); }
        if (!preg_match('/^\d{1,5}(-\d{1,5})?$/', $params["port"])) { throw new Exception("invalid port"); }
        if (isset($params["type"]) && $params["type"] !== "pass") { throw new Exception("only pass rules may be added by the shim"); }

        // Anti-lockout invariant: the admin-SSH rule must survive every change.
        $admin_ok = false;
        foreach ($config["filter"]["rule"] as $r) {
            if ((string)$r["descr"] === "WATCHKEEP: admin ssh from trusted home") { $admin_ok = true; break; }
        }
        if (!$admin_ok) { throw new Exception("admin-ssh rule missing; refusing to mutate"); }

        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-rule-" . time() . ".xml");

        $now = (string)time();
        $rule = array(
            "type" => "pass",
            "interface" => $params["interface"],
            "ipprotocol" => "inet",
            "protocol" => "tcp",
            "source" => array("address" => $params["source"]),
            "destination" => array("address" => $params["destination"], "port" => $params["port"]),
            "descr" => $params["descr"],
            "tracker" => $now,
            "created" => array("time" => $now, "username" => "watchkeep"),
            "updated" => array("time" => $now, "username" => "watchkeep"),
        );
        // Insert at position 0: shim rules evaluate before the block wall.
        array_unshift($config["filter"]["rule"], $rule);
        write_config("WATCHKEEP shim: " . $params["descr"]);
        filter_configure();
        journal(array("event" => "shim_op", "op" => "rule.add", "descr_sha256" => hash("sha256", $params["descr"])));
        out(array("ok" => true, "added" => $params["descr"]));
        exit(0);
    }

    if ($op === "rule.remove") {
        if (!isset($params["descr"]) || strpos($params["descr"], "WATCHKEEP:") !== 0) {
            throw new Exception("only WATCHKEEP: rules may be removed");
        }
        if ($params["descr"] === "WATCHKEEP: admin ssh from trusted home") {
            throw new Exception("the admin-ssh rule is protected and cannot be removed");
        }
        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-rule-" . time() . ".xml");
        $kept = array();
        $removed = 0;
        foreach ($config["filter"]["rule"] as $r) {
            if ((string)$r["descr"] === $params["descr"]) { $removed++; continue; }
            $kept[] = $r;
        }
        if ($removed === 0) { out(array("ok" => true, "removed" => 0, "note" => "no matching rule")); exit(0); }
        $config["filter"]["rule"] = $kept;
        write_config("WATCHKEEP shim: remove " . $params["descr"]);
        filter_configure();
        journal(array("event" => "shim_op", "op" => "rule.remove", "descr_sha256" => hash("sha256", $params["descr"]), "removed" => $removed));
        out(array("ok" => true, "removed" => $removed));
        exit(0);
    }

    if ($op === "config.restore-last") {
        $files = glob($BACKUP_DIR . "/pre-rule-*.xml");
        if (!$files) { throw new Exception("no backups exist"); }
        sort($files);
        $last = end($files);
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-restore-" . time() . ".xml");
        copy($last, "/conf/config.xml");
        filter_configure();
        journal(array("event" => "shim_op", "op" => "config.restore-last", "from" => hash("sha256", $last)));
        out(array("ok" => true, "restored_from" => basename($last)));
        exit(0);
    }

    if ($op === "dhcp.map.list") {
        $iface = isset($params["interface"]) ? $params["interface"] : "";
        if (!preg_match('/^(lan|opt\d{1,2})$/', $iface)) { throw new Exception("invalid interface"); }
        $maps = array();
        $section = isset($config["dhcpd"][$iface]) && is_array($config["dhcpd"][$iface])
            ? $config["dhcpd"][$iface] : array();
        $existing = isset($section["staticmap"]) && is_array($section["staticmap"])
            ? $section["staticmap"] : array();
        foreach ($existing as $m) {
            $maps[] = array("mac" => isset($m["mac"]) ? $m["mac"] : "",
                            "ipaddr" => isset($m["ipaddr"]) ? $m["ipaddr"] : "",
                            "hostname" => isset($m["hostname"]) ? $m["hostname"] : "",
                            "descr" => isset($m["descr"]) ? $m["descr"] : "");
        }
        journal(array("event" => "shim_op", "op" => "dhcp.map.list", "count" => count($maps)));
        out(array("ok" => true, "interface" => $iface, "maps" => $maps));
        exit(0);
    }

    if ($op === "dhcp.map.add") {
        $need = array("interface", "mac", "ip", "hostname", "descr");
        foreach ($need as $k) {
            if (!isset($params[$k]) || !is_string($params[$k]) || strlen($params[$k]) > 96) {
                throw new Exception("missing or invalid parameter: " . $k);
            }
        }
        if (!preg_match('/^(lan|opt\d{1,2})$/', $params["interface"])) { throw new Exception("invalid interface"); }
        if (!preg_match('/^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$/', $params["mac"])) { throw new Exception("invalid mac"); }
        if (!preg_match('#^\d{1,3}(\.\d{1,3}){3}$#', $params["ip"])) { throw new Exception("invalid ip"); }
        if (!preg_match('/^[A-Za-z0-9-]{1,63}$/', $params["hostname"])) { throw new Exception("invalid hostname"); }
        if (strpos($params["descr"], "WATCHKEEP:") !== 0) { throw new Exception("descr must start with WATCHKEEP:"); }
        $iface = $params["interface"];
        if (!isset($config["dhcpd"][$iface]) || !is_array($config["dhcpd"][$iface])) {
            throw new Exception("dhcpd not configured for interface");
        }
        // Never hand the interface's own gateway address to a client.
        $iface_ip = isset($config["interfaces"][$iface]["ipaddr"]) ? $config["interfaces"][$iface]["ipaddr"] : "";
        if ($params["ip"] === $iface_ip) { throw new Exception("ip is the interface gateway address"); }
        $existing = isset($config["dhcpd"][$iface]["staticmap"]) && is_array($config["dhcpd"][$iface]["staticmap"])
            ? $config["dhcpd"][$iface]["staticmap"] : array();
        foreach ($existing as $m) {
            if (strcasecmp((string)$m["mac"], $params["mac"]) === 0) { throw new Exception("static map for mac already exists"); }
            if ((string)$m["ipaddr"] === $params["ip"]) { throw new Exception("static map for ip already exists"); }
        }
        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-dhcp-" . time() . ".xml");
        $entry = array("mac" => strtolower($params["mac"]), "cid" => "",
            "ipaddr" => $params["ip"], "hostname" => $params["hostname"],
            "descr" => $params["descr"], "earlydnsregpolicy" => "",
            "filename" => "", "rootpath" => "", "defaultleasetime" => "",
            "maxleasetime" => "", "gateway" => "", "domain" => "",
            "domainsearchlist" => "", "ddnsdomain" => "",
            "ddnsdomainprimary" => "", "ddnsdomainsecondary" => "",
            "tftp" => "", "ldap" => "", "nextserver" => "");
        $config["dhcpd"][$iface]["staticmap"][] = $entry;
        write_config("WATCHKEEP shim: dhcp map add " . $params["descr"]);
        require_once "/etc/inc/services.inc";
        services_dhcpd_configure();
        journal(array("event" => "shim_op", "op" => "dhcp.map.add", "descr_sha256" => hash("sha256", $params["descr"])));
        out(array("ok" => true, "added" => $params["descr"]));
        exit(0);
    }

    if ($op === "dhcp.map.remove") {
        $iface = isset($params["interface"]) ? $params["interface"] : "";
        $mac = isset($params["mac"]) ? $params["mac"] : "";
        if (!preg_match('/^(lan|opt\d{1,2})$/', $iface)) { throw new Exception("invalid interface"); }
        if (!preg_match('/^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$/', $mac)) { throw new Exception("invalid mac"); }
        $existing = isset($config["dhcpd"][$iface]["staticmap"]) && is_array($config["dhcpd"][$iface]["staticmap"])
            ? $config["dhcpd"][$iface]["staticmap"] : array();
        $found = -1;
        foreach ($existing as $i => $m) {
            if (strcasecmp((string)$m["mac"], $mac) === 0) { $found = $i; break; }
        }
        if ($found < 0) { out(array("ok" => true, "removed" => 0, "note" => "no matching static map")); exit(0); }
        if (strpos((string)$existing[$found]["descr"], "WATCHKEEP:") !== 0) {
            throw new Exception("only WATCHKEEP-managed static maps may be removed");
        }
        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-dhcp-" . time() . ".xml");
        array_splice($config["dhcpd"][$iface]["staticmap"], $found, 1);
        write_config("WATCHKEEP shim: dhcp map remove");
        require_once "/etc/inc/services.inc";
        services_dhcpd_configure();
        journal(array("event" => "shim_op", "op" => "dhcp.map.remove", "removed" => 1));
        out(array("ok" => true, "removed" => 1));
        exit(0);
    }

    if ($op === "rule.batch") {
        $ops = isset($params["ops"]) && is_array($params["ops"]) ? $params["ops"] : null;
        if (!$ops || count($ops) > 24) { throw new Exception("ops must be a list of 1..24 rule ops"); }
        // Anti-lockout invariant: the admin-SSH rule must survive every change.
        $admin_ok = false;
        foreach ($config["filter"]["rule"] as $r) {
            if ((string)$r["descr"] === "WATCHKEEP: admin ssh from trusted home") { $admin_ok = true; break; }
        }
        if (!$admin_ok) { throw new Exception("admin-ssh rule missing; refusing to mutate"); }
        foreach ($ops as $entry) {
            if (!isset($entry["op"]) || !in_array($entry["op"], array("rule.add", "rule.remove"), true)) {
                throw new Exception("batch allows rule.add and rule.remove only");
            }
            $d = isset($entry["params"]["descr"]) ? $entry["params"]["descr"] : "";
            if (strpos($d, "WATCHKEEP:") !== 0 || $d === "WATCHKEEP: admin ssh from trusted home") {
                throw new Exception("batch touches only non-admin WATCHKEEP rules");
            }
        }
        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-batch-" . time() . ".xml");
        $results = array();
        $pending_adds = array();
        foreach ($ops as $entry) {
            $p = $entry["params"];
            if ($entry["op"] === "rule.add") {
                if (!isset($p["interface"]) || !preg_match('/^(lan|opt\d{1,2})$/', $p["interface"])) { throw new Exception("batch add: invalid interface"); }
                if (!isset($p["descr"]) || strpos($p["descr"], "WATCHKEEP:") !== 0) { throw new Exception("batch add: descr must start with WATCHKEEP:"); }
                if (!preg_match('#^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$#', $p["source"])) { throw new Exception("batch add: invalid source"); }
                if (!preg_match('#^\d{1,3}(\.\d{1,3}){3}(/\d{1,2})?$#', $p["destination"])) { throw new Exception("batch add: invalid destination"); }
                if (!isset($p["port"]) || !preg_match('/^\d{1,5}$/', $p["port"])) { throw new Exception("batch add: invalid port"); }
                $pending_adds[] = $p;
                $results[] = array("op" => "add", "descr" => $p["descr"], "ok" => true);
            } else {
                $kept = array(); $removed = 0;
                foreach ($config["filter"]["rule"] as $r) {
                    if ((string)$r["descr"] === $p["descr"]) { $removed++; continue; }
                    $kept[] = $r;
                }
                if ($removed > 0) { $config["filter"]["rule"] = $kept; }
                $results[] = array("op" => "remove", "descr" => $p["descr"], "removed" => $removed, "ok" => true);
            }
        }
        // Shim rules must evaluate BEFORE the block wall: unshift each add at
        // position 0, in reverse, so the listed order survives at the top.
        foreach (array_reverse($pending_adds) as $p) {
            $now = (string)time();
            $config["filter"]["rule"] = array_merge(array(array(
                "type" => "pass", "interface" => $p["interface"], "ipprotocol" => "inet",
                "protocol" => "tcp", "source" => array("address" => $p["source"]),
                "destination" => array("address" => $p["destination"], "port" => $p["port"]),
                "descr" => $p["descr"], "tracker" => $now,
                "created" => array("time" => $now, "username" => "watchkeep"),
                "updated" => array("time" => $now, "username" => "watchkeep"),
            )), $config["filter"]["rule"]);
        }
        write_config("WATCHKEEP shim batch: " . count($results) . " ops");
        filter_configure();
        $hashes = array();
        foreach ($results as $r) { $hashes[] = hash("sha256", $r["descr"]); }
        journal(array("event" => "shim_op", "op" => "rule.batch", "count" => count($results),
                      "descr_sha256s" => $hashes));
        out(array("ok" => true, "results" => $results));
        exit(0);
    }

    if ($op === "vlan.add") {
        $need = array("parent", "tag", "descr");
        foreach ($need as $k) {
            if (!isset($params[$k]) || !is_string($params[$k]) || strlen($params[$k]) > 96) {
                throw new Exception("missing or invalid parameter: " . $k);
            }
        }
        if (strpos($params["descr"], "WATCHKEEP:") !== 0) {
            throw new Exception("descr must start with WATCHKEEP:");
        }
        if (!preg_match('/^[a-z][a-z0-9]{0,15}$/', $params["parent"])) {
            throw new Exception("invalid parent interface");
        }
        if (!preg_match('/^\d{1,4}$/', $params["tag"])) {
            throw new Exception("invalid vlan tag");
        }
        $tag = intval($params["tag"]);
        if ($tag < 1 || $tag > 4094) {
            throw new Exception("vlan tag out of range 1..4094");
        }
        // Parent must be an assigned physical interface (no dot = not a VLAN).
        $parent_ok = false;
        foreach ($config["interfaces"] as $existing_if) {
            $device = isset($existing_if["if"]) ? (string)$existing_if["if"] : "";
            if ($device === $params["parent"] && strpos($device, ".") === false) {
                $parent_ok = true;
                break;
            }
        }
        if (!$parent_ok) {
            throw new Exception("parent is not an assigned physical interface");
        }
        $existing_vlans = isset($config["vlans"]["vlan"]) && is_array($config["vlans"]["vlan"])
            ? $config["vlans"]["vlan"] : array();
        foreach ($existing_vlans as $existing_vlan) {
            if ((string)$existing_vlan["if"] === $params["parent"]
                && intval($existing_vlan["tag"]) === $tag) {
                throw new Exception("vlan already exists on parent");
            }
        }
        // Anti-lockout invariant: the admin-SSH rule must survive every change.
        $admin_ok = false;
        foreach ($config["filter"]["rule"] as $r) {
            if ((string)$r["descr"] === "WATCHKEEP: admin ssh from trusted home") { $admin_ok = true; break; }
        }
        if (!$admin_ok) { throw new Exception("admin-ssh rule missing; refusing to mutate"); }
        require_once "/etc/inc/interfaces.inc";
        if (!function_exists("interface_configure")) {
            throw new Exception("interface_configure unavailable");
        }
        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-vlan-" . time() . ".xml");
        $vlanif = $params["parent"] . "." . $tag;
        $config["vlans"]["vlan"][] = array(
            "if" => $params["parent"],
            "tag" => (string)$tag,
            "pcp" => "",
            "descr" => $params["descr"],
            "vlanif" => $vlanif,
        );
        write_config("WATCHKEEP shim: vlan add " . $params["descr"]);
        interface_configure();
        journal(array("event" => "shim_op", "op" => "vlan.add", "descr_sha256" => hash("sha256", $params["descr"])));
        out(array("ok" => true, "added" => $params["descr"], "vlanif" => $vlanif));
        exit(0);
    }

    if ($op === "interface.add") {
        $need = array("vlanif", "descr", "ipaddr", "subnet");
        foreach ($need as $k) {
            if (!isset($params[$k]) || !is_string($params[$k]) || strlen($params[$k]) > 96) {
                throw new Exception("missing or invalid parameter: " . $k);
            }
        }
        if (strpos($params["descr"], "WATCHKEEP:") !== 0) {
            throw new Exception("descr must start with WATCHKEEP:");
        }
        if (!preg_match('/^[a-z][a-z0-9]*\.\d{1,4}$/', $params["vlanif"])) {
            throw new Exception("invalid vlanif");
        }
        if (!preg_match('#^\d{1,3}(\.\d{1,3}){3}$#', $params["ipaddr"])) {
            throw new Exception("invalid ipaddr");
        }
        if (!preg_match('/^\d{1,2}$/', $params["subnet"])) {
            throw new Exception("invalid subnet prefix");
        }
        $prefix = intval($params["subnet"]);
        if ($prefix < 8 || $prefix > 30) {
            throw new Exception("subnet prefix out of range 8..30");
        }
        $vlan_known = false;
        $existing_vlans = isset($config["vlans"]["vlan"]) && is_array($config["vlans"]["vlan"])
            ? $config["vlans"]["vlan"] : array();
        foreach ($existing_vlans as $existing_vlan) {
            if ((string)$existing_vlan["vlanif"] === $params["vlanif"]) {
                $vlan_known = true;
                break;
            }
        }
        if (!$vlan_known) {
            throw new Exception("vlanif is not a configured VLAN");
        }
        foreach ($config["interfaces"] as $existing_if) {
            if (isset($existing_if["if"]) && (string)$existing_if["if"] === $params["vlanif"]) {
                throw new Exception("vlanif is already assigned to an interface");
            }
        }
        // First free logical slot (opt1, opt2, ...).
        $opt = null;
        for ($i = 1; $i <= 99; $i++) {
            $candidate = "opt" . $i;
            if (empty($config["interfaces"][$candidate]["if"])) {
                $opt = $candidate;
                break;
            }
        }
        if ($opt === null) {
            throw new Exception("no free interface slot");
        }
        // Anti-lockout invariant: the admin-SSH rule must survive every change.
        $admin_ok = false;
        foreach ($config["filter"]["rule"] as $r) {
            if ((string)$r["descr"] === "WATCHKEEP: admin ssh from trusted home") { $admin_ok = true; break; }
        }
        if (!$admin_ok) { throw new Exception("admin-ssh rule missing; refusing to mutate"); }
        require_once "/etc/inc/interfaces.inc";
        if (!function_exists("interface_configure")) {
            throw new Exception("interface_configure unavailable");
        }
        if (!is_dir($BACKUP_DIR)) { mkdir($BACKUP_DIR, 0700, true); }
        copy("/conf/config.xml", $BACKUP_DIR . "/pre-interface-" . time() . ".xml");
        $config["interfaces"][$opt] = array(
            "enable" => "",
            "if" => $params["vlanif"],
            "descr" => $params["descr"],
            "spoofmac" => "",
            "ipaddr" => $params["ipaddr"],
            "subnet" => (string)$prefix,
            "ipaddrv6" => "",
            "subnetv6" => "",
            "gatewayv6" => "",
        );
        write_config("WATCHKEEP shim: interface add " . $params["descr"]);
        interface_configure();
        filter_configure();
        journal(array("event" => "shim_op", "op" => "interface.add", "descr_sha256" => hash("sha256", $params["descr"])));
        out(array("ok" => true, "added" => $params["descr"], "interface" => $opt));
        exit(0);
    }

    throw new Exception("op not in allowlist");
} catch (Exception $exc) {
    journal(array("event" => "shim_refused", "op" => $op, "error" => get_class($exc)));
    out(array("ok" => false, "error" => "shim refused", "hint" => substr($exc->getMessage(), 0, 200)));
    exit(2);
}
EOF_SHIM
chmod 700 "$SHIM_PATH"
echo "shim deployed"

echo "=== key authorize ==="
mkdir -p /root/.ssh
chmod 700 /root/.ssh
if grep -qF "watchkeep-pfsense-shim" /root/.ssh/authorized_keys 2>/dev/null; then
    echo "shim key already authorized"
else
    printf 'restrict,command="%s" %s\n' "$SHIM_PATH" "$SHIM_KEY" >> /root/.ssh/authorized_keys
    chmod 600 /root/.ssh/authorized_keys
    echo "shim key authorized (restrict + ForceCommand)"
fi

echo "=== smoke test: rule.list through the shim ==="
printf '{"op":"rule.list"}\n' | "$SHIM_PATH"
echo "PFSENSE_SHIM_INSTALL_DONE"
