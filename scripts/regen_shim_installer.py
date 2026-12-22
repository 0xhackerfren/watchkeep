"""Regenerate shim sources embedded in their installers.

Each installer carries a copy of its shim in an EOF_SHIM heredoc
(deploy/host/watchkeep_shim_install.sh, deploy/pfsense/
watchkeep_pfsense_shim_install.sh). This script replaces each embedded
copy with the canonical shim source so the two never drift. Run after
editing either shim.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAIRS = (
    (ROOT / "deploy" / "host" / "watchkeep_shim.py",
     ROOT / "deploy" / "host" / "watchkeep_shim_install.sh"),
    (ROOT / "deploy" / "pfsense" / "watchkeep_pfsense_shim.php",
     ROOT / "deploy" / "pfsense" / "watchkeep_pfsense_shim_install.sh"),
)
START = "<<'EOF_SHIM'"
END = "EOF_SHIM"


def regen(shim: Path, installer: Path) -> int:
    canonical = shim.read_text(encoding="utf-8")
    if END in canonical.splitlines():
        raise SystemExit(f"{shim.name} contains the EOF_SHIM marker line; aborting")
    lines = installer.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.endswith(START))
    end = next(i for i, line in enumerate(lines) if i > start and line == END)
    embedded = canonical.rstrip("\n").splitlines()
    new_lines = lines[:start + 1] + embedded + lines[end:]
    installer.write_text("\n".join(new_lines) + "\n", encoding="utf-8", newline="\n")
    print(f"regenerated {installer.name}: embedded {len(embedded)} shim lines")
    return len(embedded)


def main() -> int:
    for shim, installer in PAIRS:
        regen(shim, installer)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
