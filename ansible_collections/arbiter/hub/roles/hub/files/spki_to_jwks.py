#!/usr/bin/env python3
"""Convert a SPIRE bundle's jwt_authorities SPKI keys into a JWKS document."""

import base64
import json
import sys


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def spki_to_jwk(der: bytes) -> dict:
    """Parse an EC P-256/P-384 SPKI structure (SPIRE's default key type)."""
    if len(der) == 91 and der[26] == 0x04:
        crv, x, y = "P-256", der[-64:-32], der[-32:]
    elif len(der) == 120 and der[23] == 0x04:
        crv, x, y = "P-384", der[-96:-48], der[-48:]
    else:
        raise ValueError(f"unsupported SPKI length {len(der)} (expected EC key)")
    return {"crv": crv, "kty": "EC", "x": b64url(x), "y": b64url(y)}


def main(src: str, dst: str) -> None:
    with open(src) as handle:
        data = json.load(handle)
    auths = data.get("jwt_authorities") or data.get("bundle", {}).get("jwt_authorities") or []

    keys = []
    for authority in auths:
        if authority.get("tainted"):
            continue
        jwk = spki_to_jwk(base64.b64decode(authority.get("public_key", "")))
        # SPIRE's key_id must match the SVID header kid; a computed thumbprint
        # produces keys that never verify.
        jwk["kid"] = authority.get("key_id") or ""
        if not jwk["kid"]:
            continue
        jwk["use"] = "sig"
        jwk["alg"] = "ES256" if jwk["crv"] == "P-256" else "ES384"
        keys.append(jwk)

    with open(dst, "w") as handle:
        json.dump({"keys": keys}, handle, indent=2)
    print(f"JWKS written: {len(keys)} key(s)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
