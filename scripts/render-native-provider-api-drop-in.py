#!/usr/bin/python3
"""Render native API optional activation from its separately approved capsule digest."""

import argparse
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_sha256", help="Digest from the protected native issuer approval")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{64}", args.artifact_sha256, re.ASCII):
        parser.error("artifact digest must be 64 lowercase hexadecimal characters")
    artifact = f"/opt/hfcache/storage-provider/issuer-artifacts/{args.artifact_sha256}"
    print("[Service]")
    print("ExecStart=")
    print(
        f"ExecStart={artifact}/bin/python3.14 -I -S -B "
        f"{artifact}/libexec/hfcache-provider-api.py serve --server-config /etc/hfcache/server.toml"
    )


if __name__ == "__main__":
    main()
