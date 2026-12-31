"""Offline Samba plan and operator-run acceptance probe. No management credentials."""
import argparse
import hashlib
import ipaddress
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import stat
import time


def layout_for(root):
    if (not re.fullmatch(r"/(?:srv|mnt)/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", root)
            or root == "/srv/watchkeep" or root.startswith(("/srv/watchkeep/shares", "/srv/watchkeep/export",
                                "/srv/watchkeep/recordings"))):
        raise ValueError("use a dedicated data directory outside existing exports")
    layout = {
        ".": "root:root 0711", "inbox": "printdrop:printindex 2750",
        "originals": "printindex:printdrop 2750", "library": "printindex:printindex 0711",
        "library/personal": "printindex:printindex 0700",
        "library/commercial-review": "printindex:printindex 0700",
        "library/approved": "printindex:printread 2750",
        "renders": "printindex:printindex 0700", "profiles": "printindex:printindex 0700",
        "profiles/creator-5-pro": "printindex:printindex 0700",
        "gcode": "printindex:printindex 0700", "archive": "printindex:printindex 0700",
    }
    return dict(root=root, layout=layout)


def plan(root, networks):
    layout = layout_for(root)["layout"]
    private = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    nets = sorted(set(ipaddress.IPv4Network(n) for n in networks))
    if not nets or any(not any(n.subnet_of(p) for p in private) for n in nets):
        raise ValueError("explicit private client networks required")
    allow = " ".join(map(str, nets))
    sections = []
    for name, folder, user, writable in [
        ("PrintInbox", "inbox", "printdrop", True),
        ("PrintOriginals", "originals", "printdrop", False),
        ("PrintCatalog", "library/approved", "printread", False),
    ]:
        sections.append(f"""[{name}]
    path = {root}/{folder}
    valid users = {user}
    hosts allow = {allow}
    hosts deny = ALL
    guest ok = no
    browseable = no
    smb encrypt = required
    follow symlinks = no
    wide links = no
    read only = {'no' if writable else 'yes'}
    create mask = 0640
    force create mode = 0640
    directory mask = 0750
    force directory mode = 0750
""")
    result = dict(root=root, layout=layout, samba="\n".join(sections))
    result["plan_sha256"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def inspect_layout(result):
    import grp
    import pwd
    root = Path(result["root"])
    if root.resolve(strict=True) != root or not root.is_mount():
        raise ValueError("dedicated physical mount path required")
    users = [pwd.getpwnam(name) for name in ("printdrop", "printindex", "printread")]
    if len({user.pw_uid for user in users}) != 3:
        raise ValueError("share principals must have distinct UIDs")
    for user in users:
        groups = set(os.getgrouplist(user.pw_name, user.pw_gid))
        if (user.pw_uid == 0 or user.pw_gid == 0 or groups != {user.pw_gid}
                or user.pw_gid != grp.getgrnam(user.pw_name).gr_gid):
            raise ValueError("dedicated non-root accounts and private primary groups required")
    if len({user.pw_gid for user in users}) != 3:
        raise ValueError("share principals must have distinct groups")
    for folder, spec in result["layout"].items():
        path = root / folder
        info = path.lstat()
        owner, mode = spec.split()
        user, group = owner.split(":")
        if (not stat.S_ISDIR(info.st_mode) or info.st_dev != root.stat().st_dev
                or info.st_uid != pwd.getpwnam(user).pw_uid
                or info.st_gid != grp.getgrnam(group).gr_gid
                or stat.S_IMODE(info.st_mode) != int(mode, 8)):
            raise ValueError("unexpected directory, owner, group or mode: " + folder)
    usage = shutil.disk_usage(root)
    return dict(layout_verified=True, free_bytes=usage.free, total_bytes=usage.total,
                smb="unverified", recovery="unverified")



def assess_scan(record, now, free, total, max_age=1200):
    """Only the local indexing signal. Never infer backups or remote reachability."""
    if (not isinstance(record, dict) or set(record) != {"version","timestamp","status","errors"}
            or type(record["version"]) is not int or record["version"] != 1
            or type(record["timestamp"]) is not int or type(record["errors"]) is not int
            or record["errors"] < 0 or record["status"] not in ("running", "ok", "failed")
            or total <= 0 or free < 0 or free > total):
        return "unknown"
    age = now - record["timestamp"]
    if age < -60:
        return "unknown"
    if free < 2 * 1024**3 + 512 * 1024**2 or free * 5 < total:
        return "low_space"
    if age > max_age:
        return "stale"
    if record["errors"] or record["status"] == "failed":
        return "failed"
    return record["status"]


def health(root):
    result = dict(scan="unknown", layout_verified=False, smb="unverified", recovery="unverified")
    try:
        layout = inspect_layout(layout_for(str(root)))
        result.update(layout)
        path = root / "library/personal/scan-health.json"
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 or info.st_nlink != 1:
            return result
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            if not os.path.samestat(info, os.fstat(fd)):
                return result
            raw = f.read(1025)
        if len(raw) <= 1024:
            result["scan"] = assess_scan(json.loads(raw), int(time.time()),
                                         layout["free_bytes"], layout["total_bytes"])
    except (OSError, ValueError, KeyError, RecursionError):
        pass
    return result


def probe(directory, keep=False):
    if not directory.is_dir():
        raise ValueError("mounted inbox directory required")
    data = secrets.token_bytes(65536)
    token = secrets.token_hex(16)
    tmp = directory / (token + ".part")
    final = directory / (token + ".probe")
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.rename(final)
    result = verify(final, hashlib.sha256(data).hexdigest())
    if not keep:
        final.unlink()
    return result


def verify(path, expected):
    if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size != 65536:
        raise ValueError("wrong probe file")
    with path.open("rb") as f:
        digest = hashlib.sha256(f.read(65537)).hexdigest()
    if digest != expected:
        raise ValueError("checksum mismatch")
    return dict(file=path.name, sha256=digest, free_bytes=shutil.disk_usage(path.parent).free,
                content_verified=True, transport="unverified", off_host_backup="unverified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(required=True, dest="action")
    p = sub.add_parser("plan")
    p.add_argument("root")
    p.add_argument("networks", nargs="+")
    p.add_argument("--inspect", action="store_true")
    p = sub.add_parser("health")
    p.add_argument("root", type=Path)
    p = sub.add_parser("probe")
    p.add_argument("directory", type=Path)
    p.add_argument("--keep", action="store_true")
    p = sub.add_parser("verify")
    p.add_argument("path", type=Path)
    p.add_argument("digest")
    args = parser.parse_args()
    if args.action == "plan":
        result = plan(args.root, args.networks)
        if args.inspect:
            result = inspect_layout(result)
    elif args.action == "health":
        result = health(args.root)
    elif args.action == "probe":
        result = probe(args.directory, args.keep)
    else:
        result = verify(args.path, args.digest)
    print(json.dumps(result, indent=2))
    if args.action == "health" and result["scan"] != "ok":
        raise SystemExit(1)
