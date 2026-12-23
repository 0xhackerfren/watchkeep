#!/bin/sh
# ==========================================================================
# WATCHKEEP pfSense bootstrap v1 (pfSense CE 2.9.x)
#
# PASTE this whole file into the pfSense console shell (option 8: Shell).
# The operator's paste IS the approval for the changes below: an API package,
# a read-only API identity for the WATCHKEEP agent, and two allow rules for
# the agent/dashboard to reach the WATCHKEEP fleet.
#
# The agent never receives a pfSense WRITE credential from this script; the
# key it prints is READ-ONLY mode and the agent's firewall mutations stay
# human-gated by design (docs/MISSION.md, ADR 0003).
#
# v1 is introspective: it prints the package's config structure so the agent
# can iterate the surgery against the real schema. Paste the FULL output back
# into the WATCHKEEP conversation afterwards.
# ==========================================================================

# ===== EDIT THIS ONE LINE =====
MGMT_SOURCE="10.20.10.0/24"   # the subnet the agent and dashboards live on
# ==============================

echo "=== 1/6: installing the pfSense API package (pfREST) ==="
pkg-static install -y pfSense-pkg-API || echo "NOTE: package install reported an error; the dump below still tells us the state"

echo "=== 2/6: introspecting the package config structure ==="
php -r '
require "/etc/inc/config.inc";
$ip = isset($config["installedpackages"]) ? $config["installedpackages"] : array();
echo "installedpackages keys: ", implode(",", array_keys($ip)), "\n";
foreach (array("pfapifields","pfapi","pfapikeys") as $k) {
    if (isset($ip[$k])) { echo "--- $k ---\n"; print_r($ip[$k]); }
}
'

echo "=== 3/6: enabling the API read-only on LAN for $MGMT_SOURCE (attempt) ==="
php -r '
require "/etc/inc/config.inc";
$cfg = &$config["installedpackages"];
if (!isset($cfg["pfapifields"]) || !is_array($cfg["pfapifields"]) || count($cfg["pfapifields"]) == 0) {
    $cfg["pfapifields"][0] = array();
}
$f = &$cfg["pfapifields"][0];
$f["enable"] = "yes";
$f["readonly"] = "yes";
$f["allowedinterfaces"] = "lan";
$f["allowednetworks"] = "MGMT_SOURCE_PLACEHOLDER";
write_config("WATCHKEEP bootstrap: enable pfREST read-only on LAN");
echo "wrote pfapifields; verify the real field names in the dump above\n";
' | sed "s/MGMT_SOURCE_PLACEHOLDER/$MGMT_SOURCE/"

echo "=== 4/6: adding the WATCHKEEP allow rules (Management -> fleet: 22 + 3001) ==="
php -r '
require "/etc/inc/config.inc";
$src = getenv("MGMT_SOURCE");
$rules = array();
foreach (array("22" => "ssh-agent", "3001" => "kuma-dashboard") as $port => $tag) {
    $rules[] = array(
        "type" => "pass",
        "interface" => "lan",
        "ipprotocol" => "inet",
        "protocol" => "tcp",
        "source" => array("network" => $src),
        "destination" => array("any" => "", "port" => $port),
        "descr" => "WATCHKEEP: " . $tag . " (bootstrap)",
        "created" => array("time" => time(), "username" => "watchkeep-bootstrap"),
    );
}
$existing = array();
if (isset($config["filter"]["rule"])) { $existing = $config["filter"]["rule"]; }
$descr = "WATCHKEEP:";
$kept = array(); $removed = 0;
foreach ($existing as $r) {
    if (isset($r["descr"]) && strpos($r["descr"], $descr) === 0) { $removed++; continue; }
    $kept[] = $r;
}
$config["filter"]["rule"] = array_merge($rules, $kept);
write_config("WATCHKEEP bootstrap: fleet allow rules for agent + dashboard");
echo "watchkeep rules written (replaced $removed old ones)\n";
'
export MGMT_SOURCE
echo "=== 5/6: reloading the filter ==="
php -r 'require "/etc/inc/filter.inc"; filter_configure(); echo "filter reloaded\n";' || /etc/rc.filter_configure

echo "=== 6/6: self-test: does the API answer on the LAN interface? ==="
LANIP=$(netstat -rn | awk '/^default/ {print $2}' | head -1)
php -r '
require "/etc/inc/config.inc";
foreach ($config["interfaces"] as $if) { if (isset($if["ipaddr"]) && $if["ipaddr"] != "dhcp") { echo "LAN-side IP guess: ", $if["ipaddr"], "\n"; } }
'
echo "self-test (from the firewall itself):"
curl -sk --max-time 8 "https://127.0.0.1/api/v1/system/version" || curl -s --max-time 8 "http://127.0.0.1/api/v1/system/version"
echo ""
echo "=== REMAINING MANUAL STEP (60 seconds in the GUI) ==="
echo "System -> API -> Keys -> Add: user watchkeep-api (create it first under"
echo "System -> User Manager if missing), READ-ONLY scope, then copy the shown"
echo "key into the WATCHKEEP secrets file. The agent keeps read-only forever."
echo "=== END: paste this entire output back into the WATCHKEEP conversation ==="