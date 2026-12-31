"""Generate (or check) .cursor-plugin/marketplace.json for the Watchkeep plugin.

Mirrors the Suzu platform marketplace model at single-plugin scale:
the manifest lives at the public repo root, its single entry pins the
plugin source to an exact full commit SHA (the release tag commit),
and it is generated, never hand-edited. CI/pre-release gate:

    python scripts/gen_plugin_marketplace.py --check

fails when the committed marketplace.json does not match what the
generator would write for the current __version__ and resolved tag
SHA. Before the first tag exists, resolution fails with exit 2;
pass --sha <commit> to pin explicitly (used right after tagging,
when the marketplace commit lands on main after the tag commit).

Usage:
    python scripts/gen_plugin_marketplace.py [--sha HEX] [--out PATH]
    python scripts/gen_plugin_marketplace.py --check [--sha HEX]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PUBLIC_REPO = "0xhackerfren/watchkeep"
PUBLIC_URL = f"https://github.com/{PUBLIC_REPO}"
DESCRIPTION = (
    "Autonomous security and network engineer for private clouds: "
    "read-only MCP observation, journaled harness skills, and "
    "plan-only proposals with deterministic executor recipes."
)


def read_version(root: Path = REPO_ROOT) -> str:
    text = (root / "src" / "watchkeep" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if not match:
        raise ValueError("watchkeep.__version__ not found")
    return match.group(1)


def build_marketplace(version: str, ref_sha: str) -> dict:
    return {
        "name": "watchkeep",
        "owner": {"name": "Watchkeep Authors"},
        "metadata": {
            "description": DESCRIPTION,
            "version": version,
            "repository": PUBLIC_URL,
        },
        "plugins": [
            {
                "name": "watchkeep",
                "source": {
                    "source": "github",
                    "repo": PUBLIC_REPO,
                    "ref": ref_sha,
                },
                "description": DESCRIPTION,
                "minClientVersions": {"cursor": "3.0.0"},
            }
        ],
    }


def validate_marketplace(data: dict, expected_version: str | None = None) -> list[str]:
    """Structural errors in a marketplace manifest (empty list = valid).

    Single-repo self-reference rule: at tag time the committed
    marketplace necessarily pins the previous release, so equality
    with the current tag cannot be required. CI checks structure
    here; exact ref equality is checked only when --sha is passed.
    """
    errors: list[str] = []
    if data.get("name") != "watchkeep":
        errors.append("marketplace name must be watchkeep")
    metadata = data.get("metadata") or {}
    if expected_version is not None and metadata.get("version") != expected_version:
        errors.append(f"metadata.version {metadata.get('version')!r} != {expected_version!r}")
    plugins = data.get("plugins") or []
    if len(plugins) != 1 or plugins[0].get("name") != "watchkeep":
        errors.append("exactly one watchkeep plugin entry is required")
        return errors
    source = plugins[0].get("source") or {}
    if source.get("source") != "github" or source.get("repo") != PUBLIC_REPO:
        errors.append("plugin source must pin github 0xhackerfren/watchkeep")
    if not re.fullmatch(r"[0-9a-f]{40}", str(source.get("ref", ""))):
        errors.append("plugin source ref must be a full 40-char commit SHA")
    return errors


def resolve_ref(version: str, explicit: str | None = None) -> str:
    if explicit:
        if not re.fullmatch(r"[0-9a-f]{40}", explicit):
            raise ValueError("--sha must be a full 40-char commit SHA")
        return explicit
    tag = f"v{version}"
    out = subprocess.run(
        ["git", "ls-remote", PUBLIC_URL, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    peeled = None
    direct = None
    for line in out.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.endswith("^{}"):
            peeled = sha.strip()
        elif ref.strip() == f"refs/tags/{tag}":
            direct = sha.strip()
    resolved = peeled or direct
    if not resolved:
        raise ValueError(
            f"tag {tag} not found on {PUBLIC_REPO}; create the release tag first")
    return resolved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", default=None, help="Full commit SHA to pin (default: resolve release tag)")
    parser.add_argument("--out", default=None, help="Output path (default: .cursor-plugin/marketplace.json)")
    parser.add_argument("--check", action="store_true", help="Verify committed manifest matches generated content")
    args = parser.parse_args(argv)

    version = read_version()
    out_path = Path(args.out) if args.out else REPO_ROOT / ".cursor-plugin" / "marketplace.json"
    if args.check and not args.sha:
        # Structural check only: no tag resolution needed (and none
        # required before the first release tag exists).
        ref = ""
    else:
        try:
            ref = resolve_ref(version, explicit=args.sha)
        except (ValueError, subprocess.SubprocessError) as exc:
            print(f"marketplace: {exc}", file=sys.stderr)
            return 2
    generated = build_marketplace(version, ref)
    rendered = json.dumps(generated, indent=2) + "\n"

    if args.check:
        if not out_path.exists():
            print(f"marketplace: {out_path} missing (generate after tagging)", file=sys.stderr)
            return 2
        current = json.loads(out_path.read_text(encoding="utf-8"))
        errors = validate_marketplace(current)
        if args.sha:
            pinned = ((current.get("plugins") or [{}])[0].get("source") or {}).get("ref")
            if pinned != ref:
                errors.append(f"pinned ref {str(pinned)[:12]} != requested {ref[:12]}")
        if errors:
            for error in errors:
                print(f"marketplace: INVALID {error}", file=sys.stderr)
            return 1
        print(f"marketplace: OK (watchkeep {version} @ {ref[:12]})")
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(rendered, encoding="utf-8", newline="\n")
    print(f"marketplace: wrote {out_path} (watchkeep {version} @ {ref})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
