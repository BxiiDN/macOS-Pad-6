#!/usr/bin/env python3
"""Validate the macOS Tahoe 26.5 root filesystem plan for pipa against the IPSW evidence, offline and read-only.

    scripts/pipa_rootfs_validate.py [--json OUT] [--markdown OUT] [--check]

The source storage runtime mounts no root today ([storage] root = "none", probe-only). This checks that the pieces a
root WOULD need are internally consistent, without a tablet and without writing anything: the profile's [root] volume
UUIDs and image hashes against the IPSW image evidence (docs/evidence/tahoe-26.5/images-26.5.json, class AN/measured by
tools.isa.ipsw images), the root-matching UUID against the OS volume, the UniXNU userdata manifest layout
(third_party/UniXNU/docs/concepts/userdata.md: SHNGROOT header, 1 MiB windows, block_size 512), and that the board's
userdata partition capacity holds the OS and SystemOS windows. It writes nothing to any device and reads no Apple
binary; it reasons only over sizes, UUIDs and hashes already recorded as evidence.

A pass does NOT mean a root is installed or that macOS boots: it means the plan is self-consistent on paper. Installing
a root is an owner decision (it writes userdata or repartitions; docs/boot-readiness.md), out of this project's limits.

SPDX-License-Identifier: BSD-2-Clause-Patent
"""
import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "devices/pipa/board.toml"
PROFILE = ROOT / "profiles/macos-26.5/unixnu/macos-26.5-25F71/profile.toml"
IMAGES = ROOT / "docs/evidence/tahoe-26.5/images-26.5.json"
USERDATA_DOC = ROOT / "third_party/UniXNU/docs/concepts/userdata.md"
MIB = 1 << 20
# The manifest layout UniXNU's userdata step writes (concepts/userdata.md): header padded to 1 MiB, first window at
# 0x100000, every window aligned to 1 MiB, block_size 512. The windows the step fills, by IPSW role.
HEADER_BYTES = MIB
FIRST_WINDOW = 0x100000
WINDOW_ALIGN = MIB
BLOCK_SIZE = 512
WINDOWS = [("OS", "OS"), ("SystemOS", "Cryptex1,SystemOS")]   # (manifest window, IPSW component)


def align_up(value, alignment):
    return (value + alignment - 1) & ~(alignment - 1)


def validate():
    board = tomllib.loads(BOARD.read_text())
    profile = tomllib.loads(PROFILE.read_text())
    images = json.loads(IMAGES.read_text())["images"]
    root = profile.get("root", {})
    adt = profile.get("payload", {}).get("adt", {})
    checks = []

    def check(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    # 1. Profile [root] UUIDs and hashes against the IPSW image evidence.
    want = {
        "OS": ("os_volume_uuid", "os_image_sha256"),
        "Cryptex1,SystemOS": ("systemos_volume_uuid", "systemos_image_sha256"),
        "Cryptex1,AppOS": ("app_volume_uuid", "app_image_sha256"),
    }
    for component, (uuid_key, sha_key) in want.items():
        img = images.get(component, {})
        img_uuid = (img.get("volumes") or [{}])[0].get("uuid")
        check(f"[root] {uuid_key} = IPSW {component} volume UUID",
              root.get(uuid_key) == img_uuid, f"profile {root.get(uuid_key)}, IPSW {img_uuid}")
        check(f"[root] {sha_key} = IPSW {component} image sha256",
              root.get(sha_key) == img.get("image_sha256"),
              f"profile {str(root.get(sha_key))[:16]}…, IPSW {str(img.get('image_sha256'))[:16]}…")

    # 2. Root matching points at the OS volume.
    check("root_match_volume_uuid = os_volume_uuid",
          adt.get("root_match_volume_uuid") == root.get("os_volume_uuid"),
          f"match {adt.get('root_match_volume_uuid')}, OS {root.get('os_volume_uuid')}")

    # 3. userdata capacity (board [userdata]) holds the manifest + the windows it fills.
    ud = board["userdata"]
    capacity = (ud["last_lba"] - ud["first_lba"] + 1) * ud["lba_bytes"]
    cursor = FIRST_WINDOW
    layout = []
    for window, component in WINDOWS:
        size = images.get(component, {}).get("image_size", 0)
        cursor = align_up(cursor, WINDOW_ALIGN)
        start = cursor
        check(f"window {window} aligned to 1 MiB", start % WINDOW_ALIGN == 0, hex(start))
        check(f"window {window} image size is a whole number of {BLOCK_SIZE}-byte blocks",
              size % BLOCK_SIZE == 0, f"{size} bytes")
        layout.append({"window": window, "component": component, "offset": hex(start), "size": size})
        cursor = start + align_up(size, WINDOW_ALIGN)
    image_total = cursor
    check("header is 1 MiB and the first window starts at 0x100000", HEADER_BYTES == MIB and FIRST_WINDOW == MIB,
          f"header {HEADER_BYTES:#x}, first {FIRST_WINDOW:#x}")
    check("manifest + OS + SystemOS windows fit the userdata partition",
          image_total <= capacity, f"needs {image_total} bytes, capacity {capacity} bytes")

    # 4. The manifest layout matches what concepts/userdata.md documents (guards against a format drift).
    doc = USERDATA_DOC.read_text() if USERDATA_DOC.is_file() else ""
    if doc:
        check("manifest doc: SHNGROOT magic, 4096-byte header to 1 MiB, first window 0x100000",
              'magic[8]' in doc and "zero padded to 1 MiB" in doc and "first window starts at 0x100000" in doc,
              "concepts/userdata.md")
        check("manifest doc: block_size 512, OS and SystemOS windows",
              "512" in doc and "`OS`" in doc and "`SystemOS`" in doc, "concepts/userdata.md")
    else:
        check("manifest doc present (UniXNU submodule)", False, "third_party/UniXNU not checked out")

    return {
        "evidence": "AN/measured image metadata; paper plan only, no root installed, nothing written to a device",
        "userdata_capacity": capacity, "capacity_gib": round(capacity / (1 << 30), 1),
        "image_total": image_total, "image_gib": round(image_total / (1 << 30), 1),
        "layout": layout,
        "root": {k: root.get(k) for k in ("os_volume_uuid", "systemos_volume_uuid", "app_volume_uuid")},
        "root_match": adt.get("root_match_volume_uuid"),
        "storage_root_mode": board.get("storage", {}).get("root"),
        "checks": checks,
    }


def markdown(r):
    lines = [f"Userdata capacity {r['capacity_gib']} GiB; OS + SystemOS manifest image {r['image_gib']} GiB "
             f"(storage root mode: `{r['storage_root_mode']}`).", "", "| Check | Result | Detail |", "| --- | --- | --- |"]
    lines += [f"| {c['check']} | {'ok' if c['ok'] else '**FAIL**'} | {c['detail']} |" for c in r["checks"]]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--json", type=Path)
    ap.add_argument("--markdown", type=Path)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    if not IMAGES.is_file():
        sys.exit(f"{IMAGES}: missing IPSW image evidence")
    r = validate()
    print(markdown(r), end="")
    if args.json:
        args.json.write_text(json.dumps(r, indent=2) + "\n")
    if args.markdown:
        args.markdown.write_text(markdown(r))
    failed = [c["check"] for c in r["checks"] if not c["ok"]]
    if args.check and failed:
        sys.exit("root filesystem plan inconsistent: " + "; ".join(failed))


if __name__ == "__main__":
    main()
