"""Checking a release's signature (ssh-keygen -Y sign, Ed25519)."""

import base64
import hashlib

# Ed25519 signature check (RFC 8032), for the release signature. Python has none built in; checking is all it needs.
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _ed_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sign else x


def _ed_point(b):
    y = int.from_bytes(b, "little")
    x = _ed_x(y & ((1 << 255) - 1), y >> 255)
    return None if x is None else (x, y & ((1 << 255) - 1), 1, x * (y & ((1 << 255) - 1)) % _P)


def _ed_add(a, b):
    p1 = (a[1] - a[0]) * (b[1] - b[0]) % _P
    p2 = (a[1] + a[0]) * (b[1] + b[0]) % _P
    p3 = 2 * a[3] * b[3] * _D % _P
    p4 = 2 * a[2] * b[2] % _P
    e, f, g, h = p2 - p1, p4 - p3, p4 + p3, p2 + p1
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _ed_mul(n, pt):
    q = (0, 1, 1, 0)
    while n:
        if n & 1:
            q = _ed_add(q, pt)
        pt, n = _ed_add(pt, pt), n >> 1
    return q


_ED_G = _ed_point((4 * pow(5, _P - 2, _P) % _P).to_bytes(32, "little"))


def ed25519_ok(public, message, signature):
    if len(public) != 32 or len(signature) != 64:
        return False
    a, r = _ed_point(public), _ed_point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if not a or not r or s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(signature[:32] + public + message).digest(), "little") % _L
    left, right = _ed_mul(s, _ED_G), _ed_add(r, _ed_mul(h, a))
    return (left[0] * right[2] - right[0] * left[2]) % _P == 0 and (left[1] * right[2] - right[1] * left[2]) % _P == 0


def _ssh_strings(b):
    out = []
    while b:
        n = int.from_bytes(b[:4], "big")
        if len(b) < 4 + n:
            raise ValueError("short")
        out.append(b[4:4 + n])
        b = b[4 + n:]
    return out


def ssh_signature_ok(message, armored, public_key, namespace):
    """Check an `ssh-keygen -Y sign` signature (an Ed25519 key) of `message` against this public key."""
    try:
        lines = [ln.strip() for ln in armored.strip().splitlines()]
        if lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
            return False
        blob = base64.b64decode("".join(lines[1:-1]), validate=True)
        if blob[:6] != b"SSHSIG" or int.from_bytes(blob[6:10], "big") != 1:
            return False
        key, ns, reserved, alg, sig = _ssh_strings(blob[10:])
        if key != base64.b64decode(public_key.split()[1]) or ns != namespace.encode() or alg not in (b"sha512", b"sha256"):
            return False
        (ktype, kraw), (stype, sraw) = _ssh_strings(key), _ssh_strings(sig)
        if ktype != b"ssh-ed25519" or stype != b"ssh-ed25519":
            return False
        signed = b"SSHSIG" + b"".join(len(x).to_bytes(4, "big") + x for x in
                                      (ns, reserved, alg, hashlib.new(alg.decode(), message).digest()))
        return ed25519_ok(kraw, signed, sraw)
    except Exception:
        return False
