#!/usr/bin/python3
"""Render native API optional activation from its separately approved capsule digest."""

import argparse
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_sha256", help="Digest from the protected native issuer approval")
    parser.add_argument(
        "--target-jobs",
        action="store_true",
        help="Expose the live boot UUID to the selected job controller",
    )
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
    if args.target_jobs:
        print(
            "BindReadOnlyPaths=/proc/sys/kernel/random/boot_id:/run/hfcache-storage-provider/boot-id"
        )


if __name__ == "__main__":
    main()
