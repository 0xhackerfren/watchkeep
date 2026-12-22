#!/bin/sh
# ==========================================================================
# WATCHKEEP pfSense SETUP MODE (paste on the pfSense console, option 8: Shell)
#
# Elevated bootstrap window: this adds the fleet allow-rules, enables SSH,
# and installs the agent's setup key. The operator's paste IS the recorded
# approval for all of it. At the end of setup the agent runs the LOCKDOWN
# step itself: it removes this key and turns SSH back off, leaving only the
# restricted API mode. Journals record the window.
# ==========================================================================

MGMT_SOURCE="10.20.10.0/24"
PUBKEY="REPLACE_WITH_YOUR_SETUP_MODE_SSH_PUBLIC_KEY watchkeep-setup-mode"

echo "=== 0/4: resolve the pfSense interface that owns the management source ==="
export MGMT_SOURCE
MGMT_IF=$(php -r '
require "/etc/inc/config.inc";
$parts = explode("/", getenv("MGMT_SOURCE"));
$base = ip2long($parts[0]); $mask = -1 << (32 - (int)$parts[1]);
foreach ($config["interfaces"] as $name => $iface) {
    if (!isset($iface["ipaddr"]) || !filter_var($iface["ipaddr"], FILTER_VALIDATE_IP)) { continue; }
    if ((ip2long($iface["ipaddr"]) & $mask) == ($base & $mask)) { echo $name; exit(0); }
}
exit(1);
') || { echo "FAILED: no pfSense interface owns $MGMT_SOURCE; refusing to write rules"; exit 1; }
echo "management interface: $MGMT_IF"
export MGMT_IF

echo "=== 1/4: fleet allow rules (idempotent by WATCHKEEP: prefix) ==="
php -r '
require "/etc/inc/config.inc";
$src = getenv("MGMT_SOURCE");
$iface = getenv("MGMT_IF");
$rules = array();
foreach (array("22" => "ssh-setup-agent", "3001" => "kuma-dashboard") as $port => $tag) {
    $rules[] = array(
        "type" => "pass",
        "interface" => $iface,
        "ipprotocol" => "inet",
        "protocol" => "tcp",
        "source" => array("network" => $src),
        "destination" => array("any" => "", "port" => $port),
        "descr" => "WATCHKEEP: " . $tag,
        "created" => array("time" => time(), "username" => "watchkeep-setup-mode"),
    );
}
$existing = array();
if (isset($config["filter"]["rule"])) { $existing = $config["filter"]["rule"]; }
$kept = array(); $replaced = 0;
foreach ($existing as $r) {
    if (isset($r["descr"]) && strpos($r["descr"], "WATCHKEEP:") === 0) { $replaced++; continue; }
    $kept[] = $r;
}
$config["filter"]["rule"] = array_merge($rules, $kept);
write_config("WATCHKEEP setup mode: fleet allow rules for agent and dashboard");
echo "rules written; replaced $replaced prior WATCHKEEP rules\n";
'

echo "=== 2/4: enabling SSH for the setup window ==="
php -r '
require "/etc/inc/config.inc";
if (!isset($config["system"]["ssh"]) || !is_array($config["system"]["ssh"])) { $config["system"]["ssh"] = array(); }
$config["system"]["ssh"]["enable"] = "enabled";
if (!isset($config["system"]["ssh"]["port"]) || $config["system"]["ssh"]["port"] == "") { $config["system"]["ssh"]["port"] = "22"; }
write_config("WATCHKEEP setup mode: enable sshd");
echo "sshd enabled in config\n";
'
php -r 'require "/etc/inc/config.inc"; require "/etc/inc/services.inc"; if (function_exists("services_sshd_configure")) { services_sshd_configure(); echo "sshd configured via services.inc\n"; } else { echo "services_sshd_configure not found\n"; }' || echo "sshd configure call failed"
if sockstat -4 -l 2>/dev/null | grep -q ":22 "; then echo "sshd already listening"; else /etc/rc.d/sshd onestart 2>/dev/null || service sshd onestart 2>/dev/null || echo "could not start sshd automatically"; fi

echo "=== 3/4: installing the setup-mode key for the admin (uid 0) ==="
mkdir -p /root/.ssh
touch /root/.ssh/authorized_keys
grep -qF "$PUBKEY" /root/.ssh/authorized_keys || echo "$PUBKEY" >> /root/.ssh/authorized_keys
chmod 700 /root/.ssh; chmod 600 /root/.ssh/authorized_keys
echo "key installed for root"

echo "=== 4/4: reloading the filter and printing state ==="
php -r 'require "/etc/inc/filter.inc"; filter_configure(); echo "filter reloaded\n";' || /etc/rc.filter_configure
echo "--- sshd listening? ---"
sockstat -4 -l | grep -E ":22 " | head -3
echo "--- WATCHKEEP rules in the live config ---"
php -r 'require "/etc/inc/config.inc"; foreach ($config["filter"]["rule"] as $r) { if (strpos($r["descr"], "WATCHKEEP:") === 0) { echo $r["descr"], " | src ", $r["source"]["network"], " | port ", $r["destination"]["port"], "\n"; } }'
echo "=== SETUP MODE ARMED. The agent takes over via SSH now. ==="