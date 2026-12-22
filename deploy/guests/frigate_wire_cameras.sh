#!/bin/bash
# Wire cameras into Frigate using env credentials and a host list.
#
# Required environment:
#   FRIGATE_CAMERA_USER / FRIGATE_CAMERA_PASSWORD  RTSP credentials
#   FRIGATE_CAMERA_HOSTS  space-separated camera addresses
#                         (example: "192.168.10.101 192.168.10.102 192.168.10.103")
# Optional environment:
#   FRIGATE_CAMERA_NAMES  space-separated camera names matching the hosts
#                         order (default: camera_1 camera_2 ...)
#
# The script generates one Frigate camera block per host: stream1 records,
# stream2 detects. Re-run it any time the camera list changes.
set -eu

if [ ! -f /opt/frigate/.env ]; then
    echo "ERROR: /opt/frigate/.env missing"
    exit 1
fi

: "${FRIGATE_CAMERA_USER:?set FRIGATE_CAMERA_USER}"
: "${FRIGATE_CAMERA_PASSWORD:?set FRIGATE_CAMERA_PASSWORD}"
: "${FRIGATE_CAMERA_HOSTS:?set FRIGATE_CAMERA_HOSTS to a space-separated camera address list}"
read -r -a HOSTS <<< "$FRIGATE_CAMERA_HOSTS"
if [ "${#HOSTS[@]}" -eq 0 ]; then
    echo "ERROR: FRIGATE_CAMERA_HOSTS is empty"
    exit 1
fi
if [ -n "${FRIGATE_CAMERA_NAMES:-}" ]; then
    read -r -a NAMES <<< "$FRIGATE_CAMERA_NAMES"
else
    NAMES=()
    for i in "${!HOSTS[@]}"; do
        NAMES+=("camera_$((i + 1))")
    done
fi
if [ "${#NAMES[@]}" -ne "${#HOSTS[@]}" ]; then
    echo "ERROR: FRIGATE_CAMERA_NAMES count must match FRIGATE_CAMERA_HOSTS"
    exit 1
fi

{
    cat <<'EOF'
mqtt: {enabled: false}

record:
  enabled: true
  retain:
    mode: motion
    days: 7

snapshots:
  enabled: false

cameras:
EOF
    for i in "${!HOSTS[@]}"; do
        host="${HOSTS[$i]}"
        name="${NAMES[$i]}"
        cat <<EOF
  ${name}:
    enabled: true
    ffmpeg:
      inputs:
        - path: rtsp://{FRIGATE_CAMERA_USER}:{FRIGATE_CAMERA_PASSWORD}@${host}:554/stream1
          roles: [record]
        - path: rtsp://{FRIGATE_CAMERA_USER}:{FRIGATE_CAMERA_PASSWORD}@${host}:554/stream2
          roles: [detect]
    detect:
      enabled: true
      fps: 5
EOF
    done
} > /opt/frigate/config/config.yml

cd /opt/frigate
docker restart frigate
sleep 15
docker logs frigate --tail 40 2>&1 | grep -iE "camera|error|failed|Recorder" | tail -14 || true
echo "CAMERA_WIRING_DONE"
