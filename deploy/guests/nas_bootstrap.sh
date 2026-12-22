#!/bin/bash
# NAS VM bootstrap: Samba shares + NFS export for the Frigate recording target.
# Runs inside the NAS VM via the qemu guest agent, through the WATCHKEEP shim.
# Generates its own Samba credential into /root/.smb_creds (mode 600); the
# operator pulls that into gitignored secrets/nas.env. Idempotent.
set -eu
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y -qq samba nfs-kernel-server

mkdir -p /srv/watchkeep/shares /srv/watchkeep/recordings /srv/watchkeep/export
chmod 0775 /srv/watchkeep/shares

if ! id -u watchkeep >/dev/null 2>&1; then
    useradd -M -s /usr/sbin/nologin watchkeep
fi

cat > /etc/samba/smb.conf <<'EOF'
[global]
   server role = standalone server
   map to guest = never
   log level = 0

[watchkeep]
   path = /srv/watchkeep/shares
   browseable = yes
   read only = no
   valid users = watchkeep
   force user = root
   create mask = 0664
   directory mask = 0775
EOF

if [ ! -f /root/.smb_creds ]; then
    PW=$(python3 -c "import secrets; print(secrets.token_urlsafe(18))")
    printf 'NAS_SMB_USER=watchkeep\nNAS_SMB_PASSWORD=%s\n' "$PW" > /root/.smb_creds
    chmod 600 /root/.smb_creds
    printf '%s\n%s\n' "$PW" "$PW" | smbpasswd -a -s watchkeep >/dev/null
fi

# The recording export is served to the approved client subnet only; Frigate
# mounts it. The subnet is a site value and is never baked in: pass
# WATCHKEEP_NAS_EXPORT_CIDR (example: 10.20.40.0/24).
: "${WATCHKEEP_NAS_EXPORT_CIDR:?set WATCHKEEP_NAS_EXPORT_CIDR to the client subnet allowed on the export (example: 10.20.40.0/24)}"

cat > /etc/exports <<EOF
/srv/watchkeep/export ${WATCHKEEP_NAS_EXPORT_CIDR}(rw,sync,no_subtree_check,no_root_squash)
EOF
exportfs -ra

systemctl enable --now smbd >/dev/null 2>&1 || systemctl enable --now smbd
systemctl enable --now nfs-kernel-server >/dev/null 2>&1 || systemctl enable --now nfs-kernel-server

echo "NAS_BOOTSTRAP_DONE"
ss -tlnp | grep -E ':445|:2049' || true
df -h /srv/watchkeep | tail -1
