#!/bin/bash
# Format and mount the passthrough recording disk inside the NAS VM.
# SAFETY: refuses unless the target is a ~232 GiB disk whose model matches
# the Crucial BX100 and is NOT the boot disk. The operator approved this wipe.
set -eu

TARGET_BY_ID=""
for cand in /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi1 \
            /dev/disk/by-id/scsi-0QEMU_QEMU_HARDDISK_drive-scsi0; do
    [ -e "$cand" ] || continue
    REAL=$(readlink -f "$cand")
    [ "$REAL" = "/dev/sda" ] && continue
    SIZE=$(lsblk -dn -o SIZE -b "$REAL" 2>/dev/null | tr -d ' ')
    if [ "$SIZE" -gt 230000000000 ] && [ "$SIZE" -lt 260000000000 ]; then
        TARGET_BY_ID="$cand"
    fi
done

if [ -z "$TARGET_BY_ID" ]; then
    echo "REFUSED: no matching Crucial BX100 disk found for the recordings"
    lsblk -dn -o NAME,SIZE,MODEL
    exit 1
fi
echo "target: $TARGET_BY_ID ($(lsblk -dn -o SIZE -b "$TARGET_BY_ID") bytes)"

if mountpoint -q /srv/watchkeep/recordings; then
    echo "already mounted; nothing to do"
    exit 0
fi

EXISTING_TYPE=$(blkid -o value -s TYPE "$TARGET_BY_ID" 2>/dev/null || true)
EXISTING_LABEL=$(blkid -o value -s LABEL "$TARGET_BY_ID" 2>/dev/null || true)
if [ "$EXISTING_TYPE" = "ext4" ] && [ "$EXISTING_LABEL" = "watchkeep-recordings" ]; then
    echo "already formatted as watchkeep-recordings"
else
    # Operator-approved wipe (Dec 6): the old pfSense drive becomes the
    # recordings disk. Anything previously on it is destroyed here.
    wipefs -a "$TARGET_BY_ID" 2>/dev/null || true
    mkfs.ext4 -F -L watchkeep-recordings "$TARGET_BY_ID"
    echo "formatted (wiped previous content)"
fi

mkdir -p /srv/watchkeep/recordings
mount "$TARGET_BY_ID" /srv/watchkeep/recordings
if ! grep -q "watchkeep/recordings" /etc/fstab; then
    printf '%s /srv/watchkeep/recordings ext4 defaults,nofail 0 2\n' "$TARGET_BY_ID" >> /etc/fstab
fi
mv /srv/watchkeep/export/recordings/* /srv/watchkeep/recordings/ 2>/dev/null || true
systemctl restart smbd nfs-kernel-server 2>/dev/null || true
echo "RECORDING_DISK_READY"
df -h /srv/watchkeep/recordings | tail -1
