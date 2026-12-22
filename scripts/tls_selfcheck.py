"""Verify a CA PEM + endpoint pairing exactly as WATCHKEEP adapters will.

Performs a real TLS handshake with full chain, hostname and protocol
verification against the given CA file, then issues one unauthenticated GET
to observe the HTTP status. Verification is never disabled and no credentials
are sent. Operator tool only; complements scripts/capture_tls_cert.py.
"""
from __future__ import annotations

import argparse
import socket
import ssl
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from watchkeep.proxmox_readonly import tls_context  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="TLS trust self-check for a WATCHKEEP source")
    parser.add_argument("--url", required=True, help="Full HTTPS origin, e.g. https://192.168.10.10:8006")
    parser.add_argument("--ca", required=True, help="Trusted CA/leaf PEM path")
    parser.add_argument("--path", default="/", help="Path for the unauthenticated GET")
    args = parser.parse_args()

    parsed = urlsplit(args.url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise SystemExit("FAIL: URL must be an HTTPS origin")
    host, port = parsed.hostname, parsed.port or 443

    context = tls_context(args.ca)
    try:
        with socket.create_connection((host, port), timeout=5) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                cert = tls.getpeercert()
                san = ", ".join(f"{k}:{v}" for k, v in cert.get("subjectAltName", ()))
                print(f"handshake: OK ({tls.version()}); SAN: {san}")
    except ssl.SSLCertVerificationError as exc:
        print(f"FAIL: certificate verification error: {exc.verify_message}")
        print("hint: capture the cert with capture_tls_cert.py and check whether")
        print("the endpoint address (IP or DNS name) appears in the SAN above.")
        return 1
    except OSError as exc:
        print(f"FAIL: connection error class {type(exc).__name__}")
        return 1

    request = Request(args.url.rstrip("/") + args.path,
                      headers={"Accept": "application/json"}, method="GET")
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    try:
        with opener.open(request, timeout=5) as response:
            print(f"GET {args.path}: HTTP {response.status} (unexpected without credentials)")
    except HTTPError as exc:
        print(f"GET {args.path}: HTTP {exc.code} (expected without credentials; TLS verified)")
    except OSError as exc:
        print(f"FAIL: request error class {type(exc).__name__}")
        return 1
    print("PASS: chain, hostname and protocol verification succeeded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())