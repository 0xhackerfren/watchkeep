"""Operator TLS bootstrap: capture a management endpoint's presented certificate.

Trust-on-first-use helper for self-signed management endpoints when no internal
CA exists yet. Fetches the leaf certificate over TLS, prints its SHA-256
fingerprint for out-of-band verification against the browser certificate view,
and writes the PEM to a protected local path for WATCHKEEP_*_CA_FILE.

This script is an operator tool only; WATCHKEEP adapters always verify TLS and
never disable verification. Run it manually:
    python scripts/capture_tls_cert.py --host pve.lan --port 8006 --out secrets/proxmox-ca.pem
Then verify the printed fingerprint in the service's web UI before first use.
"""
from __future__ import annotations

import argparse
import hashlib
import socket
import ssl
import sys
from pathlib import Path


def fetch_leaf(host: str, port: int) -> tuple[str, str]:
    """Connect, capture the presented leaf certificate PEM. Capture only."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Capture-only bootstrap: the fingerprint printed below is what the
    # operator verifies out-of-band. Runtime adapters never run like this.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=10) as sock:
        with context.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
            tls_version = tls.version() or "unknown"
    if not der:
        raise ValueError("No certificate presented")
    pem = ssl.DER_cert_to_PEM_cert(der)
    return pem, tls_version


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture a TLS leaf certificate for TOFU trust")
    parser.add_argument("--host", required=True, help="Management endpoint hostname or IP")
    parser.add_argument("--port", type=int, required=True, help="Management TLS port (e.g. 443 or 8006)")
    parser.add_argument("--out", required=True, help="Output PEM path, e.g. secrets/proxmox-ca.pem")
    args = parser.parse_args()

    pem, tls_version = fetch_leaf(args.host, args.port)
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    colonized = ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(pem, encoding="ascii")
    try:
        out.chmod(0o600)
    except OSError:
        pass

    print(f"tls_version: {tls_version}")
    print(f"subject_alt_verification: verify the endpoint hostname is in the certificate SAN")
    print(f"sha256_fingerprint: {colonized}")
    print(f"saved: {out}")
    print("VERIFY out-of-band: open the service web UI, view the certificate,")
    print("compare the SHA-256 fingerprint above, and only then set the CA_FILE env var.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())