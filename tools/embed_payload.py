#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Embed the payload/ directory into ZyxelFlow.py.

Each file is zlib-compressed and base64-encoded so the tool stays a single
portable file.  The block between the BEGIN/END EMBEDDED markers is replaced
in place; run this after any payload change, then commit both files.

    python tools/embed_payload.py
    python tools/embed_payload.py --check     # non-zero exit when stale
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import sys
import textwrap
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOL = os.path.join(ROOT, "ZyxelFlow.py")
PAYLOAD = os.path.join(ROOT, "payload")
BEGIN = "# BEGIN EMBEDDED"
END = "# END EMBEDDED"

# files that end up on the router (payload/ may hold extras, they are skipped)
FILES = [
    "universal_cpe_unlock.sh",
    "universal-cpe",
    "set_led.sh",
    "odu_watchdog.sh",
    "464xlat.sh",
    "net_up.sh",
    "vendor_up.sh",
    "sim_switch.sh",
    "sim_unlock.sh",
    "sim_auto.sh",
    "sim_urc.sh",
    "sim_watch.sh",
    "vendor_status.sh",
    "vendor_status.cgi",
    "about.cgi",
    "zf_acs.cgi",
    "zf_security.sh",
    "zf_brand.js",
    "luci_mirror.sh",
    "web_stack.sh",
    "dnsmasq.conf",
    "rc.local",
    "cellular.lua",
    "overview.htm",
    "status.htm",
    "bands.htm",
    "celllock.htm",
    "luci-app-cellular.json",
    "custom.css",
    "header.htm",
    "odu_sms.lua",
    "sms_sms.js",
    "at-query-guard.init",
    "at-query-guard.lua",
    "sms_ril.b64",
    "voice_control.lua",
    "voice_action.lua",
    "voice_panel.htm",
    "voice_prepare.lua",
    "install_services.sh",

    "zf_acs_block.sh",
]


def build() -> tuple[str, str]:
    """Return (python source for the block, content fingerprint)."""
    digest = hashlib.sha256()
    rows = ["EMBEDDED: dict[str, str] = {"]
    for name in FILES:
        path = os.path.join(PAYLOAD, name)
        if not os.path.isfile(path):
            raise SystemExit("missing payload file: %s" % path)
        with open(path, "rb") as fh:
            raw = fh.read()
        if any(b > 127 for b in raw):
            raise SystemExit("%s is not pure ASCII (plink stdin would mangle it)"
                             % name)
        digest.update(name.encode() + b"\0" + raw)
        blob = base64.b64encode(zlib.compress(raw, 9)).decode("ascii")
        wrapped = "\n".join('    "%s"' % line
                            for line in textwrap.wrap(blob, 96))
        rows.append('    "%s": (' % name)
        rows.append(wrapped)
        rows.append("    ),")
    rows.append("}")
    rows.append('EMBED_VERSION = "%s"' % digest.hexdigest()[:16])
    return "\n".join(rows), digest.hexdigest()


def current_block(text: str) -> tuple[int, int]:
    i = text.find(BEGIN)
    j = text.find(END)
    if i < 0 or j < 0 or j < i:
        raise SystemExit("markers not found in %s" % TOOL)
    start = text.index("\n", i) + 1
    end = text.rindex("\n", 0, j) + 1
    return start, end


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when the embedded block is out of date")
    args = ap.parse_args()

    with open(TOOL, "r", encoding="utf-8", newline="") as fh:
        text = fh.read()
    block, fingerprint = build()
    start, end = current_block(text)

    if args.check:
        ok = fingerprint[:16] in text[start:end]
        print(("up to date " if ok else "STALE ") + fingerprint[:16])
        return 0 if ok else 1

    new = text[:start] + block + "\n" + text[end:]
    if new == text:
        print("already up to date (%s)" % fingerprint[:16])
        return 0
    with open(TOOL, "w", encoding="utf-8", newline="") as fh:
        fh.write(new)
    total = sum(os.path.getsize(os.path.join(PAYLOAD, n)) for n in FILES)
    print("embedded %d files, %d source bytes, fingerprint %s"
          % (len(FILES), total, fingerprint[:16]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
