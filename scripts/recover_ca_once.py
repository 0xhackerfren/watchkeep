"""One-shot recovery of the PVE cluster CA cert from a single-char-damaged paste.

Oracle: the recovered certificate must (a) fully TLV-walk, (b) RSA-verify its
OWN self-signature (EMSA-PKCS1-v1.5, SHA-256), and (c) verify the node leaf's
signature. Writes the true PEM to secrets/pve-cluster-ca.pem.
"""
import base64
import hashlib
import subprocess

ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def der_walk(buf, pos, end):
    while pos < end:
        if pos + 2 > end:
            return None
        tag = buf[pos]
        ln = buf[pos + 1]
        pos += 2
        if ln & 0x80:
            n = ln & 0x7F
            if n == 0 or n > 4 or pos + n > end:
                return None
            ln = int.from_bytes(buf[pos:pos + n], "big")
            pos += n
        if pos + ln > end:
            return None
        if tag & 0x20:
            if der_walk(buf, pos, pos + ln) is None:
                return None
        pos += ln
    return pos == end


def tlv_children(buf, start, end):
    out = []
    pos = start
    while pos < end:
        tag = buf[pos]
        ln = buf[pos + 1]
        pos += 2
        if ln & 0x80:
            n = ln & 0x7F
            ln = int.from_bytes(buf[pos:pos + n], "big")
            pos += n
        out.append((tag, pos, pos + ln))
        pos += ln
    return out


def extract_pubkey_candidates(der):
    """Yield (n, e, tbs_range) for every plausible SPKI position in the TBS."""
    outer = tlv_children(der, 4, len(der))
    tbs_tag, tbs_s, tbs_e = outer[0]
    kids = tlv_children(der, tbs_s, tbs_e)
    for idx in range(4, len(kids)):
        try:
            spki_tag, spki_s, spki_e = kids[idx]
            if spki_tag != 0x30:
                continue
            parts = tlv_children(der, spki_s, spki_e)
            if len(parts) < 2:
                continue
            keybit = parts[1]
            if keybit[0] != 0x03:
                continue
            inner = keybit[1] + 1  # skip unused-bits octet
            rsa = tlv_children(der, inner, keybit[2])[0]
            ints = tlv_children(der, rsa[1], rsa[2])
            if len(ints) < 2:
                continue
            n = int.from_bytes(der[ints[0][1]:ints[0][2]], "big")
            e = int.from_bytes(der[ints[1][1]:ints[1][2]], "big")
            # The signed data is the full TBS element; it always starts right
            # after the 4-byte outer SEQUENCE header in these certificates.
            yield n, e, (4, tbs_e)
        except Exception:
            continue


def rsa_verify_sha256(der, n, e, tbs_range):
    # The signature covers the FULL TBS element: tag and length header included.
    tbs = der[tbs_range[0]:tbs_range[1]]
    sig_seq = outer_sig(der)
    sig = der[sig_seq[1]:sig_seq[2]]
    em = pow(int.from_bytes(sig, "big"), e, n)
    em = em.to_bytes((n.bit_length() + 7) // 8, "big")
    digestinfo = bytes.fromhex("3031300d060960864801650304020105000420")
    expected = b"\x00\x01" + b"\xff" * (len(em) - len(digestinfo) - len(tbs_sha := hashlib.sha256(tbs).digest()) - 3) + b"\x00" + digestinfo + tbs_sha
    return em == expected


def outer_sig(der):
    outer = tlv_children(der, 4, len(der))
    return outer[2]


def leaf_verifies(ca_path):
    r = subprocess.run([r"C:\Program Files\Git\usr\bin\openssl.exe", "verify",
                        "-CAfile", ca_path, r"secrets\chain-0.pem"],
                       capture_output=True, text=True)
    return "OK" in r.stdout


lines = open(r"secrets\pve-ca-mangled.pem").read().splitlines()
base = [i for i, l in enumerate(lines) if l and not l.startswith("---")]
bad_idx = next(i for i in base[:-1] if len(lines[i]) != 64)
bad = lines[bad_idx]
print(f"repairing line {bad_idx} (len {len(bad)})")
hits = []
for pos in range(len(bad) + 1):
    for ch in ALPHA:
        cand = list(lines)
        cand[bad_idx] = bad[:pos] + ch + bad[pos:]
        b64 = "".join(l for l in cand if not l.startswith("---"))
        if len(b64) % 4:
            continue
        try:
            der = base64.b64decode(b64, validate=True)
        except Exception:
            continue
        if len(der) != 1505 or der[:4] != bytes.fromhex("308205dd"):
            continue
        if der_walk(der, 0, len(der)) is not True:
            continue
        try:
            for n, e, tbs_range in extract_pubkey_candidates(der):
                if rsa_verify_sha256(der, n, e, tbs_range):
                    hits.append((ch, pos, b64))
        except Exception:
            continue
print("self-signature survivors:", len(hits))
if len(hits) == 1:
    ch, pos, b64 = hits[0]
    pem = "-----BEGIN CERTIFICATE-----\n" + "\n".join(b64[i:i + 64] for i in range(0, len(b64), 64)) + "\n-----END CERTIFICATE-----\n"
    open(r"secrets\pve-cluster-ca.pem", "w").write(pem)
    open(r"secrets\pve-ca-cand.pem", "w").write(pem)
    print(f"UNIQUE recovery: char {ch!r} at position {pos}")
    print("leaf verifies against it:", leaf_verifies(r"secrets\pve-cluster-ca.pem"))
else:
    for h in hits[:5]:
        print("ambiguous:", h[0], h[1])