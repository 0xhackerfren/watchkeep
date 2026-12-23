#!/bin/bash
# Frigate NVR bootstrap: Docker, Frigate stable, and the NAS recordings mount.
# Runs inside the NVR VM. Camera blocks are added later from operator-supplied
# Tapo credentials. Uses plain docker run: Debian 12 has no compose plugin in
# its own repos. Idempotent.
set -eu
export DEBIAN_FRONTEND=noninteractive

apt-get update -qq
apt-get install -y -qq docker.io nfs-common avahi-daemon

# Mount the NAS recordings export. The NAS address is a site value and is
# never baked in: pass WATCHKEEP_NAS_ADDR (example: 192.168.10.120).
: "${WATCHKEEP_NAS_ADDR:?set WATCHKEEP_NAS_ADDR to the NAS address for the recordings NFS export}"

mkdir -p /srv/frigate /opt/frigate/config
if ! mountpoint -q /srv/frigate; then
    mount -t nfs "$WATCHKEEP_NAS_ADDR":/srv/watchkeep/export /srv/frigate
fi
if ! grep -q "watchkeep/export" /etc/fstab; then
    printf '%s:/srv/watchkeep/export /srv/frigate nfs defaults,nofail,_netdev 0 0\n' "$WATCHKEEP_NAS_ADDR" >> /etc/fstab
fi
touch /srv/frigate/.write-test && rm -f /srv/frigate/.write-test

if [ ! -f /opt/frigate/config/config.yml ]; then
    cat > /opt/frigate/config/config.yml <<'EOF'
mqtt: {enabled: false}

record:
  enabled: true
  retain:
    mode: motion
    days: 7

snapshots:
  enabled: false

cameras: {}
EOF
fi

if ! docker ps --format '{{.Names}}' | grep -qx frigate; then
    docker run -d --name frigate --restart unless-stopped --shm-size=512m \
        -v /opt/frigate/config:/config \
        -v /srv/frigate:/media/frigate \
        -v /etc/localtime:/etc/localtime:ro \
        --tmpfs /tmp/cache:size=1000000000 \
        -p 8971:8971 -p 5000:5000 \
        ghcr.io/blakeblackshear/frigate:stable
fi
sleep 8
docker ps --format '{{.Names}} {{.Status}}' | grep frigate || true
touch /root/.frigate_done
echo "FRIGATE_BOOTSTRAP_DONE"
