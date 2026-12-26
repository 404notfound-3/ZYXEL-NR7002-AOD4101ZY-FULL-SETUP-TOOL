#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ZyxelFlow - a colourful, guided front-end for the Zyxel NR7002 / AOD4101ZY (F4101) ODU.

Everything runs from one file and only needs the Python standard library plus
either PuTTY's plink.exe or OpenSSH's ssh.exe on the PC.  The router-side
payload (LuCI cellular app, dark theme, 464XLAT/CLAT helpers, watchdog, the
universal CPE unlock script from the community repo) is embedded below and
deployed over SSH.

Work order (the main menu follows it, top to bottom):

  1  Connect & SSH        web UI -> telnet recovery -> enable SSH -> root -> persist
  2  Carrier unlock       ESMLCK code (read IMEI, derive/ask, apply, verify),
                          EMMCHLCK cell lock, band mask, RAT, APN
  3  Gateway scripts      universal_cpe_unlock.sh + net_up.sh + sim_watch.sh
                          + dnsmasq + 464XLAT + safe ACS block + boot persistence
  4  LuCI & theme         cellular status app, dark theme, Jio-style CLAT/IPv6
                          rows, SMS, calls and AT guard, backup archive
  5  Diagnostics          status, ESMLCK state, signal, cell, WAN, logs, shell
  6  Maintenance          backup, re-deploy, revert helpers, reboot

Safety:
  * nothing here flashes firmware or touches mtd partitions;
  * destructive actions (reboot, purge, factory reset) always ask;
  * the pSIM is the internet path; where the eSIM carrier's data service is
    discontinued, eSIM stays reversible/management-only (profiles never erased);
  * ACS/TR-069 is blocked at the firewall + DNS sinkhole layer; stock
    /usr/sbin/cm, /usr/bin/ztr69 and /usr/bin/hachi stay executable & alive;
  * --dry-run prints the exact remote script instead of running it.

Usage:
  python ZyxelFlow.py                    # menu with the live work order
  python ZyxelFlow.py w                  # work-order wizard
  python ZyxelFlow.py 2                  # open one stage directly
  python ZyxelFlow.py --host 192.168.0.1 --serial AZYODCXXXXXXXXXXX 1
  python ZyxelFlow.py --code <8-digit-code> 2  # override the auto-read code
  python ZyxelFlow.py --dry-run 4        # show what would be written
"""

from __future__ import annotations

import argparse
import base64
import binascii
import getpass
import gzip
import hashlib
import html.parser
import http.cookiejar
import io
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

VERSION = "2.0.0"
DEFAULT_HOST = "192.168.0.1"
DEFAULT_USER = "admin"
VENDOR_USER = "admin"
TELNET_PORT = 2323  # BOOTSTRAP leaves a no-auth root shell here
VENDOR_TELNET_PORT = 23  # stock admin/cmdsh console: root-shell injection entry
HERE = os.path.dirname(os.path.abspath(__file__))
WORKDIR = HERE
CONFIG_PATH = os.path.join(WORKDIR, "zyxelflow.json")
PAYLOAD_DIR = os.path.join(WORKDIR, "payload")

# The LuCI Cellular card can be shipped with or without the client-facing SIM
# controls.  The same overview.htm is rendered either way at deploy time; the
# choice is saved per device and asked during a full deploy or a manual
# stage-5 deploy.
SIM_UI_BEGIN = "<!-- ZF_SIM_UI_BEGIN -->"
SIM_UI_END = "<!-- ZF_SIM_UI_END -->"

# BEGIN EMBEDDED (tools/embed_payload.py replaces this block)
EMBEDDED: dict[str, str] = {
    "universal_cpe_unlock.sh": (
    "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"
    "/jjXkTvzbBayV8XC/wLfOP35"
    ),
    "universal-cpe": (
    "eNqtkV9rwjAUxd/7Ke4URBk2c7ihjgrDyR4tVtmDiHTprQ3GJKRJ55j77kvb/WGwMQbep+RyTu4v5zbPyCMTJM+AoKFEU5/K"
    "/V4KrwnBScs9OFMoHrSBCHXBKI5gKViBOo85XN3DJJy6Bpd056RhbLJRjcQEM35C7Ie2SxU6RWRibayCUDOpmXkewXAA7bkV"
    "OcSpQQ0CDUsTiEUCKdP4FHPeOf2vvGhxO18Ew4E7zMKgd+F5y2i6CeezyV3gLnmJ2e7AiweukGYSGqvzdY3PxPa3DCCvQ/J9"
    "v1FZWQor6B6A2FxXK/sMZOMC2djK5bs9rm/AZCgqU1l/GsYkwYIIyzlcjls9aFXWlHmvJb5UP9JLpf5Dv2OcuwVA/7p/4LGh"
    "6dbN+pp7PILRFsuJGr9HVhLUB46ooPfedBKnfgPqeM5C"
    ),
    "set_led.sh": (
    "eNqlk9FOwjAUhu/7FMdCiJhgYUpiJPAE3HplDNnKYVssXdJuRmS8u6ftwAEaSNzF0nZfv/7tTjs3Ism1sBnrwIuNU3wGUVkT"
    "BrFcKFze2wy2qUHUdaIqrA0ua7mJdR2vEzQ0luv3gRssVqsdm0+F3VghVWytoNmWscZz24ctA3pUIWMFNGPKuyMOXk3NiIPz"
    "U+uBQ2nyNEVDnUfuJ73C4At4txnn8Aa93g+lC42BQ5kVbW5GnbkLshinC1pTHL5EM7HED6ErpaCuyVVh20Asd91zQ0KGrNRo"
    "7UXJ7zH8jq8O4ml+GiQ4/h3FnfjVSRzMz47EKy4F2TEmY4vg/3iuvTXUVNqnZlMiMIRoPKa3+58wmXjMF13iqBYWwDbmKtB4"
    "6oAF17HNV648sTnw1Beqe9NON4qefs3XXID+2cJlvkaz5+h6hHjH+ziW3e2Rv3eBNpYMP/MShuwbQ5Ibxg=="
    ),
    "odu_watchdog.sh": (
    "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"
    "wss8"
    ),
    "464xlat.sh": (
    "eNqtV/tT4zYQ/j1/xWIyd0nnHCcpMJQ29NIQmLRcuPKYm/am41FsOREYyZXlhBzH/96V/IjzgBw3hZDE0n770u7qY3fHGTHu"
    "xJPKLuwd7D2ERDXiCdj5A/TOu9dQu+FsSmVMQrhShPskFJzCKXugPgRCwu9MwP4ZXHXrlV1U1BPRXLLxREHNq0O72dpHGJ1S"
    "Dr8RqSbwizeXSfxeRJTPpGoIOT6uVD6DzcGqDoa985uTvnsxPP/Lgn/g61d4rAD+NMAJ2cgJEu4pJniMbm5cdzhVMyHvFvuN"
    "hl5jgW9HUiiRbzDOlGtW0Ox7q/JUqZgnNwvdjalKolo9sx8KD8P3gnHHqras0hILiEdxsV1eDBm/61ioya4ixKqU5aMD4vtS"
    "f0aSBuwBVMK1PHzBrBrB21hwd0yVOyUy3gYwiM8Yg36yoAOWrRP35o3Z7liZ8Rqk0aEqdyJi5foU8+9T7s0Rq50E6+gI36qZ"
    "dgvqKZIFqN7+Ut4x6ncgS7UbMO67M8IPcs9+BjWh3KD1T2qZCzyEuUulxJLJTQ4v3E/doXs+GP5hFfISMy9TeMDMR25JJ8Wn"
    "U+ZRbQq/lbzKvE2z1anWsnNEOyiU+m2EEaW/Fem0oPVTu9HE3xZUM3h9JfJsGSP/9tB067i9i+Hp4Mw97Q7O+yfPRZg5DvYB"
    "yCSk4NMQAinugYRYSkLcJVFWPO1jB913eBKGqyD07xmQDhNa27DYB3mYORyBJQ3NNQ3Um4hyco7BUfeRk5e9TfjcI7FK49vV"
    "A2OhUopEMT4GHCdwRyXXIQs5I9LH1bJ/KEcxX1GIbVY2lh5+eq6KjDCKQveGSJfV+DQgSaiWdMTSKxXCxlBbOkI8cc+J52bQ"
    "OCya7uGbm7n+CtiB4wkeOHhYziLuJXwpaywyEcZm2nLB7WD2I/w9f6Ch8+HqugdEehOmqIdFRRsA1xMKOG59FD677LunF5ef"
    "upcnmT5vQhiHezKHmCkgE0p8EAHQBxabA+n2ev2P16Yu4ncQC0zavwmTVNd9vhkRJjN1WDYkiiiRMKLoHdYSn5etwm1yH5lT"
    "ltRmPKYSjSqjTIlItxg2TyM7pixK+3RJQykp+j5QMqF5q78SEODQWli5go0AILM7sKfgd/LSeFv0rVMy48AjjCXttOCp2N/B"
    "BT0bcSDSh1q1+Q6nMYORbIKNnQI+/tm3WRYtvFqAfAM8w4lUzxJ8tATvD09wDU8Sb16i9Yzq8Cv27RGW4NPblcm1yMOgyEML"
    "St5mwRcGtyMLyIqr5Um+ACvgWAh2Dz5eXF1fXtxcD4ZnK4Y/dK/+vOlfdk/6q2e6pmawpKb1rKLnnBjisP6fHFlVtcWZeMaU"
    "N8EWOTzc3wfihYDMA5AtNdfHQXrdGOqSRD5RtNDbKu3rO15PJjedelbTDLWmhRotS7/azb3DdfmDTL64BlrtwwyQvvC5sgJD"
    "H0jGQAx/S0mI4QeGxWiZWEk9WPRWLlFW44UipgtF6WKM42sRouFQawRN4dTxxYxv52gb6Rh6HGy+sFLeWbqjl5gbUgsPD3oj"
    "MqNM69QjXZf3YMtnjJazuKAbOpGPpc5bXImaJHzfdbiBbbx0+a/Cn1ZpYS2MFyH9UCSxffzGrq8zpu/iOa/jOutMBYfPWvmY"
    "LtKXMBsXFcRFRi87aT+RKWGhziY+l0vWoMrFbS3o5FY5c2AvSxWc9kWptJWetv/zZEJBoNHkiTAvUMT+B7fOKXg="
    ),
    "net_up.sh": (
    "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"
    ),
    "vendor_up.sh": (
    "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"
    ),
    "sim_switch.sh": (
    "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"
    "Q/Nq"
    ),
    "sim_unlock.sh": (
    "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"
    "k91VV4/6EvJ/NnXsyQ=="
    ),
    "sim_auto.sh": (
    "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"
    "Q3bOs31RFPXO5t8edPrp"
    ),
    "sim_urc.sh": (
    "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"
    "rlY4RxfGntek7ECr7/d1K3cIrwlb2h3/A8gpwKE="
    ),
    "sim_watch.sh": (
    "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"
    ),
    "vendor_status.sh": (
    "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"
    ),
    "vendor_status.cgi": (
    "eNqVVeFu4jgQ/p+nmIbu0kqF0F6v2msLEgds21PLVge61Wl7ipzEgK+JnbUdWCQe/sZJIKGBsoeq1PbMfGPPfDNTO3I8xh01"
    "s2rQu3uAhSRxTCVMhAQ9o6C08F+hy6SmIXz+2gVfcE59zQRvKE10oiAmU9pE8wcNkvKASpVaznFtQGgUh0RTmEgRpQKf+Pj1"
    "EhZq8Ja5npuBNdXsDKGUSDUNMqiZWGSI8ejhCU7+YOIUCA+AptvsaqcwJ2FCjR7RQCQF4uuEhOES0QRPzSMR0AgYV5qSAMQk"
    "u4zvuwFRMPp79DAE4f2Lb1Nwspgxf5bi4PX1Eq1S7whmUFL3qBKiPSIq+MIb9yIMTpvWYPjX57ajo9jZfhflc2v8/Nh2EiUx"
    "2ogcOAvqOf6UNUwCZjoK3ewtLobZuRcRdYtYjzIUo2VZsWRcT6DeE1xTrhvjZUyvMdA/dApzAz7iK6rbiZ40Pr3IF14vbEzw"
    "G8ZSivAauGik6TgzK8y1xFWUKN2QFAPKAkzctv2zJNOIFIZGmmlgbPp0QpJQq2sgEDGlGJ/m2TaYyCUWhjlHUCN1kOYYvdN5"
    "evZrq9W0nr70B22qWGSlWXGzx7f7TOUBoUEu6a337pDqhZCv7UYueX58Gm42vU0c3TGLaNtuQUCW0LpumT977YbKOfPpO+7W"
    "Gl+7Q/fheX7pdoNAUqU2jtYKdxi3BVlWzkeJx6l2n4h6rcj6w1G6pvIdkXtREeJFrvKL7JbtAS3JSqiP6dO6/f6f7fPfLprn"
    "V5+area51e31BqOROx707o0qm3ISjjSmcqpn7oATL6RtL8RWYWgwxoRPTHFgZUwppxKjEZhSl0JoWDA9y6ro6vLyZl23GGpN"
    "sMq4gO+J0FQ1rW/QUGAfm4qy4R/4+BGam+1Fxwno3OFJiPXAJvANjjJtrDFUvjG1zS3A35q4t0eB8DVWCpga6dxmX08ES1z/"
    "0ikoAln+bx08rW9DxJ1Mdg0fUB538CDnnTmBkw/q1BzX4SW1Mz/7uMxhe7OvMLcQGerabx0buqVOHPOZM5JfYaevPTS1Kxol"
    "PlaFOYl3XeWqFAFkzGbnZPFM29C7VyuRtnBccC/zSX8wDS1rwgypIsaZO9M6DoCEOB+UYa7p9yybQIB933bsM+zLFNu2pDh0"
    "2Bw7D+UJhIy/KliIJAwQKhb4lky/64lEN7EJ2+XBYG/aciFvQqqBI8X1JAum9OQUobiQkZkyQIIgv4wmU9DZ/FrPvht4pTTG"
    "9jZBXY/gQDXjFQfGGhLZ/nt3NBh379r1ujWVqNz4jsH2iEK+SjppF1eyMbA5z0tVAKsVbCD22VkK6zBLSoOCrVa3M3xxJ/93"
    "nNuv7C2dWq3M4FpttcXo1XS3doXfhWFFtA/DFEJhZnYHvK0bfMXXWrDPfrv1l964dX7I+m29VXHeahxCzEuwCpQLDr6nqO8d"
    "jyqEh3DKA6gKVJb+PNJ7OIdQSu2jClMS/hTO/odtif8H1rtI+3CK7leYF2dVq9JINgal7Q4PuwZ26maXoLDP+oz1H1m86oQ="
    ),
    "about.cgi": (
    "eNqFVWFv2zYQ/a5fcbHbOsFia9iKYWgTA56tNBpiJ7DcFEMzCJRE2Vwk0SMppwby43cUbUtypNkfEvLu3vH4+O7UPbMDltly"
    "ZXVh/MWFF0HWayog5gLUioJUPHyGEROKJnDzbQSjgOcK1mRJB1YXQYsySHsG4ZKBoCSS4P3luTPfnTou2OBOveLfeOxOMLHg"
    "+XIFYRj6EZFAskgfhtmo504hSHS6fZCt0rVNJUtZFvMBHEBMQkoyrCOlmerzLNkCzxCF9jxjCpPt0sJ8MgUe/ENDhUcJCiSQ"
    "CAGWwVofl/KIXoLkQDdUbIFF6GRqCzGjSYR3ySIqJKYLEpI9YwELfcSep53bcEVSCoqm64QoCrHgqSl+gzFc+FIRlcsBzTaX"
    "mO1lxcIV1F1yhfliQfF/zJJEmhwBJyLySRhSeaAKSKjYhgLWj7nOR4ufxl+8GRKsV+7U3a2Q7IuiYgobkuS0qBOP4MhCzJOE"
    "v5jCE65wQZATfVHMnZME+USGckk/GZrO/2TcfmQXsFcGT/DmNNqLQz/dwHJmjzfXzbe2Fg9313YuBaoNnyGyX2hgo1z6WoAr"
    "lSa+yeSjzGwjJm21rLVgmYqhN+aZ0m+92K6xKEV/qAL2GULMJ6m6zlXc//1JPGW9EkPCFe1rpODJJ8h4P9SWS71C2QpcpblU"
    "fUGRIBbhw9XxD4IsU1ICtddEIFETGpM8QVU9U7ouSNF9AUUmCAzN2hozIdXhaVcoXpFnA8s0yPR+4tz5s9HUue71ezuj58zd"
    "EVq/Tv9w5hW77qba1qtt9YNX9uj1JrOqYTQeTSZzx/MqxvHX+dyZLfzRQzXUu79ZfBvNHf/RmXvufdV1O5pPWlzO4taZz5yF"
    "P5m76G2IQJX43t39olr27OZeq8efYQM12fWDN9m9QltNHqfGw8F8zNfBfkTcwTF1PXfH4Gg8Rt78hTO+NZFsmZHEUzgBlmrl"
    "OxkJEqyyGF6FOnTXFZqBYl4wheKFYAuCY7e9MLUqJg/89vFj0dUhapSwTKLU4N+cKyoH1nfoS+i8003Vgb/hwwcYHLa/DO2I"
    "buwsT7BFWAzf4cxEY5th8GetvMwC/O21fHUW8VAhl6DbZni1+4vDeniVUkUOfdQpGqkz7NXhOBUTOiw688o2myvbwAMebTHV"
    "r3svro7A6+EUb4st+F5eBWLoUcHIYadlXa69cq3fZb/pwVORUv86746bp3Ow1XqnNOszOg0p9HmVKH1ip1Y66kCXAOfv5aUZ"
    "lXrxXl7oorBpivrsNXJhWCiGUmO1NaF33pq1ziv32HVK5/8ymRYoQZVmNregP5iCn62YWZbEYW1S9Sl05Gu3e0xit/v6htjX"
    "ZacRVaO5BNbMbVj9FiVE79ojvVqk1x6pX64SqrdtsWYwVm5b7FujD1OzgjjY2lCVlyhhFWMrr0eDt0Ltkactw/F8LjMce9oy"
    "tIzxMlFLQOuddlKu3GVnaX3NaqtUXrVqPonV/dSA1eaTWNNYDWjjOIl3amKsWE8ijyRfNZ/GHjVBzX4Sbb52DXDjeIuvfBM1"
    "qrJtOKvpe1mc1eQo8eaDZv0HO8HKDA=="
    ),
    "zf_acs.cgi": (
    "eNp9U+9P2zAQ/Z6/4tYyCqxpAh8QbdVJ/KjYpKps0H2YAFVOfGlMXTvYTruO8b/vnBQYQyKfHN+7d+/enZsfokSoyOZBE76X"
    "WCIcn15Bps0CCm2d9UdwOYLR2oHBzKDNQWpddIIm5UwoZJ1O53CFzgk1m7LUQsFmCDkzPEw1Rwu4RLMGoYrSAVMcjotCroFZ"
    "4MKyRCL3t8SWrhZFFdvZBWGBEXWZdAB+Z9PEEKRzR1zKZ9hKVCZQcltR1mpzNEj4SS4s0Z2efwXla4Njck4pmqBVgz6jjpB4"
    "aolKFczalTacZFbcK0zAGcQeCEdcWpHilRFuU9qwFSSarz1p5BZFG1a+OCxRcW2m1jFX2g55teOd24Ulk4Izny1cm/gsW9I5"
    "oisWUXvkWifVKquUkecpBUnodDg+PhkNzwaxd8GZw26kk9IW3hlGDkqxxL4fw2UYH3a9Z4mkYXhD3cYhgysmJXyCs/EVWKHm"
    "uZYIkq3RtMFWjiCntjj8uBz5GdBFbY3BsDbbK+kEo+F4sPVwejGeDMeTKf2dT770wvgxCFJmERpbdNUg9wKgr9X6s3f9IQ67"
    "t3u74DNj6PcDtCz1c2FFJc7716MTya6nXa9QtXSLNijaOEYdkICykJrxTnD9VCacOTja7x7ALWxvVwX8XxDQ3oZZNZCNq1OD"
    "93DwOeK4jFQpZSAyeMUSw23fq6l1cw6JHexDqkvlBhuYzgbvMWYiqFlD+6byv9xpvtAcDuP4XX0eeXJx9nPQemjoeaO3327c"
    "+4fJ6fjYClBafIOJXzAxYbygwgjlMmidauVQuXCyLmiVGT0ukTIntIrurFZ9EsUM+T4oXRYe3Zgb1XpJZWmOoScwWvZoHGH1"
    "WPxgwtTH2rAorQsNPi336/xvhs0WrPcM/499I2yEaubyHny0Pl5haDwPTd/fY+MZTuEq4K8bAf4SNLngLyJPhXc="
    ),
    "zf_security.sh": (
    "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"
    "XaIXP3WDXQyjE/gfGARjVg=="
    ),
    "zf_brand.js": (
    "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"
    "jPQ+s9prxf++hZ/+D2GtFZo="
    ),
    "luci_mirror.sh": (
    "eNp1U01v00AQvftXvDpVaZHsdVMJDihc4IJULr0WhDbedT3KetfsR1OL8N8Z26FJRPDJmnnz5s2b2cWFWJMVoc0W+EreOw+h"
    "ZJTCpJq8cxFko4PAlmKLMHSG7CbgumFg7PomYAK5Z+2NHG6yh9VpefaIQiG/fMjxHbsd9AtFVFm9jx0iDVmFEkUceg2FHbYt"
    "GQ2vpYL6AOUy8PfIZSrHCnk5El5doXY2kk16SsdVLi5/qUUpfudToNso8ih6Los5lh+F0s/CJmMy5az+2/TifNvmte3M2xx4"
    "eSo9c04iHkeK+6PAiaojEdf8Z2U3196cKhqhxqIIjR3NeW04YWe9C9ynT1+wvC2rZfkeWxmwTmQi5JMkGyIMrdM6hTK4clkt"
    "b6t3dxUjImJLAQ35biu9RmipD0z2D7q6K4HUxtirH/uM8D0vy2qtmETzYF0vI63JUBwwjeI8U2k+gAGifqJivKdx/Wziz6RZ"
    "lCId5vuR6JxKRhfGsb96PLcym7wUrEWc0TPb+e3InP9DRQr+fJJdOHJ6vLroeTms+7N3/WTqmzDNxstXxSwStax54uBYttdK"
    "98YNYBt7qjfsRupBXacVyajNUGa+Q+FZHb+Kafw9y0xyiPLF6Zcp+PZk+7puHfJufoLjsvPsD1h7HDk="
    ),
    "web_stack.sh": (
    "eNrNWG1T20YQ/q5fsTEkxjSyJONQYmJmGJq2TIFkgHxomw5zlk6Waumk3J0xTtL+9u6eXpBt0SRNp1MzE4JuX26fffZF3nrk"
    "TGLhqMjagp84z2GS6QgWfAJvThWwJL7lkAnQEYdflnc8gYvLb113MEJxgEjrXI0c50XChB3nRw6AfQRKZ/4MbrkIMolWYCeN"
    "RXxDsgF8A9dnV2RwONzr1TZWTZCNs/kJKs4LJRQ/cEn6e5YkCiYMzevM3OneixGCRcRFoRwrEJmGWCiNWjzoW1to4fT89avL"
    "6+OL6xFEzI9iEmOJKowVF3+Z/XD5EhZM+1GQTYGJACRHI1Ir8FMHD9EOm3KhVR/ggt9yCbM4SUqDEZf8EG+TLFEtT5jPgYGf"
    "pTnXsZhCAwsdMY2msoVQMFq/e+PeZ69+GDs6zR3Myg0+9Wf9JJtaii13eh+A+1EGne2dgGkO3W8e/zh6fD56fNXtwfZuB46O"
    "tlH9EP6wrHQWxBLsHByufSdd+lxqGBw5Ab91xDxJLLzLlUGgcUc/E2E8RYwkBwyZS/QSVIS4PD6HDMNP2NLAREJprBTGibZC"
    "maXg4D+HBr8MD1EpBQS7zNqP19evr2CEVDDqZJJwCDFuk2M1l7fEP4bW/CwJkJuYUQRcQBwa8ZxLFSvNBaEsEX6UXrAi86XT"
    "AMJYKt23UOVXeAS2KgGogxz0KUr47ZBMCgsJCD7TcPSA3IsX3fNB18ozqcd4dQtRHTtzJbGGEICAsmT50zhneoy/bKqu3Y/V"
    "/1ieO1VqpbNrzRWX4+OAnCiN4GbSyuMgjBNepLzpHQ8spRKLEldI3CeSvPZznlrngyKAKM0C2B8OHwiimfcwfhgb7zOx8e6x"
    "8UpsDtz/ChrPQHPu/X3kXmvkSC3btitGUnMiOOMw9qmedmY8px4CDpYXI+oy5JWhoc9EzetY98iK9er1y4urq7Nxp2P9CvYd"
    "FLFTcFnOBeYOfoMnT6AS2zgmrfdYzKVApxDH5pFSfdi3UJm5jwHjeeI1jVamMLBj36frM7FcCWoRY4fHJCacKQ17LgRsqfCv"
    "UGM/u6774HEsNU+o9Bq62JlucSgEMBc6Rufu3vApTObaVCOVqOfaS84kaIQGdva8Z3v7Ln4UtW+WLMhTyDCHpokwNDDYBz8h"
    "fxRiygJeVHnAMQ4jlC5v6AZ9M6IC7JZJxoKn2C1jPzJZiBj21RCzh7meo9+ikeZXp+dgslZOgnkOS459gIzdZLOxW7C+5vxK"
    "HRXI46nYSMdboln1DO6euc/BJoa0GLFFliE2th9xf0bhDJ49HyAa6/lrVld5O68uy852+awDY3AfuFjDwlYjhwWyBJKKDY8H"
    "ruc+JR5jm57TZEoyMbVpygfGNex4eD3KoOr1jbk6UsnfIadNuIIvZhznm2KjgTs8oDgDxN0gYz42HlPkplDfhzcECGnY6w99"
    "dGkb/u3tP0PPDRNqPvkdOs7Jxdh7Puh7+wd9t+91mhIsCPidhg5Jcl8fJ/qCpXx8+nq0orFeLB8/lkb+b6GtXdTI1xxdc1fR"
    "QG34bHKh6tfr2us6R230rS1IZHL4KRv3/moG01/I4lYie6szJTceWkqo+cysmyfUC+ik0cgppVrOeesA+Bp7NCDO3pycYrNY"
    "a+jlalqlAS+/WCycapYlcz8uzoy2R934NMRyU+sL1lSyyQSLjxafCQ9pmpgV0CycHPtcKDkv1knaFwEnXb+Ck2xvYpkfuOPt"
    "HcE1mkAGJkLnq7EBW8yguz2EP8FBt9sOfMhlLDRsf/tHF499almBg0FhreA+y3D0CK/XoCP1HnTT2eRaGqBvLaH71u0C/bwA"
    "J5eZ75C8g8dJLHjzOr0GTxUnjqRBBztV/Zg+u/eA7faKZdt+Xt2hJW+HoBJ6l/Hg8LA2xBXzG5RcHfzFKlq8l8BOscmntNYm"
    "EuNf0pKOU/6QZuYtzXs8yAQvpj5i8giaeK/BPcX3ALDfQddsut0GZAWaJa2INw1iNJj1yXWVPiKLcMK1WbJPHjBhn8PB/nBz"
    "HFHS6gdPag8lpvXf/zzu/+7OmOiNlJv6Mq+LTwFT32BA20tk+UJTZfrhuityRRuHKX+JW4wJoXiFWmkY96MgEdjCQ/FpvZZH"
    "DzXAglIkj+DpfuDI3C8dbzwt32zbZmRt7/PzjNitp7mmeMNzBUULI1rE/uaKb1d0H9D/dIANonwdz1viX6N5c3YgXezIzA2w"
    "JRy/+m7oud4vPxu0ykEC9hz1JnPVEqqtYd8F+5o2eHuGmx3Yx0hJbM57YF8A7XH2Jb3vu33zQ7fbtPKlZbQO0FeBs1VUWflC"
    "oLMiVyOYkf37b2TenCIJsCWzScLLEtVZ1q/NtHXJ6sV1tdy+tOl4X9x0ECKeqH+hcP5nQVH7rPKucDB2qFeNTSs0G9+4Wu6K"
    "r8FwC8BNJQvLL8WaAx/o24GNHaUVGr+EptDBKfK5Smbg9DoWv8NR7Vp/AayzSEY="
    ),
    "dnsmasq.conf": (
    "eNo1iFsKgCAQAP+9i7pGQQieJUQ3DMwtV/ro9D1AhvmYCT4klLzd6AwAiEKyIlO+BGO9sDqjfnrO6qfnMMJkBwA7v1pjhI+x"
    "yETc2Om2HzoW3j2fS6bg8/dVoLKKB69iJgM="
    ),
    "rc.local": (
    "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"
    ),
    "cellular.lua": (
    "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"
    ),
    "overview.htm": (
    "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"
    ),
    "status.htm": (
    "eNrFWv9z2jgW/z1/hUonlX3hO4E2BOiwaTeXuybNQnZubtpORlgyeGPLXlmEcCT/+z1JNhhwuG7K7rXTxpbe1897enqS0zk8"
    "mjBCmTjsHXRiOfdZ7+C1E3tjVHbi0ojQMVtQL458Mm973Pc4K4380Lk7HRHnbizCKaft19UqaTXJqRP6oWi/dl33dBQKkFkS"
    "hHrTuN2IHk4jQqnHx+1a9IDewbsbclmKvf+wdq2Wvs6YN57I9ttq9dRnUoKAOCKO4ipX6yx42rSsPBZsvsha0mq9rb4l64Ri"
    "MTFyldqAPJRmHpWTduO4Cu8ZZjEeEavebBbTf+Va3U480WbHoe9RlEP2zs5xOLxnwvXDWXviUco4aBZjj5dkGLWb0cOGiT1v"
    "ibKBNzG5Vq0enhp7q1lbVSCIKI2VPsaldVKlbFx8XXdHjePj4uvGuxF1wSopCI896YW8rYWgcjNGjMQsqz68WySRa7gjt+Vu"
    "xmID9pSY1pqtZmMXsYhFtNgxHzkyEXZPhFUqSfYgS3qgBLjZKWI+c2W7tQ5ZEPLQiHZJ4Pnz9mXIiRMW+5wSnyF4C4tn4VR4"
    "TKArNisqepVLLJt39ZXMSLCFUQc4qxxJ8DdJsgwlmcrw6aBTSRZKh3r3yKPdgpJR6B0gpEccn8QxDI68Uswchb6eg9lJo3fG"
    "fH/qE4HOQs7NLHoTUBJPTtG18MCIOVI0nQoQG66MTElGPkukbcyIQm/tnRaQNrNbSPK9cVjoZZQOJZHTuFMBnk3GXgew4sYz"
    "wCooLF3SGVDolQACoOgl3Pr/F9v0OWKCyBACRQKWa09iSRhpzXtQef3p8mqXpsgP+L50XVwOL3bp8oLY25cuAyUUTFgBlO2K"
    "7VpAxwypSppaFADvnmM8YGMvlsq2kO8CQ7DxvrAYemNOfEhzwfgYSp81HJYGw8G1/X2wqOK1tEo9rwDZoIQytswbeOylZNlS"
    "oIs8THkJoXmreGvo7sfhX6bE9+Rc+zu8uBqgCgK3f7F3wf478OThvnxMHr6rwl1c3x9D0ZWzUNwtq8yfUcy0oj6lgsUxss4+"
    "9W++M7ZqNzCu3x+XvGjPuT6cjjiT6JLEd89jDooDINhXsn9gLpn6Ep0TyWZkvlPveLa3MprsVx+uhmjIBOySOxVTHu8zyVp/"
    "VZK10iT7w9nV2n92aXuuBXO9hx1gt0qRJvnr86v1/8qv1nP59aI+CYoJurj+gcDDsNwR+hclveoL0RsSRKfoA5EEXRMBLROc"
    "k/6k3P+JcGrFO3YOCRsZp/sC/WpQ6g9+PrvapY8I19lba3Y9mceeA3umBvbiwy7FkbO3Lu2mf7ZLkyTOvpdt/3o3qNHeIP1X"
    "/wpdcEhJFw5bu3TOyN50DqdRFArJKFIJG/+vdN1bkVA9doD+TgSdEbHT2clsbxvfL1PPuVOHRylC/5l1rzjviT/NrH2fjJi/"
    "NV+SnlQVYgDVzpwYNF0eJCse12M+XUoGqpj5YKZ2FTr8QpbD49EUjtuaIMMCTGGkT6FaZLdQOyn0js8rzXNkqTM2lBwzv4Ol"
    "oThQyP35dxDXmoVe87up67VCr3Fe0QZtk0NJ1/5kRkZTKYFdziPgNi9rMCTzq0dYcpEPB66QOz7Es1uImRwQadmFXl/NIIhI"
    "p2Jol9HIyZwfjLuuCy8JuY6rjriqHdsRV1c5BRT5UAQmoU+Z6BZ+AxBZNgn2g1o/4ivUtD9/Pmp6TcYvQ+77nM74SBxp4QqJ"
    "vFtdvHBxQbT+Np5ydVV4S3wfPwEEv+pX1IetLKmD60j8mHIHtkglf0u/1n3mM3WlpbbRTzCWo5rk6ZlAk9otdA67U+FbmNDA"
    "47iIneSKDB6Ny/ZhzzQjcKjiZKzaQPLDopcOaekZ08mPpagp2CsI/ZBQlaED5kIrOfkD+amWVxCPl1tPekPMYSEVei/aPQZk"
    "tn1agqNCUrxhm/oE5np8XC6XOxWYyChIf8SO8CKofvcQ8f71BeoinMBc0DAXioUU5gJgi08P3Ck3d47Mtzx7gQSTU8ERDZ1p"
    "wLgsj5n86DP1+NP8ggLJKXpaMQEEliyi8A44lc6gC2IwjGKgC8oanHKCTRfr63OsJjQQ6k6xi4nPhCwF0MlD9iB8ZIV373E8"
    "dRwYwW3MhAiFkaYKl9pcwZauXDNDsPENTEI/vABMPNd6FdupJ/hXfsfDGQdfkbERUInLAZHOxKp8PTqzmuf2+8HH8/bX+G9f"
    "6VHRgv/sin2aSAqelxRLEBURETNoq6zgS/1bsVbVjAnHF3wVSmWdF0PbxSik9mD5gqxJGDAbxoawQJ2JieySxFzIIcq4pxlT"
    "5esiREggrGMbf/sSy2/o8RFZWCWRQjKWYEsGJTeQ1n0xnroQLPDsvtvt8qnvPz6qpymncCjljJpXjM3PUr3ZXAFwVelD+JK3"
    "+yMLZD0+YryREyS++1mEgRXpaERZjCIgb9RxCpPnIsuDPLgCWmV7hDqoah56qFG3NXOjnuLNlSgEVgHRe/jXRlb1wU3+oE4H"
    "WY06KqHItlGv10PVbCSQxWGsfmy/Ud+FzFutlX17l7xw9QN9K/8WetzCZbwOoikZyjGXqQyCVXZkqnCs1y7UYAciAznqET9u"
    "4xiSvBQKbww17skuywnjVirMEvYisU+Uf4thwN4ioVpXkm+eWV/64h9rBJEazK4MgIiWYexWMELnABPuSzi1TCBZKmh4cYkG"
    "H/sf/o0BO52bZH3y6vNNQrASvlyr26L1Fyoty1xWJ1zGRnV5ju0N2yxaVuMqxriUumDow2iLmpbD9AOEYcjSqw8BefLVeJ58"
    "dXWeo0EN50hPqLPO4/RGHqMjZFmGVed/2YPV8/DZtXDzHNuQoCo/sQZG396vGwL1IMcOGL1VY3oNpwWNlp0mCBjb6BVk/bIG"
    "gPRtinZ2jKmhRKtKnQmJB7GIDELqzlwLVMsfvXmDMkPLOrAxrgvBSl7kpJmmLrZvIUqOcgRsr66InNBXKxba8e7b6nucfMPE"
    "bUsPHashenJyXK1CnU++WW4gBdq3oEpdeb905Qhgpj/BitBZrWrUtgyzFekvmGsylI3AtZ5ZjtylFVsqARQCoPjQNmrXBIyg"
    "i0lVmo+7gPtKgmJto6qt+Z9lXH1SVrmX/1VZGaI8AEHLL8trAtXXgy1fsPr2oHLzSO8JKopcFBWGWNuEHvVniSwFoPh7QnF6"
    "sAyw2kqHUsAGpHLOJ/LW425olkSywYLZ8mt89KVaOil/O/payeyuSSb5TNX1AHAJvtS+KSxhh1j5oD8D5KwXoy5SKUfLM8KT"
    "5434J3f5W/yrTQrU22v049kObbCsayf1chX+1vB2upmb9D/AD7gBQ21pedaUVr7jytf7Vp6v6c3y80wqeyu6fNHyfevWkGtR"
    "rWNs56wffWecIw+Yx7N8G/IBWPNyjV5B8xxia34umcxdUQ6PGt6q5cnFZA65Hs8xSt8o5tDDaC41bKE51DCaSw2n8jxbIp5j"
    "OYTtmWBSdm8qYPqSxjSQU1O6k2e9cVSxDj1C1uXNr3pZL+dhvaclLEmAEFF1g+0sfx8Br1braIlzrMxdPJ3qYV+Nj8q+ZLfL"
    "uS/fzBw3c1ysTW0EcztlLMsfQb3mDpEWH9l20o+Btdubu7rF265yl4x65Ibdocub1ruTKrIuLj9emKKm2xC2iqZtYDASoTfW"
    "8bC1bBMufWOQBipDJlSSqjlDLHQqr4iX0ytb4SS3Zeo/hp+voOqrQuq5c4sW9c5cRHXtI/SEji6my6aQQQevjl7YnBd1U4pc"
    "4vmMgn9HrAgvfsxUX77evao7g4jISRGNQjrfaGP1xCJgchLSNr7+PLzBxWd72aL51bS4vcCJH6UbOInDTq4ugjxHn14qqqnF"
    "T0WlrL3hpDbgyQYLXtQUa/+hP7xTJfXzP5XbKmp6HjYgCudwndUW/nmJCxDo4+TjI1BKaGPjqS+BeJq0VbZdRK9eKaGAnGn0"
    "FYLKxOcCMGC/TxmcA7PgP4N9eo24QKubG0imW5UzRbSAH+3NHHpaP1mlV2rmrE26G+lZBmwDZbI6thJ7oQ3sX18hFkRyjlO7"
    "DLinT/lmwGMbEaM4geAA9OrvBqDFUmOQmFX4AzOdSnrj0Dk8csNQ6l9W/C9SK59h"
    ),
    "bands.htm": (
    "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"
    ),
    "celllock.htm": (
    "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"
    ),
    "luci-app-cellular.json": (
    "eNrFls1uwjAMgO88RdUzgv3cdtyu2zNUJjUQzU2q1NE0Id59SaC0owIyacIXBHbc78NOou5mRVFC3WizVEjkCVz5UuxCNMRZ"
    "M2H4Wb71qfkhYV2Ncd3zwzEAirU1p8pY+92m0rV2HautpvpYHHKtwzU6h3VcsAJTd0POofKui6XsPKboPnzu51PR5aF0qvsa"
    "4sUHGNjgRPnxpjFj0xIwjnyBtzGT8NUZ/rpi/EJWfV5oavEec2eKT/+neMJft4RWVx0D+1E3L9MVEA3kxtb+8IfIK71Q1rCz"
    "ROgWCbJQv/dOqFh70z+7HJFvK57N+36GOZOO66A1lQOWUOzRGYNWYETGHLm39aYn5n6Kfzkuuqm6Lx2uNpFeDvRMVbnTPdDz"
    "VMGzlRJN7Iw9yiTY0RE9T1XoSurReZLhApOSjOg8yfDm0qFYM4/0zKFjoBhUcqM/CWT2VpuNWGcjO7evK2sFm5roeaoYrjQp"
    "0cQeNGf72Q+ClKZd"
    ),
    "custom.css": (
    "eNptksGOmzAQhu88hbXRSkmEE0MMS4z2ULWXSpV6bqseBtuboBi8ss2maJV3r4EgkYSDkTX/+PuEPds1+vLzG41I9PsXwkiA"
    "OSF3lJVES1BnaC3SdYis0/yEfjRfvyMFrW7cCq23ATNau7D//hHgAHenKy3k65MzjXz6+xkghHEB/HQwuqkF5lppg4VUvllh"
    "Wx5qFuUzHUdG5sqWkee5umIcFF/uKNqiOEnQGkWEPK/yXu/kPzcnxp15Eg7OSeFqm1QU67gDttBGSDP/R33DuykrMO1ILw9H"
    "tqACIt5pbsNKirKpfEwzAelDrPSZLXb8BTIxoKUx2kzA2BwKFpN9mKVhtstvG0Z48UYl5Xdhjy4iuqfpgLYN59LaezgJozQN"
    "I5Ll9y0jnpA9TeRD3AsIyeIkHgRnMPXNnUDq5d1bTJIRCmkmaHKb9UQfvOyuRF1PYvYBZjk3Ud618iBRWiiUFFi/Ay9dyzY0"
    "vz4378aedTOcB5eg0KL9vMewRRzHl2DDixJbyV3p3a7joY0z7Kg/pPE78XjO3yEs/WiG49oQuroE/wFd0iLa"
    ),
    "header.htm": (
    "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"
    ),
    "odu_sms.lua": (
    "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"
    ),
    "sms_sms.js": (
    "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"
    "IIJuubp4fteP7a6Ma/rEt0Hfi+/6uP4qFGuBCiGslegbA7nNSfDXJVtm62JQr1RRuzeuFeSFIAc0WQMzw1kh+N2Y/g7xRS8N"
    "vHK7qe0KRDGRQCsuH8fh+euJc67yqosgdL/kYIdKhzN/UWv1VMxeX7EaDFkjcg16XMZznrgxy6uLNr90m3wQNm+X1+HRRRVz"
    "ElI54a02zCYxvG5UjT2vfOo2pDtUBNtcKy+izTdIYqrFntkYXW+wzk26bgmmZcuzjdOpI1WsJG5BeNAll/zIgIU2uvPzjkUs"
    "6L56K+No0nOcgUO6w7ipkW6+Nl6mUvPXulYCTBetR98gmCJOxlhEB2WNE7v7lmQ7Ii/vHD/5ZN7dd1y7o9QUnXeBgidJRfrf"
    "UZs4HqhUSHkKmxZsnGS7X6itJJj8S8PZtzcDFtt0R09uDuomf23h9ieDfanbdiLN1OyplRztWKKTCXXX+PTkmbME+KhKPZop"
    "P47w93mg7s0fAfbclauPG5y6Hwxv3aRrVfucGujbt9B9Z9Fv9+l2VV+NI3vSiWUX4l5Xk55sgQaLsztuWkJzff5hBOFWZhsX"
    "JTVXtpdTs+1cSGj2rApu+qC1UaIO6g1xfuG9/Wcp7rHOlisKuu7rlpftpYTmFtTrrKq+Fmeo+kvTNG9nY/Wv7zioPXmjnt0/"
    "eX2RYvvkzYsjh07uiHvb5FWXHZM3TyfM5M3dKsDltnarZobnzi8B50pZvpenzfOKA87XENc0LVCpASmJywr+vxXwfL/1m3Os"
    "bR/w0x0se25TjKDnVuKAnbwmG1vHWSTXWGj9Yn6q35y/daXEuao+YK9H5mcB5ndRssRK9DEW+v8Ffn/6Eg=="
    ),
    "at-query-guard.init": (
    "eNplUMFOwzAMvecrTJk0EGrTaRrSDkVCwBm0jdOEqsz1uoo2CU4CTIx/px2ayphvfu/5+dnnZ3JVaek2IMmjZEzQNI3RYr64"
    "nS2y6VQ8zx/yp9nj3X02Es4r9rkjfq+QLi7hS0BtUNWAZSbd1sm1k1iyCfZAlNkAS6l8/BaIt3EZFBcCmteiYogtRIMygt0O"
    "mHxgDSMBS4jXHSzRhqRRnxG8dALCjYGrFoOblm0tf9ckLqw8E+VotGdT/zPbTw0naZrCKO1quB//Y34kt2ywyI0lnVe6vVUj"
    "HUBHPreKVQPdf5QuQAbH+9/VQfXN8aVJy506MDmrPjSMr9tcExifKpwviLmPhLVx1Gf6Fj/6Y5F5"
    ),
    "at-query-guard.lua": (
    "eNp9VF1P2zAUfe+vsDwipWuaUAaa1MlMaEJoD0wIeOsCMonTWKROsJ21lLHfvms7aZKOUamJfX0/zj33OEWZ0AIJItlTzSXD"
    "gm94iUeFNWdqaA8z1R7RoijXLCUvC3x2O/l29f3HVxwTLWsWWMv5zffLy7OrPePF9fnFvunymhwGnxvja1u5FonmpUCS0dSv"
    "qM7HI9QcEQBSVky0Zp4hUWqUIZ0zE6BrKRDGiIm0jVEkm9tM+CPFEJLNk6JUzIdl469QKSFoZIL2IHChKpZov+LpDkRFcFTJ"
    "MolwGILdgshUaGoUXDz6VRjiiG0YHv8Bz1rJ6IGLaMWr5H5NxX1ScDyA28OarFLiujY5YAcJIc98RXWS+/hucedt44m39abe"
    "lOp7cPC2vjOOve0B7hhpZrQAl/h/1Sh5eQU+oPkNNIq6wkpTDVWXTVnvZoLHKC0RXXygk1lMNi4LlKKLo6MYUZHC6lNMCL4e"
    "9mbPA7qYHccTeJ7EAQCC/XFsU3SML2VZG2LVs4oyFSV2H1E9faqZfJ4uayrTVn+VZL8M9L1ZlbLKqVGGZEI7JtwaYM2GsIzc"
    "+kwMRmpjduL4h5V2Fl46QZ6vcm+MvBs0Q0ARNRnRewMEdxhe4m37ckDdONHZrbe7F+g3DPQNUaoE2tzJUbCNVkzvZgmSNNME"
    "RaZc+q4vOz6AZijhab+FAwfbgR7o2jZQrlZ4DPz14f4UjkzI10DgaZBUtR1tw/jw3tjCAKuNasLKIiVmlgvwint2umTk0O4h"
    "DJwsQHiHPCWEd1tzW4ghzRgAwKk1VnVXx6YyVnhPZs5kVLtkp+TY5RmIxpr62G29Lh0S4SMvCl+Xol49MGl9gtnJ2B2zQrE2"
    "/dF7tFp1W2IP5/OoT+iOhHz3qbPOXVhokikc4DVuypqW8n4GS/dbXaB8vpZcM98BgcJjdw3cL+8+ja6f9qhdtO9Gc3Zw5AXG"
    "4hRAGhUQe8mBevi/jnZx9mkf9gY3SazC1zkvmLuW8J1xAv8CbAsqSlUwVvknwaHD+hczMBzl"
    ),
    "sms_ril.b64": (
    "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"
    ),
    "voice_control.lua": (
    "eNp9Vm1v2zYQ/p5fQbALQtWMIhdLg2Zjh8wN0KJLM3gNhsF1A1qibcISqZJU3CBIf/uOpGRbdVoDtige7+557o0udc5LpJgR"
    "XxppBFbyq9T4oAzbV+zhsV3OG5U7qRWac1mSyi4SZIRrjEIPesXmvLSCCmO0YSB7REIV3yt+aYS5J3lVJAcoikxB14Zxa4Vx"
    "RKW1rAVJNtJaFlvZXJtVkMl5ELAMuaVQBwiMnOeltqAJLyotmpqsDVWpdYVu3P4mgPSba9NTE19FTvBJY83JTKqTStb57Zqr"
    "27yUmOLjY+5uAfmtLgtMIwWkLWhJR4YvzuDVE+4ZBcRIsiEdZhkqNJxvWdH18p7muhBMpWsuHbAh8KVY6SVXC+xNe5KMwW5H"
    "0rO0ws3AxkqqBQnx9idbq8CUwREjeEF+zV69TBB4x7jV3BL1lsE/Y9hDFwVGXBUooGkj2mUVLEZOqNsJ5uKWShVX2pZC1CSj"
    "p1n8dFFQ6UqWZSD1KvGvOzThfRfQ1vS2YBSvhGUPk2zK8AWUzp2ADLwVPvL4jeQl8IfVGB5x9U7luorLf8GRX+0VrWkU0TVV"
    "TUUteIp1pCHGuACLMQpEaYfgxHnFXb4k+PPh4I/DYvALDsF85iUL28yCAHzh5PezHwheD0+TTXlGhqFr8I0V6Aw5jYanqJAL"
    "6WzwzCHctccJkEtIIVBAgxR38Wybha+Zx07wxcfB6K/RCEcWHjXIOtTX7w/tc495N5nR+4iXJbKOu8aiRvE72OSzUqRoLOZG"
    "2CWaCSha4ZXMPWAABLsA4FtaPxBCaXs7glZQORR0HZIqoFhEGEeHAeI5YIEQ0u2DwDPZLsjk8yfzSU2fJ0fJbpdATGfCMG+5"
    "JXaEyWRwWEwHCT7aVnfANHkWHoPhlD0EWCyU0MTpaIaEzWQatG7USum1wrR1ER/0TstcsCo0As6wP9q+vMignGIcINrRlW8W"
    "nzjPeC59TiJdTIfUmUY8Ff3WcYDsIwi0uvh2tRhzg3vKfrp6kzQ6Dr+PfbVtCUd0r7Mn3F9ExxIqrvRj4t5nrDZ6ATG2aQ/J"
    "t15XRJvf2NDHxBdbjPlwmoaYPUV1HO8Si7QSKJwKSun3fLmya2HaGdRZDckCCJu2fsLBBw3oo7hvua3UqmDkwXOACfLxDU5T"
    "yHKa4t8wjS799gWmft42NQsN9fbmb/yYTHQ93XQVmPlJHnmYLH3HYD32aLwiwA7s/LQzu/S2Kd31tKMK3XQ1uRRTdDkeX4/b"
    "ropzaefUh2s0uhiP312O90R/3vzz395mMBZ3IWW2KR2MhUAuRaOlyFfdsNifC2Fcb6brVeqTsBmwrpltLnF/YcFFp2uh4Hp1"
    "VX1SNrk8DkWReiEMzDV8X2bZzjzzgq7c/Prc/xDsgsIPR1uulTO6RLPG3vfzolfUsDqAhJuARqBxiAS4fhn+nkTcq+0F5Ut1"
    "1XNo9jPVdx/+BbUhak9dHfwPDPAKkA=="
    ),
    "voice_action.lua": (
    "eNplkFFuAyEMRP9zCsQXSBU9Qa7QK6wo6+26JTY1Jm1uXyDaSml/APFGnhlvjZIik4nzWlaMeUkxZ+dPJnN/mV21nAU+GwrY"
    "3BKG8WMPvP6BK9YSNe0gXYKbIdauCYlJ4VtDbLorfwAZloMpVF0K96NCaoJ6c97o3jUC2oQM0HrYcTkP+7CxXK4xN3CWi/0N"
    "S+3yCvJPMmq9TGT9MLY929QUgRIFlhmP1NlYSsYUxzKe3yvTGD2VXz0XuIeqgycbqgrSG263R3plTPfBwtmGuVQuT/eE3vvT"
    "aPUD+0+K3w=="
    ),
    "voice_panel.htm": (
    "eNqlVVFv4zYMfs+vUI3dyUZTJdnQuy2JU/S6AiswbEV7e+q6QpGZRBdZ8iQ5rRHkv4+SnSY7FAOGewojk5/Ijx+p6UKCKhx4"
    "IhR3Lk/EXJ45EF4anRBZ5MnGSAFz85LMelMFS9DF7AqUqhW3RHCl3HTQHfemhdwQ5xsFeVLxopB6OR59X8VQ563Ry4gYozz3"
    "kBBuJT9TchMCjJJ4NLtagVhjZAQnwa92jLHpoEVAqGp2FT4Jo/FEOWK0ahi5rAtpiHSk1nzDpeJzBURq4ld4Nrfm2YFFlAoB"
    "pK5qH1MpwHmpeVutbyrMw4NKSKW4gJVRBdg8uV0ZDUTX5RxsQkr+okAv/SpPRh+wgtobYcpKgcdgs1iEYue190Z3gO2f5Jjg"
    "7vvBPONVpZqW8EJyzKCQLlRQzH7Gv9NB6/at0Fy751DDK/hlPPgmeAul2UCLv+J6WVdH+L/gAamr/31BC9c2P5ndwcKCWx2h"
    "VAQ7jwBcgfXJq6q0CQpqmzxAMaK513eQoLCyQiNd1DoKPM22PVSR8wRUjhizwoi6BO3ZEvy1gmB+am6KVBZZn5jK5Q80dIf2"
    "acskGm3JaLTJ0sdJD6VA5rVr8gVXDvpelmAnPe4aLcj+aiSlwAlITYU5ELlIQ0BmwddWT3qkzQoll4NK6ZFKacY2XNXAvJVl"
    "mk1irKnyPG8zI+/fk5PBX3+eXjwMz3563H7sj8533w2YR4gU8bJsGxD3ZCGchxd/haOEteb0Gn8t+Ui8IaNzbONSesfopM1r"
    "9+ZlmOpC2jKlcSjpKV5ySi/IFbdWIpZYcbsEh2PTkKhERrNDnZEmb2uYCAXcfkaqTO3TSFkoDjlnC2OvuVil63yGqa8ztldX"
    "DAxegfACFG/yD8PhEA+8bbZ7ElE5Vc6fufRkAR5x6PRdrmohA07F8QT3wryWqniqrUoTXpRSJ/2wB6DCyW+CbeVyCfYp0PYU"
    "Sn+K2Fz7JHs3o328rAS/MsWY3v5+/5n2hYUCCUVPN6aOl3BmEEJq2p+bohlreCZ/3P16jyWL1S23vHTp1ps16HHILloB11Rj"
    "U/XDhb/F7TM+Iv8CiR5Tusv6Ti41V+PLubH+PtrMd0SOfkBCsl32KinbURFYYV9cmIG9hk4QuRPxf4rEMrO+oHfwd42aIlwI"
    "qDwUjI4tA2uNnbStwJv/pZuTEJf5FW5ich380s7/kBxH7Pg49HHh5px1ezbPR0Fp/GH4yOJrhAH7/OI78lWC+8ALzkpepSKf"
    "CRb9TinqU7B2k2fsi5E6pWRAaDamN4UC2gFHfo90dnKyh+wcuuk/dknDG7HPMt4WOnWj8W3Ax4xmXWS3Lo4jMRA/tqS9pj76"
    "cTgcn7dq3omg0hQOXXmranofe3f8/DHSbU4yB5wiwK7jZGA6jGJPFrhSlGq2h1U1Cfh7CRwybL/Fmcxxk+6HNM3yWbfFXoP6"
    "sYxs19v13hxdo4WSYp0fxa4z5OZrnElvlwVl4qvfLe1/AEV+9Zs="
    ),
    "voice_prepare.lua": (
    "eNp9VMtu2zAQvPsrCKKCpUSS4R4N20CRU4AGLZIUPTStwEhriQhNqiRlJX/fJSnLlhP04sc+h7M7m2XkuwYD+gDkALJSmjzc"
    "3qXk/ssjYbIit3cPZKf03uTkp9IvREnxhh/EWFZDRUrVcjD5TKiSCbLrZGk5ejWwKm6ZbZIZGVwbZrCLjbnKVQsyeEd3xSzb"
    "7FY+j14xio7dqhTKQIw/NdhOSx80Q4yX3XrNLfiCqQv5f8+U9tT1HVy7Vcj2iefmoXly1rC0YhMQWhDQNkq+5aJzYIO/RUqG"
    "AHVARjn0eWP3Z34JxwoHxUsovGWICV7/uapN9xzTyFx/oikd85l/7qRAMAUU77KGtyDs1Y5LB1vzugZdYDFRVJyJolQSJykt"
    "TZep1R0kKf0hTde2Slsc7/hOolVnwYxQ5AyrpnLjaoe24zQCpKE8NoriKMmzJ4k80vQYFSfDTEM0QeeIV242SwcDXlsopygQ"
    "rtVKCNCIhO+IVNazHt4359Um8PKsXun8+CRiG5DjTnBt7HEvTql0LaBGENt1FK1uEDW5Ca2iaLteDD6K7NxxY7isyXkMHTcO"
    "udTT6o6bZeq7Jqs9s2UT0/wqTtY7DqIyYOlJBEUq2MfgFsfoLR1qYZJft7Mmvnm2TPJ8NLp618shFsflHWFe60XzefvBQILj"
    "SVJXBnfRjSZdnpQRpnOk4TSaBrcSLcgFCAMfdJyPTyYl4jIbWj7zKDPg+1MyGd42z9YLU2re2u38PcgR2SWus61xuxcCaRDx"
    "ia/AwOOI/RuqFcWKqpnanIJHXd3zmhurmd9X5NoCxt/DO2MyyzLy2Cv8q8oXgjqopTKWl6ih3pCq27fk5ust6QxCcafUNty4"
    "vdz3TEP+Duba6l9/tr+vPCVWn88MCyIBqAP8MaxKlsm+MI3qC+2hodoR3Shvgvf9IrgGWxheSyboRDHHq0upI3o8wpg9O1er"
    "UKxCBnD07tDgXoZ7Or2AqXvP6Jpez9SlHatp+NtxDVR0Jc8t7FuBlOIiavTS8H15XJPZPy9eT8A="
    ),
    "install_services.sh": (
    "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"
    ),
    "zf_acs_block.sh": (
    "eNqtVm1T2zgQ/u5fsedSCEdtJyGENkyYMnA3MDeFTIHpB8plZEmOddiSsZRAr/DfbyU7L0Bo4e6UGUeSd599eVYrv/klioWM"
    "dOq9gVOScNjbP4UIzj4Hze6HarKJkzhT9AoagvG8UIZL8w4kn/ASrkSWadDGvmaE50rq9RCxorEuI22haf6uWtnF36bsflhY"
    "p4SmAohkoOKxLgiQkoMeF7ycCM0ZxN/ApBzxKguJKPMbFNkBmuaKBc1mE1TlhJAjK5oDJRJycsXtCk4OzqHksVImBPiD8wKh"
    "nBS/5XRsSJxxZ51kYoKoVZg2BcQ4fTTIb0iWQePL3nGgMX7ElmTEc8wBYhWqNBo2YHurs73ukG6ESeHg+BS0kFepyrgGIbXh"
    "hIXeYO/ssD/LTG+ahV69xIfHby0kWEnPQ0eGByefTvu+4doQqkMiSsOzuFSExWgtFBKQBclDilqckmUCo5KHyQ2J5WjJW9/D"
    "KFohHHKSLSRFI5k5hukYUBlDpkuOlAjkN/QSzPkwwbge0PyI5fmypnYuW2989WA2ngjOq2O21JTNF5TSYYyUMeVQLiDg4K8M"
    "Ex8uYXW1qg+kZavebO9GjE8iOUYu7+7AlGPuMSW5Db8dwu81zz1gpSpgCdk11UoCpbkUG1Gn2wloRgxztFdVigPNYnk90Wtt"
    "4y+yz7bFiMvmTmVKjU2sxoiw/+XTwNVR6A3LccY7jXX47mIb0pQI2V9p7YBORWLcpihqooJ9G6IT8XH28Ums8zTPdY4WdFpL"
    "tVyG7itXuj9zpftvfOm+2hlXd4Wtu3Yb2pvwvgmdziZs4XCZg/d26VLtnu1ZeVQZhaPjwfkZBKLmEIICDC0gCJg7dehG4UPw"
    "Fxx8Phks1ZuT/jLV7utMuoqcR/mSSLCSXu/LT5WcI7Wpk/Mzp/ZQ3uV7Kl7jv0ASD8lm+Kg/No4Gkw42Ufzrrtu4bedlUudE"
    "XwNhTAap0niGElF364gbGrm90MuvmCitycjkxdK6cflkFndl2lBn2XTvRJXs9nbYxF8Ler3WTMAObKAYzfVv4P95cdHDDkV5"
    "7/Ly15XvqHm/sLOBO+y+sbBzt7LuO8eiOpwhXjAks65jx5bJ88fDjqIU0iSw9lbDW/1VrlmORGEP1pD5sLv7GmSXif8roFn6"
    "/6v/zwLN3HWFOG3UJ4XBCwgvqvP9I8hFWSJ7lkFbLxMuGU4PDvcH05SATYQYQYOqPBcG+272zTXwlMgRx88UkYB9ZUsqmMCY"
    "Cljwor272rI3id0OrmHEDayxlBbhxxr+onm59lhhx/oip61y1G/Oq+yZCnxxFdrxI19CPCkl13rtYS6nZIMfOTajimXfXZJK"
    "GiEXCmNqA6GGmdA/stJ/jLdoFbFd+K0ZsqPwweSi6vojH/rgt+pr2xqv2bKWl59n4Xn2i89+lgWH54NZq1gmzG8Rqun9A8Br"
    "T/w="
    ),
}
EMBED_VERSION = "34d9e1e489f23f17"
# END EMBEDDED

# ---------------------------------------------------------------------------
# colour / console
# ---------------------------------------------------------------------------
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

PALETTE = {
    "brand": "#22d3ee",
    "accent": "#e879f9",
    "green": "#34d399",
    "amber": "#fbbf24",
    "red": "#fb7185",
    "blue": "#60a5fa",
    "violet": "#a78bfa",
    "teal": "#2dd4bf",
    "slate": "#9fb0c7",
    "white": "#f8fafc",
    "dim": "#6b7c93",
    "yellow": "#fbbf24",
    "cyan": "#22d3ee",
    "magenta": "#e879f9",
    "grey": "#9fb0c7",
    "gray": "#9fb0c7",
}

COLOR = True
ASCII = False


def _hex_rgb(h: str) -> tuple[int, int, int]:
    h = PALETTE.get(h, h)
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return 159, 176, 199


def init_console(color_mode: str = "auto", ascii_mode: bool = False) -> None:
    global COLOR, ASCII
    ASCII = bool(ascii_mode)
    if os.environ.get("NO_COLOR"):
        COLOR = False
    elif color_mode == "never":
        COLOR = False
    elif color_mode == "always":
        COLOR = True
    else:
        COLOR = bool(getattr(sys.stdout, "isatty", lambda: False)())
    if os.name == "nt":
        try:
            import ctypes

            k = ctypes.windll.kernel32
            h = k.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if k.GetConsoleMode(h, ctypes.byref(mode)):
                k.SetConsoleMode(h, mode.value | 0x0004)
        except Exception:
            pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    except Exception:
        pass


def style(text: str, color: str | None = None, bold: bool = False,
          dim: bool = False) -> str:
    if not COLOR:
        return text
    codes = []
    if color:
        r, g, b = _hex_rgb(color)
        codes.append("38;2;%d;%d;%d" % (r, g, b))
    if bold:
        codes.append("1")
    if dim:
        codes.append("2")
    if not codes:
        return text
    return "\x1b[" + ";".join(codes) + "m" + text + "\x1b[0m"


def gradient(text: str, a: str = "brand", b: str = "accent") -> str:
    if not COLOR:
        return text
    r1, g1, b1 = _hex_rgb(a)
    r2, g2, b2 = _hex_rgb(b)
    n = max(1, len(text) - 1)
    out = []
    for i, ch in enumerate(text):
        t = i / n
        out.append("\x1b[38;2;%d;%d;%dm%s" % (
            round(r1 + (r2 - r1) * t),
            round(g1 + (g2 - g1) * t),
            round(b1 + (b2 - b1) * t), ch))
    return "".join(out) + "\x1b[0m"


def vlen(s: str) -> int:
    return len(_ANSI_RE.sub("", s))


def plain(s: str) -> str:
    return _ANSI_RE.sub("", s)


def clip(text: str, width: int) -> str:
    text = plain(text)
    if len(text) <= width:
        return text
    return text[:max(0, width - 1)] + ("~" if ASCII else "…")


W = 74
INNER = W - 4


def wrap(text: str) -> str:
    return textwrap.fill(text, INNER)


def chev() -> str:
    return ">" if ASCII else "›"


def arrow() -> str:
    return "->" if ASCII else "→"


BOX = {
    False: dict(tl="╭", tr="╮", bl="╰", br="╯", h="─", v="│"),
    True: dict(tl="+", tr="+", bl="+", br="+", h="-", v="|"),
}


def fit(left: str, right: str = "") -> str:
    if not right:
        return left
    room = INNER - vlen(left) - vlen(right)
    if room < 1:
        keep = INNER - vlen(left) - 2
        if keep < 6:
            return left
        right = style(clip(right, keep), "dim")
        room = INNER - vlen(left) - vlen(right)
    return left + " " * room + right


def panel(title: str = "", subtitle: str = "", rows: list[str] | None = None) -> None:
    b = BOX[ASCII]
    print(style(b["tl"] + b["h"] * (W - 2) + b["tr"], "slate", dim=True))
    if title:
        head = style(title, "brand", bold=True)
        if subtitle:
            head += "  " + style(subtitle, "dim")
        print(style(b["v"], "slate", dim=True) + " " + head
              + " " * max(0, INNER - vlen(head)) + " "
              + style(b["v"], "slate", dim=True))
        print(style(b["v"] + b["h"] * (W - 2) + b["v"], "slate", dim=True))
    for row in rows or []:
        row = row or ""
        print(style(b["v"], "slate", dim=True) + " " + row
              + " " * max(0, INNER - vlen(row)) + " "
              + style(b["v"], "slate", dim=True))
    print(style(b["bl"] + b["h"] * (W - 2) + b["br"], "slate", dim=True))


def two_col(key: str, label: str, hint: str = "", color: str = "brand") -> str:
    left = style("[" + key.rjust(2) + "]", color, bold=True) + " " \
        + style(label, "white")
    if not hint:
        return left
    return fit(left, style(hint, "dim"))


def group_row(label: str) -> str:
    mark = "-- " if ASCII else "── "
    line = mark + label + " "
    line += ("-" if ASCII else "─") * max(0, INNER - vlen(line))
    return style(line, "slate", dim=True)


def rule() -> str:
    return style(("-" if ASCII else "─") * INNER, "dim")


def kv(label: str, value: str, color: str = "slate") -> str:
    return fit("  " + style(label, "dim"), style(value, color))


# ---------------------------------------------------------------------------
# banner / headers
# ---------------------------------------------------------------------------
ART = [
    "███████╗██╗   ██╗██╗  ██╗███████╗██╗     ",
    "╚══███╔╝╚██╗ ██╔╝╚██╗██╔╝██╔════╝██║     ",
    "  ███╔╝  ╚████╔╝  ╚███╔╝ █████╗  ██║     ",
    " ███╔╝    ╚██╔╝   ██╔██╗ ██╔══╝  ██║     ",
    "███████╗   ██║   ██╔╝ ██╗███████╗███████╗",
    "╚══════╝   ╚═╝   ╚═╝  ╚═╝╚══════╝╚══════╝",
]


AUTHOR_GH = "Soodsanchit1"
AUTHOR_DC = "bossbaby0107"
REPO_URL = "github.com/Soodsanchit1/ZYXEL-NR7002-AOD4101ZY-FULL-SETUP-TOOL"


def credit_names() -> str:
    return (style(AUTHOR_GH, "cyan", bold=True)
            + style(" (GitHub)", "dim")
            + style("  ·  ", "slate")
            + style(AUTHOR_DC, "violet", bold=True)
            + style(" (Discord)", "dim"))


def credit_line() -> str:
    return style("tool by ", "dim") + credit_names()


def credit_box() -> None:
    """Small framed strip so the author line is always visible."""
    b = BOX[ASCII]
    v = style(b["v"], "slate", dim=True)
    body = (style(" TOOL BY ", "brand", bold=True)
            + style(" -- " if ASCII else " ── ", "slate", dim=True)
            + credit_names())
    print("  " + style(b["tl"] + b["h"] * (W - 2) + b["tr"], "slate", dim=True))
    print("  " + v + " " + body + " " * max(0, INNER - vlen(body)) + " " + v)
    print("  " + style(b["bl"] + b["h"] * (W - 2) + b["br"], "slate", dim=True))


def banner(big: bool = True) -> None:
    print()
    if big and COLOR and not ASCII:
        for line in ART:
            print("  " + gradient(line, "brand", "accent"))
    else:
        print("  " + style("ZYXELFLOW", "brand", bold=True)
              + style("  " + VERSION + "  ·  Zyxel NR7002 / AOD4101ZY", "dim"))
    a = arrow()
    print("  " + style("SSH %s carrier unlock %s 464XLAT %s LuCI 5G" % (a, a, a), "dim"))
    credit_box()
    print()


def step_header(code: str, title: str, subtitle: str = "") -> None:
    print()
    print("  " + gradient(code + "  " + title, "brand", "accent"))
    if subtitle:
        print("  " + style(subtitle, "dim"))
    print("  " + style(("-" if ASCII else "─") * (W - 4), "slate", dim=True))


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------
class Cfg:
    def __init__(self, host: str, web_pass: str, root_pass: str, serial: str,
                 code: str, key: str, ssh_tool: str, port: int, yes: bool,
                 dry: bool, color: str, ascii_mode: bool, probe: bool = True,
                 user: str = DEFAULT_USER, ask_root: bool = True):
        self.host = host
        self.web_pass = web_pass
        self.root_pass = root_pass
        self.serial = serial
        self.code = code
        self.key = key
        self.ssh_tool = ssh_tool
        self.port = port
        self.yes = yes
        self.dry = dry
        self.color = color
        self.ascii = ascii_mode
        self.probe = probe
        self.user = user
        self.login_user = ""
        self.login_pass = ""
        self.ask_root = ask_root
        self._pass_asked = False
        self.cred_ready = False
        self.existing_profile = False
        self.ssh_ready = False
        self.device_id = ""
        self.note = ""
        self.apn = "jionet"
        # True only when the user pinned a specific pSIM APN (--apn / saved
        # profile / explicit prompt).  When False the device auto-detects the
        # APN from the live IMSI (Jio / VI / BSNL / Airtel), so this tool never
        # forces a wrong carrier's APN onto an unknown pSIM.
        self.apn_explicit = False
        self.sim_mode = ""
        self.sim_ui = ""
        self.hostkey = ""
        self.codes: dict[str, str] = {}
        self._login_fail_at = 0.0
        self._cli_mode: dict = {}
        # Runtime-only SSH diagnostics / fallback state.  Never serialized.
        self._old_root_pass = ""
        self._old_login_pass = ""
        self._old_login_user = ""
        self._old_web_pass = ""
        self._ssh_tool_override = ""
        self._probe_error = ""
        self._probe_errors: list[str] = []
        self._probe_error_kind = ""
        self._probe_error_shown = ""


DEVICE_FIELDS = ("host", "web_pass", "root_pass", "serial", "code", "key",
                 "ssh_tool", "port", "user", "hostkey", "note", "apn",
                 "ssh_ready", "login_user", "login_pass", "sim_mode",
                 "sim_ui")


def load_store() -> dict:
    """Saved profiles: {"active": id, "devices": {id: {...}}, "codes": {...}}.

    The id is the serial number, so re-running the tool on the same unit updates
    that profile instead of creating a duplicate.
    """
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    devices = raw.get("devices")
    if isinstance(devices, dict) and devices:
        raw["devices"] = {str(k): (v if isinstance(v, dict) else {})
                          for k, v in devices.items()}
        raw["codes"] = dict(raw.get("codes") or {})
        if raw.get("active") not in raw["devices"]:
            raw["active"] = next(iter(raw["devices"]))
        return raw
    # migrate the old single-device file
    if any(raw.get(k) for k in ("host", "serial", "web_pass", "root_pass")):
        dev = {k: raw.get(k) for k in DEVICE_FIELDS
               if raw.get(k) not in (None, "")}
        did = str(dev.get("serial") or dev.get("host") or "device")
        return {"active": did, "devices": {did: dev},
                "codes": dict(raw.get("codes") or {})}
    return {"active": "", "devices": {}, "codes": {}}


def write_store(store: dict) -> bool:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=2)
            fh.write("\n")
        return True
    except OSError as exc:
        bad("could not save %s: %s" % (CONFIG_PATH, exc))
        return False


def device_key(cfg: Cfg) -> str:
    return (cfg.serial or cfg.device_id or cfg.host or "device").strip()


def save_config(cfg: Cfg) -> bool:
    store = load_store()
    key = device_key(cfg)
    dev = dict(store["devices"].get(key) or {})
    dev.update({
        "host": cfg.host,
        "web_pass": cfg.web_pass,
        "root_pass": cfg.root_pass,
        "serial": cfg.serial,
        "code": cfg.code,
        "key": cfg.key,
        "ssh_tool": cfg.ssh_tool,
        "port": cfg.port,
        "user": cfg.user,
        "hostkey": cfg.hostkey,
        "note": cfg.note,
        "apn": cfg.apn,
        "apn_explicit": bool(cfg.apn_explicit),
        "sim_mode": cfg.sim_mode,
        "sim_ui": cfg.sim_ui,
        "ssh_ready": bool(cfg.ssh_ready),
        "login_user": cfg.login_user,
        "login_pass": cfg.login_pass,
    })
    old = (cfg.device_id or "").strip()
    store["devices"][key] = dev
    if old and old != key and old in store["devices"]:
        store["devices"].pop(old, None)
    store["active"] = key
    store["codes"] = dict(cfg.codes or {})
    cfg.device_id = key
    return write_store(store)


def apply_device(cfg: Cfg, name: str) -> bool:
    dev = load_store()["devices"].get(name)
    if not dev:
        return False
    cfg.device_id = name
    for field in DEVICE_FIELDS:
        setattr(cfg, field, dev.get(field) or "")
    cfg.host = cfg.host or DEFAULT_HOST
    try:
        cfg.port = int(cfg.port or 0)
    except (TypeError, ValueError):
        cfg.port = 0
    cfg.apn = cfg.apn or "jionet"
    cfg.apn_explicit = bool(dev.get("apn_explicit"))
    cfg.ssh_ready = bool(cfg.ssh_ready)
    cfg.existing_profile = bool(dev.get("root_pass"))
    cfg.cred_ready = False
    cfg._login_fail_at = 0.0
    cfg._cli_mode = {}
    cfg._old_root_pass = ""
    cfg._old_login_pass = ""
    cfg._old_login_user = ""
    cfg._old_web_pass = ""
    cfg._ssh_tool_override = ""
    cfg._probe_error = ""
    cfg._probe_errors = []
    cfg._probe_error_kind = ""
    cfg._probe_error_shown = ""
    store = load_store()
    store["active"] = name
    write_store(store)
    return True


def resolve_device(store: dict, token: str) -> str:
    """Accept a serial (full or tail), a host/note, or a 1-based list index."""
    token = (token or "").strip()
    if not token:
        return store.get("active", "")
    if token in store["devices"]:
        return token
    low = token.lower()
    for key in store["devices"]:
        if key.lower() == low:
            return key
    if token.isdigit():
        keys = sorted(store["devices"])
        i = int(token) - 1
        if 0 <= i < len(keys):
            return keys[i]
    for key, dev in store["devices"].items():
        hay = " ".join([key, str(dev.get("host", "")),
                        str(dev.get("note", ""))]).lower()
        if low in hay:
            return key
    return ""


def device_label(cfg: Cfg) -> str:
    parts = [cfg.host or DEFAULT_HOST]
    if cfg.serial:
        parts.append(cfg.serial)
    if cfg.note:
        parts.append(cfg.note)
    return " · ".join(parts)


# ---------------------------------------------------------------------------
# prompts
# ---------------------------------------------------------------------------
class Back(Exception):
    """Ctrl+C at a prompt: leave this menu (one level up)."""


def ask_raw(prompt: str) -> str:
    sym = "?" if ASCII else "❯"
    try:
        return input("  " + style(prompt + " " + sym + " ", "brand", bold=True)).strip()
    except EOFError:
        print()
        raise SystemExit(0)
    except KeyboardInterrupt:
        print()
        raise Back()


def ask(prompt: str, default: str = "") -> str:
    d = " [" + default + "]" if default else ""
    try:
        v = input("  " + style(prompt + d + ": ", "brand", bold=True)).strip()
    except EOFError:
        print()
        raise SystemExit(0)
    except KeyboardInterrupt:
        print()
        raise Back()
    return v or default


def ask_secret(prompt: str) -> str:
    try:
        if not interactive():
            return input("  " + prompt + ": ").strip()
        return getpass.getpass("  " + prompt + ": ")
    except EOFError:
        print()
        raise SystemExit(0)
    except KeyboardInterrupt:
        print()
        return ""


def mask_pw(pw: str) -> str:
    """Never print a password back to the screen."""
    return "set (hidden, %d chars)" % len(pw) if pw else "not set"


def mask_code(code: str) -> str:
    """Never print an NCK/ESMLCK unlock key back to the screen."""
    return "set (hidden)" if code else "not set"


def redact_key_text(text: str) -> str:
    """Hide NCK/ESMLCK key values inside script text (dry-run output)."""
    text = re.sub(r'(AT\+ESMLCK=0,0,")[0-9]+(")', r"\1<hidden>\2", text)
    text = re.sub(
        r"(printf\s+'%s\\n'\s+')[0-9]+('\s*>\s*/data/esmlck\.code)",
        r"\1<hidden>\2", text)
    return text


def confirm(prompt: str, default: bool = False, cfg: Cfg | None = None,
            forceable: bool = True) -> bool:
    if cfg is not None and cfg.yes and forceable:
        return True
    suffix = " [Y/n]" if default else " [y/N]"
    try:
        v = input("  " + style(prompt + suffix + " ", "amber", bold=True)).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not v:
        return default
    return v in ("y", "yes")


def interactive() -> bool:
    return bool(getattr(sys.stdin, "isatty", lambda: False)())


def pause(cfg: Cfg) -> None:
    if cfg.dry or not interactive():
        return
    try:
        input("  " + style("Press Enter to continue...", "dim"))
    except (EOFError, KeyboardInterrupt):
        print()


def ok(msg: str) -> None:
    print("  " + style(("[ok] " if ASCII else "✓ ") + msg, "green", bold=True))


def bad(msg: str) -> None:
    print("  " + style(("[x] " if ASCII else "✗ ") + msg, "red", bold=True))


def info(msg: str) -> None:
    print("  " + style(("[i] " if ASCII else "• ") + msg, "slate", dim=True))


def warn(msg: str) -> None:
    print("  " + style(("[!] " if ASCII else "! ") + msg, "amber", bold=True))


_SPIN = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
_SPIN_ASCII = ["|", "/", "-", "\\"]


def _spin_animate(msg: str, stop: threading.Event) -> None:
    frames = _SPIN_ASCII if ASCII else _SPIN
    i = 0
    while not stop.wait(0.12):
        line = "  " + frames[i % len(frames)] + " " + plain(msg)
        try:
            sys.stdout.write("\r" + style(line[:72], "slate"))
            sys.stdout.flush()
        except Exception:
            return
        i += 1


def spin(msg: str, fn, *args, **kwargs):
    if not getattr(sys.stdout, "isatty", lambda: False)():
        print("  " + style(msg + " ...", "slate", dim=True))
        return fn(*args, **kwargs)
    stop = threading.Event()
    t = threading.Thread(target=_spin_animate, args=(msg, stop), daemon=True)
    t.start()
    try:
        return fn(*args, **kwargs)
    finally:
        stop.set()
        t.join(timeout=1)
        try:
            sys.stdout.write("\r" + " " * 74 + "\r")
            sys.stdout.flush()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# PC-side networking helpers
# ---------------------------------------------------------------------------
def ip_towards(host: str) -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((host, 443))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return ""


def port_up(host: str, port: int, timeout: float = 0.8) -> bool:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            return s.connect_ex((host, port)) == 0
        finally:
            s.close()
    except Exception:
        return False


_CACHE: dict = {"t": 0.0, "ports": None, "t2": 0.0, "state": None}
# How long a device-state probe is reused for menu redraws, and the shortest
# age at which the end-of-loop refresh will re-run the (slow, ~10 modem AT call)
# probe.  Rapid menu navigation reuses the cache instead of re-probing each
# selection; mutating actions force their own refresh, so this only skews
# passive status freshness, never correctness.
STATE_TTL = 75.0
REFRESH_MIN_AGE = 12.0


def ports(cfg: Cfg, force: bool = False) -> dict:
    now = time.time()
    if not force and _CACHE["ports"] is not None and now - _CACHE["t"] < 8:
        return _CACHE["ports"]
    data = {"443": port_up(cfg.host, 443), "80": port_up(cfg.host, 80),
            "22": port_up(cfg.host, 22),
            "pc": ip_towards(cfg.host)}
    _CACHE.update(t=now, ports=data)
    return data


def dot(up: bool, label: str) -> str:
    glyph = ("*" if up else "o") if ASCII else ("●" if up else "○")
    return style(glyph + " " + label, "green" if up else "red")


def status_line(cfg: Cfg) -> None:
    p = ports(cfg)
    bits = [style("ODU ", "dim") + style(cfg.host, "white", bold=True)]
    if cfg.serial:
        bits.append(style(cfg.serial, "slate"))
    if cfg.note:
        bits.append(style(cfg.note, "violet"))
    bits += [dot(p["443"] or p["80"], "web"),
             dot(p["22"], ":22")]
    if p["pc"]:
        bits.append(style("PC ", "dim") + style(p["pc"], "white"))
    print("  " + style("  ·  ", "dim").join(bits))
    print()


# ---------------------------------------------------------------------------
# vendor web UI (stdlib only): login, SSH enable, reboot
# ---------------------------------------------------------------------------
class FormParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.forms = {}
        self.cur = None
        self.sel = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.cur = a.get("name") or a.get("id") or ("form%d" % len(self.forms))
            self.forms[self.cur] = {"fields": {}, "options": {}}
        elif self.cur is None:
            return
        elif tag == "input" and a.get("name"):
            t = (a.get("type") or "text").lower()
            if t in ("checkbox", "radio") and "checked" not in a:
                return
            if t in ("submit", "button", "image", "reset"):
                return
            self.forms[self.cur]["fields"][a["name"]] = a.get("value", "") or ""
        elif tag == "select" and a.get("name"):
            self.sel = a["name"]
            self.forms[self.cur]["options"][self.sel] = []
        elif tag == "option" and self.sel:
            val = a.get("value", "")
            self.forms[self.cur]["options"][self.sel].append(val)
            if "selected" in a:
                self.forms[self.cur]["fields"][self.sel] = val

    def handle_endtag(self, tag):
        if tag == "select" and self.sel and self.cur:
            f = self.forms[self.cur]
            if self.sel not in f["fields"] and f["options"][self.sel]:
                f["fields"][self.sel] = f["options"][self.sel][0]
            self.sel = None
        elif tag == "form":
            self.cur = None


def parse_ssh_form(html: str):
    p = FormParser()
    p.feed(html)
    if "RemMagSSH" in p.forms:
        return p.forms["RemMagSSH"]
    for f in p.forms.values():
        if any("ssh" in k.lower() for k in f["fields"]):
            return f
    return None


def parse_telnet_form(html: str):
    """Locate the vendor RemMagTELNET form on /cgi-bin/RemMagTELNET.cgi.

    Mirrors parse_ssh_form: prefer the named form, else any form that carries
    a telnet-looking field (TELNETAccessInterface, btntelnet1, txttelnetip*).
    """
    p = FormParser()
    p.feed(html)
    if "RemMagTELNET" in p.forms:
        return p.forms["RemMagTELNET"]
    for f in p.forms.values():
        if any("telnet" in k.lower() for k in f["fields"]):
            return f
    return None


class WebUI:
    """Minimal Zyxel web client: cookie jar + form posts, no requests needed."""

    def __init__(self, host: str, user: str = VENDOR_USER, password: str = "",
                 scheme: str = "http"):
        self.host = host
        self.user = user
        self.password = password
        self.scheme = scheme
        self.login_rejected = False
        self.cj = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.cj)]
        if scheme == "https":
            handlers.append(urllib.request.HTTPSHandler(
                context=ssl._create_unverified_context()))
        self.opener = urllib.request.build_opener(*handlers)

    def _url(self, path: str) -> str:
        return "%s://%s%s" % (self.scheme, self.host, path)

    def req(self, path: str, data: dict | None = None, ajax: bool = False,
            timeout: int = 15) -> str:
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(self._url(path), data=body)
        req.add_header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
        req.add_header("Referer", self._url("/cgi-bin/login.cgi"))
        if data is not None:
            req.add_header("Content-Type",
                           "application/x-www-form-urlencoded; charset=UTF-8")
        if ajax:
            req.add_header("X-Requested-With", "XMLHttpRequest")
        with self.opener.open(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")

    def cookie(self, name: str) -> str:
        for c in self.cj:
            if c.name == name:
                return c.value or ""
        return ""

    def login(self) -> bool:
        self.login_rejected = False
        page = self.req("/cgi-bin/login.cgi")
        m = re.search(r'id="id_SID_Reference"[^>]*value="([^"]+)"', page)
        if not m:
            if self.cookie("COOKIE_SESSION_KEY"):
                return True
            raise RuntimeError("login page did not expose the SID field")
        sid = m.group(1)
        pw_hash = hashlib.md5(("%s:%s" % (self.password, sid)).encode()).hexdigest()
        self.req("/cgi-bin/login.cgi", {
            "submitValue": "2",
            "LoginAccountValue": self.user,
            "LoginPasswordValue": pw_hash,
            "LoginSidValue": sid,
            "AURL": "login.cgi",
        }, ajax=True)
        if self.cookie("COOKIE_SESSION_KEY"):
            return True
        # The vendor login page was served and the credentials were refused.
        self.login_rejected = True
        return False

    def enable_ssh(self, interface: str = "LAN", port: int = 22) -> str:
        page = self.req("/cgi-bin/RemMagSSH.cgi")
        form = parse_ssh_form(page)
        if not form:
            raise RuntimeError("no SSH form on RemMagSSH.cgi")
        payload = dict(form["fields"])
        payload.update({
            "SSHAccessInterface": interface,
            "SSHservicePort": str(port),
            "RemMagSSH_H": "1",
        })
        self.req("/cgi-bin/RemMagSSH.cgi", payload, ajax=True)
        after = parse_ssh_form(self.req("/cgi-bin/RemMagSSH.cgi"))
        return (after or {}).get("fields", {}).get("SSHAccessInterface", "")

    def ssh_state(self) -> dict:
        form = parse_ssh_form(self.req("/cgi-bin/RemMagSSH.cgi"))
        return (form or {}).get("fields", {})

    def enable_telnet(self, interface: str = "LAN") -> str:
        """Enable the vendor telnet service through /cgi-bin/RemMagTELNET.cgi.

        Reproduces exactly the payload the vendor save JS posts: it sends
        RemMagTELNET_H=1, the preserved PageNum / Activate_H / Application_H
        hidden fields, the chosen TELNETAccessInterface, btntelnet1="all" with
        radioFlag="1" (any LAN host - no IP range restriction), all eight
        txttelnetip slots left at 0.0.0.0, and the activate radios
        (CommonActivateRDO=Yes / CommonDisActivateRDO=No).  TELNETservicePort
        is intentionally NOT posted - the vendor JS comments it out, so the
        device keeps its default console port.  Returns the interface the page
        reads back afterwards (for a read-back confirmation).
        """
        payload = self.telnet_payload(interface)
        self.req("/cgi-bin/RemMagTELNET.cgi", payload, ajax=True)
        after = parse_telnet_form(self.req("/cgi-bin/RemMagTELNET.cgi"))
        return (after or {}).get("fields", {}).get("TELNETAccessInterface", "")

    def telnet_state(self) -> dict:
        form = parse_telnet_form(self.req("/cgi-bin/RemMagTELNET.cgi"))
        return (form or {}).get("fields", {})

    def telnet_payload(self, interface: str = "LAN") -> dict:
        """Build the RemMagTELNET POST body from an already-fetched form.

        Split out from enable_telnet so the exact payload can be unit-tested
        and dry-run previewed without any live POST.  `interface` is the
        TELNETAccessInterface value (LAN / WAN / Both / Disable).
        """
        page = self.req("/cgi-bin/RemMagTELNET.cgi")
        form = parse_telnet_form(page)
        fields = dict(form["fields"]) if form else {}
        payload = {
            "RemMagTELNET_H": "1",
            "PageNum": fields.get("PageNum", "7"),
            "Activate_H": fields.get("Activate_H", ""),
            "Application_H": fields.get("Application_H", ""),
            "TELNETAccessInterface": interface,
            "btntelnet1": "all",
            "radioFlag": "1",
            "CommonDisActivateRDO": "No",
            "CommonActivateRDO": "Yes",
        }
        for i in range(1, 9):
            k = "txttelnetip%d" % i
            payload[k] = fields.get(k) or "0.0.0.0"
        return payload


def _page_input_value(page: str, elem_id: str) -> str:
    """Return the value= attribute of the tag whose id= is elem_id."""
    m = re.search(r'<[^>]*\bid=["\']%s["\'][^>]*>' % re.escape(elem_id),
                  page or "", re.I)
    if not m:
        return ""
    v = re.search(r'\bvalue=["\']([^"\']*)["\']', m.group(0), re.I)
    return v.group(1).strip() if v else ""


def auth_lock_remaining(host: str, timeout: float = 2.0) -> float:
    """Seconds left on the stock vendor auth lockout (0.0 = not locked).

    Stock Airtel firmware exposes ``id_Auth_Error`` (ON/OFF) and
    ``id_Auth_LockTime`` (countdown seconds) on /cgi-bin/login.cgi.  Failed
    SSH or web logins turn the lock ON for about 30 s; while it is active the
    dropbear KEX succeeds but authentication stalls with no reply, and every
    extra login attempt can extend the lock.  Any read error means "unknown",
    which is treated as unlocked so callers never hang on a missing web UI.
    """
    host = (host or "").strip()
    if not host:
        return 0.0
    page = ""
    for scheme in ("http", "https"):
        url = "%s://%s/cgi-bin/login.cgi" % (scheme, host)
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0"})
            if scheme == "https":
                opener = urllib.request.build_opener(
                    urllib.request.HTTPSHandler(
                        context=ssl._create_unverified_context()))
                with opener.open(req, timeout=timeout) as resp:
                    page = resp.read().decode("utf-8", "replace")
            else:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    page = resp.read().decode("utf-8", "replace")
        except (OSError, urllib.error.URLError, ValueError):
            page = ""
            continue
        if "id_Auth_Error" in page or "id_Auth_LockTime" in page:
            break
        page = ""
    if not page:
        return 0.0
    if _page_input_value(page, "id_Auth_Error").upper() != "ON":
        return 0.0
    raw = _page_input_value(page, "id_Auth_LockTime")
    try:
        remain = float(raw)
    except (TypeError, ValueError):
        remain = 0.0
    if remain <= 0.0:
        remain = 5.0
    return min(max(remain, 1.0), 120.0)


def wait_for_auth_unlock(host: str, max_wait: float = 45.0,
                         quiet: bool = True, label: str = "device") -> bool:
    """Block until the vendor auth lock expires; False on timeout."""
    started = time.monotonic()
    warned = False
    while True:
        remain = auth_lock_remaining(host)
        if remain <= 0.0:
            return True
        left = max_wait - (time.monotonic() - started)
        if left <= 0.0:
            return False
        if not warned and not quiet:
            info("%s auth lockout is active - waiting %.0fs before retrying"
                 % (label, remain))
            warned = True
        # The countdown page does not itself extend the lock, so a slow poll
        # is safe; wake earlier if the lock is about to expire.
        time.sleep(min(max(remain, 0.5) + 0.4, left, 8.0))


def web_login(cfg: Cfg, password: str | None = None) -> WebUI | None:
    pw = password if password is not None else (cfg.web_pass or cfg.serial)
    # Stock firmware serves the vendor UI on both 80 and 443.  Our dual-stack
    # deploy keeps only HTTPS 443 for the vendor UI (LuCI owns 80), so try both.
    # Never try the same secret twice: every rejected POST feeds the lockout.
    cands: list[str] = []
    for candidate in (pw, cfg.web_pass, cfg.serial):
        if candidate and candidate not in cands:
            cands.append(candidate)
    if not cands:
        return None
    lock_waits = 0
    for candidate in cands:
        for scheme in ("http", "https"):
            remain = auth_lock_remaining(cfg.host)
            if remain > 0.0:
                if lock_waits >= 2:
                    return None
                if not wait_for_auth_unlock(cfg.host, max_wait=min(
                        max(remain + 5.0, 10.0), 40.0), quiet=True,
                        label="web"):
                    return None
                lock_waits += 1
                if auth_lock_remaining(cfg.host) > 0.0:
                    # The lockout did not expire; do not feed it another POST.
                    return None
            api = WebUI(cfg.host, VENDOR_USER, candidate, scheme=scheme)
            try:
                if api.login():
                    cfg.web_pass = candidate
                    return api
                rejected = bool(getattr(api, "login_rejected", False))
            except (urllib.error.URLError, RuntimeError, OSError):
                rejected = False
            if rejected:
                # The vendor login page answered and refused the password;
                # the other scheme shares the same account, so do not spend
                # a second attempt (and another lockout) on it.
                break
    return None


# ---------------------------------------------------------------------------
# SSH runner (plink preferred, OpenSSH as fallback)
# ---------------------------------------------------------------------------
def find_exe(names: list[str], extra_paths: list[str] | None = None) -> str:
    for p in extra_paths or []:
        if os.path.isfile(p):
            return p
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return ""


def find_plink() -> str:
    return find_exe(["plink.exe", "plink"], [
        r"C:\Program Files\PuTTY\plink.exe",
        r"C:\Program Files (x86)\PuTTY\plink.exe",
        r"C:\Program Files\PuTTY\plink.exe",
    ])


def find_pscp() -> str:
    return find_exe(["pscp.exe", "pscp"], [
        r"C:\Program Files\PuTTY\pscp.exe",
        r"C:\Program Files (x86)\PuTTY\pscp.exe",
    ])


def hostkey_fingerprint(host: str, port: int = 22) -> str:
    """SHA256:... fingerprint in the format plink -hostkey accepts.

    A server can publish RSA, ECDSA and Ed25519 host keys at the same time.
    plink negotiates its own preferred key type, so always prefer the
    Ed25519/ECDSA fingerprints instead of blindly taking the first scan line
    (ssh-keyscan may list RSA first).
    """
    scan = find_exe(["ssh-keyscan.exe", "ssh-keyscan"])
    if scan:
        try:
            p = subprocess.run([scan, "-p", str(port), "-T", "10",
                                "-t", "rsa,ecdsa,ed25519", host],
                               capture_output=True, timeout=25)
            rows: list[tuple[int, str]] = []
            for line in (p.stdout or b"").decode("utf-8", "replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) < 3:
                    continue
                keytype = parts[1].lower()
                blob = base64.b64decode(parts[2])
                dig = base64.b64encode(
                    hashlib.sha256(blob).digest()).decode().rstrip("=")
                if keytype.startswith("ssh-ed25519"):
                    rank = 0
                elif keytype.startswith("ecdsa-"):
                    rank = 1
                elif keytype.startswith("ssh-rsa"):
                    rank = 2
                else:
                    rank = 3
                rows.append((rank, "SHA256:" + dig))
            if rows:
                rows.sort(key=lambda item: item[0])
                return rows[0][1]
        except (OSError, subprocess.SubprocessError, binascii.Error):
            pass
    return ""


def cmdsh_detected(out: str) -> bool:
    """True when text looks like the vendor CLI (cmdsh), not a POSIX shell."""
    txt = out or ""
    low = txt.lower()
    for k in ("unrecognized command", "unknown command", "invalid command",
              "can't find command", "cannot find command",
              "invalid parameter", "not a valid command", "cmdsh", "zysh"):
        if k in low:
            return True
    return bool(re.search(r"(?m)^\s{0,16}[A-Za-z0-9_.@()\-]{0,24}\s?>\s*$", txt))


class _PtyProc:
    """Non-blocking SSH session (plink -t / OpenSSH -T) with a reader thread.

    Used when we need to look at the login shell *before* feeding the script:
    a real shell answers a computed probe marker, while the Zyxel cmdsh CLI
    answers with "unrecognized command" / a CLI prompt.  A background reader
    keeps stdout drained so large stdin writes cannot deadlock the pipes.
    """

    def __init__(self, cmd: list[str], env: dict[str, str] | None = None,
                 cleanup_dir: str = ""):
        self._cleanup_dir = cleanup_dir
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, bufsize=0,
                                  env=env)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        if self.p.stdout is None:
            return
        try:
            fd = self.p.stdout.fileno()
        except (OSError, ValueError):
            return
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            with self._lock:
                self._buf.extend(chunk)

    def snapshot(self) -> int:
        with self._lock:
            return len(self._buf)

    def text(self) -> str:
        with self._lock:
            return bytes(self._buf).decode("utf-8", "replace")

    def text_since(self, off: int) -> str:
        with self._lock:
            return bytes(self._buf[off:]).decode("utf-8", "replace")

    def alive(self) -> bool:
        return self.p.poll() is None

    def send(self, data: bytes) -> bool:
        stream = self.p.stdin
        if stream is None:
            return False
        view = memoryview(data)
        try:
            while view:
                n = stream.write(view)
                if n is None:
                    break
                if n <= 0:
                    return False
                view = view[n:]
        except (OSError, ValueError):
            return False
        return True

    def send_paced(self, data: bytes, chunk: int = 512,
                   delay: float = 0.015) -> bool:
        """Feed stdin in small chunks with a brief gap between them.

        A single large write to the remote's canonical-mode PTY overflows its
        line-discipline input queue (~4 KB) before the remote shell can drain
        it, so bytes are silently dropped - which truncates a file (short
        wc -c) or loses a heredoc terminator (the write then hangs).  Sending
        in sub-buffer chunks and pausing lets the remote cat/printf keep up, so
        large or one-shot writes land intact.  Used for script bodies; short
        probes still use send().
        """
        stream = self.p.stdin
        if stream is None:
            return False
        mv = memoryview(data)
        total = len(data)
        i = 0
        try:
            while i < total:
                piece = mv[i:i + chunk]
                while piece:
                    n = stream.write(piece)
                    if n is None:
                        break
                    if n <= 0:
                        return False
                    piece = piece[n:]
                try:
                    stream.flush()
                except (OSError, ValueError):
                    pass
                i += chunk
                if i < total:
                    time.sleep(delay)
        except (OSError, ValueError):
            return False
        return True

    def close_stdin(self) -> None:
        try:
            if self.p.stdin is not None:
                self.p.stdin.close()
        except OSError:
            pass

    def drain(self, timeout: float = 0.6) -> None:
        self._reader.join(timeout)

    def stop(self) -> None:
        self.close_stdin()
        if self.p.poll() is None:
            try:
                self.p.terminate()
            except OSError:
                pass
            try:
                self.p.wait(timeout=0.8)
            except subprocess.TimeoutExpired:
                try:
                    self.p.kill()
                except OSError:
                    pass
                try:
                    self.p.wait(timeout=0.8)
                except subprocess.TimeoutExpired:
                    pass
        self.drain(0.3)
        try:
            if self.p.stdout is not None:
                self.p.stdout.close()
        except OSError:
            pass
        if self._cleanup_dir:
            try:
                shutil.rmtree(self._cleanup_dir, ignore_errors=True)
            except OSError:
                pass
            self._cleanup_dir = ""


CLI_ESCAPE_FAIL = ("vendor CLI (cmdsh) root shell escape failed. Run stage 1 > 7 "
                   "(telnet :2323 / vendor :23 recovery) or retry after the auth "
                   "lockout clears.")

# Verified root-shell injection for the stock vendor cmdsh on AOD4101ZY/NR7002
# LAN telnet :23 admin console.  `deviceinfo show file <arg>` validates the raw
# text, decodes C escapes (literal backslash + n -> newline), strips quotes and
# then passes the decoded arg unquoted to /bin/sh -c "ls <arg>".  The newline is
# not on cmdsh's metacharacter blocklist and separates `ls` from an interactive
# BusyBox ash `sh` running as root.  CMDSH_INJECT must contain the two literal
# ASCII characters backslash + n, not a Python newline.  (The SSH admin cmdsh
# scope is narrower and does not register `deviceinfo`; recovery via vendor
# telnet :23 rewrites /etc/passwd so later SSH logins are direct root shells.)
CMDSH_INJECT = 'deviceinfo show file "/proc/version\\nsh"'


class SSH:
    # Hidden `sh` first (older firmware drops straight to a root shell; newer
    # asks for a shell password).  Then visible CLI commands whose arguments
    # are passed to /bin/sh unsanitized: `; sh` / `|| sh` starts an interactive
    # shell that is not gated by the hidden-command shell password.
    #
    # The verified quoted-newline `deviceinfo` injection (CMDSH_INJECT) does
    # NOT apply here: the stock SSH admin cmdsh exposes a much narrower command
    # scope where `deviceinfo` itself is "Can't find command".  It works on the
    # vendor LAN telnet :23 cmdsh console, so stage 1 recovery uses that path
    # (see open_vendor_telnet_root / recover_ssh_via_vendor_telnet).
    ESCAPE_CANDS = (
        "sh",
        "tftp -h || sh",
        "ps;sh",
        "cat /etc/passwd;sh",
        "ping -c 1 127.0.0.1;sh",
        "ping -c 1 127.0.0.1 && sh",
        "pwd;sh",
        "ifconfig;sh",
        "wlctl;sh",
    )

    def __init__(self, cfg: Cfg):
        self.cfg = cfg
        self.last_error = ""
        self.last_error_kind = ""
        override = (getattr(cfg, "_ssh_tool_override", "") or "").strip().lower()
        pref = override or (cfg.ssh_tool or "auto").strip().lower()
        self.plink = find_plink() if pref in ("", "auto", "plink") else ""
        self.ssh = find_exe(["ssh.exe", "ssh"]) if pref in ("", "auto", "ssh") else ""
        self.tool = "plink" if self.plink else ("ssh" if self.ssh else "")

    def available(self) -> bool:
        return bool(self.tool)

    def password(self) -> str:
        cfg = self.cfg
        # Stock firmware logs in as admin with the web UI password (serial).
        # A custom root_pass is only a fallback unless the saved user is root,
        # otherwise the first probe burns a failed auth and trips the lockout.
        if (cfg.login_user or cfg.user or "admin").lower() == "root":
            return (cfg.login_pass or cfg.root_pass or cfg.web_pass
                    or cfg.serial or "")
        return (cfg.login_pass or cfg.web_pass or cfg.serial
                or cfg.root_pass or "")

    def user_name(self) -> str:
        return self.cfg.login_user or self.cfg.user or "root"

    def _plink_cmd(self, user: str, port: int) -> list[str]:
        # The stock dropbear accepts an interactive PTY session but rejects
        # SSH "exec" (no command + -T).  -t allocates the PTY and commands are
        # fed on stdin.  Depending on the firmware the account's login shell
        # may be a real /bin/sh or the restricted vendor CLI (cmdsh); SSH.run
        # detects cmdsh and escapes it to a root shell when needed.
        cmd = [self.plink, "-ssh", "-batch", "-t", "-pw",
               self.password(), "-P", str(port)]
        if self.cfg.hostkey:
            cmd += ["-hostkey", self.cfg.hostkey]
        cmd.append("%s@%s" % (user, self.cfg.host))
        return cmd

    def _ssh_cmd(self, user: str, port: int, use_askpass: bool = False) -> list[str]:
        null_hosts = "NUL" if os.name == "nt" else "/dev/null"
        cmd = [self.ssh, "-p", str(port), "-T",
               "-o", "StrictHostKeyChecking=no",
               "-o", "UserKnownHostsFile=%s" % null_hosts,
               "-o", "ConnectTimeout=8",
               "-o", "LogLevel=ERROR"]
        if self.cfg.key:
            cmd += ["-o", "BatchMode=yes", "-i", self.cfg.key]
        elif use_askpass:
            cmd += ["-o", "NumberOfPasswordPrompts=1",
                    "-o", "PubkeyAuthentication=no"]
        else:
            cmd += ["-o", "BatchMode=yes"]
        cmd.append("%s@%s" % (user, self.cfg.host))
        return cmd

    def _base_cmd(self, user: str, port: int) -> list[str]:
        return (self._plink_cmd(user, port) if self.tool == "plink"
                else self._ssh_cmd(user, port))

    def _open_proc(self, user: str, port: int) -> _PtyProc:
        """Open an SSH session, feeding OpenSSH a password when needed.

        Stock Dropbear accepts an interactive session, but OpenSSH cannot
        prompt for a password through piped stdin.  On Windows/Linux OpenSSH
        therefore gets SSH_ASKPASS pointing at a one-shot helper that prints
        the password from a private temp directory; the directory is removed
        when the session stops.  Key auth and plink keep their normal path.
        """
        if self.tool == "plink":
            return _PtyProc(self._base_cmd(user, port))
        pw = self.password()
        if pw and not self.cfg.key:
            td = tempfile.mkdtemp(prefix="zf_ap_")
            try:
                pw_path = os.path.join(td, "pw.txt")
                with open(pw_path, "wb") as fh:
                    fh.write((pw + "\n").encode("utf-8"))
                if os.name == "nt":
                    ap_path = os.path.join(td, "askpass.cmd")
                    with open(ap_path, "wb") as fh:
                        fh.write(b'@echo off\r\ntype "%~dp0pw.txt"\r\n')
                else:
                    os.chmod(pw_path, 0o600)
                    ap_path = os.path.join(td, "askpass.sh")
                    with open(ap_path, "wb") as fh:
                        fh.write(('#!/bin/sh\ncat "%s"\n' % pw_path).encode("utf-8"))
                    os.chmod(ap_path, 0o700)
                env = os.environ.copy()
                env["SSH_ASKPASS"] = ap_path
                env["SSH_ASKPASS_REQUIRE"] = "force"
                env.setdefault("DISPLAY", "1")
                return _PtyProc(self._ssh_cmd(user, port, use_askpass=True),
                                env=env, cleanup_dir=td)
            except Exception:
                shutil.rmtree(td, ignore_errors=True)
                raise
        return _PtyProc(self._ssh_cmd(user, port, use_askpass=False))

    @staticmethod
    def _clean(out: str) -> str:
        """Remove ANSI/OSC noise from PTY output and normalise line endings."""
        out = re.sub(r"\x1b\][^\x07]*\x07", "", out or "")
        out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
        return out.replace("\r\n", "\n").replace("\r", "\n")

    def _mode_key(self, user: str, port: int) -> tuple:
        return (self.tool, self.cfg.host, port, user, self.password())

    def _cached_cli(self, key: tuple) -> bool:
        # Runtime-only cache on cfg: new connections keep landing in cmdsh.
        cache = getattr(self.cfg, "_cli_mode", None)
        if not isinstance(cache, dict):
            cache = {}
            self.cfg._cli_mode = cache
        exp = cache.get(key, 0.0)
        if exp and time.monotonic() < exp:
            return True
        cache.pop(key, None)
        return False

    def _remember_cli(self, key: tuple) -> None:
        cache = getattr(self.cfg, "_cli_mode", None)
        if not isinstance(cache, dict):
            cache = {}
            self.cfg._cli_mode = cache
        cache[key] = time.monotonic() + 120.0

    def in_cmdsh(self) -> bool:
        """True when recent sessions for this login landed in the vendor CLI."""
        return self._cached_cli(self._mode_key(self.user_name(),
                                               self.cfg.port or 22))

    @staticmethod
    def _strip_probe(out: str, probe: str, marker: str) -> str:
        keep = []
        for line in out.splitlines(keepends=True):
            s = line.strip()
            if s == marker or s == probe or s.endswith(probe):
                continue
            keep.append(line)
        return "".join(keep)

    def _pty_attempt(self, user: str, port: int, data: str,
                     deadline: float) -> tuple[str, int, str]:
        """Try a normal login shell first; detect cmdsh before sending data."""
        tok = _marker_token()
        probe = '_ZFP=ZF_%s; echo "${_ZFP}_SHQ"' % tok
        marker = "ZF_%s_SHQ" % tok
        try:
            ps = self._open_proc(user, port)
        except OSError as exc:
            return "error", 1, str(exc)
        rc = 1
        try:
            if not ps.send((probe + "\n").encode("utf-8")):
                return "error", 1, (ps.text().strip()
                                    or "could not write to the SSH session")
            start = time.monotonic()
            probe_budget = min(8.0, max(3.0, deadline - start - 1.0))
            while True:
                txt = ps.text()
                if marker in txt:
                    break
                if cmdsh_detected(txt):
                    return "cli", 1, self._clean(txt)
                if not ps.alive():
                    ps.drain(0.5)
                    txt = ps.text()
                    if marker in txt:
                        break
                    out = self._clean(txt)
                    if "host key" in txt.lower():
                        return "hostkey", 1, out
                    if ps.p.returncode == 0 and not ssh_auth_failed(txt):
                        # Login succeeded but the probe never ran as shell.
                        return "cli", 1, out
                    return "error", 1, (out.strip() or
                                        "SSH session closed (rc %s)"
                                        % ps.p.returncode)
                if time.monotonic() - start > probe_budget:
                    out = self._clean(txt)
                    if cmdsh_detected(txt):
                        return "cli", 1, out
                    reason = ("SSH login timed out after %ss (no auth reply)"
                              % int(probe_budget))
                    if out.strip():
                        return "error", 1, out.strip() + "\n" + reason
                    return "error", 1, reason
                time.sleep(0.04)
            # Real shell confirmed: send the script body and wait for exit.
            body = data.encode("utf-8")

            def _feed() -> None:
                try:
                    ps.send_paced(body)
                finally:
                    ps.close_stdin()

            threading.Thread(target=_feed, daemon=True).start()
            while ps.alive() and time.monotonic() < deadline:
                time.sleep(0.05)
            if ps.alive():
                out = self._clean(ps.text())
                return "error", 1, (out + "\ntimeout after %ss"
                                    % int(deadline - start))
            ps.drain(0.6)
            out = self._clean(ps.text())
            rc = ps.p.returncode if ps.p.returncode is not None else 1
        finally:
            ps.stop()
        return "shell", rc, self._strip_probe(out, probe, marker)

    def _exec_escaped(self, ps: _PtyProc, data: str,
                      deadline: float) -> tuple[str, int, str]:
        """Run the script in the escaped root shell via a temp file.

        A heredoc writes the body to /tmp and runs it in a child sh, so even
        scripts containing early ``exit 0`` guards finish normally and report
        their exit status + computed done marker back to the interactive shell.
        """
        tok = _marker_token()
        edelim = "ZF_EOF_%s" % tok
        rpath = "/tmp/zf_run_%s.sh" % tok
        body = data if data.endswith("\n") else data + "\n"
        wrapper = (
            "cat > %s <<'%s'\n"
            "%s"
            "%s\n"
            "export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin\n"
            "sh %s\n"
            "_ZFRC=$?\n"
            "rm -f %s\n"
            'echo "ZF_%s_EXIT=${_ZFRC}"\n'
            "_ZFD=ZF_%s\n"
            'echo "${_ZFD}_DONE"\n'
        ) % (rpath, edelim, body, edelim, rpath, rpath, tok, tok)
        off = ps.snapshot()
        payload = wrapper.encode("utf-8")

        def _feed() -> None:
            try:
                ps.send_paced(payload)
            finally:
                ps.close_stdin()

        threading.Thread(target=_feed, daemon=True).start()
        done_marker = "ZF_%s_DONE" % tok
        exited = False
        while time.monotonic() < deadline:
            if done_marker in ps.text_since(off):
                break
            if not ps.alive():
                exited = True
                break
            time.sleep(0.05)
        if not exited:
            ps.drain(0.3)
        txt = self._clean(ps.text_since(off))
        if done_marker not in txt:
            return "ran", 1, txt
        m = re.findall(r"ZF_%s_EXIT=(\d+)" % tok, txt)
        rc = int(m[-1]) if m else 0
        return "ran", rc, txt

    def _run_cmdsh(self, user: str, port: int, data: str,
                   timeout_f: float) -> tuple[str, int, str]:
        """Open a root shell from the vendor CLI, then run the script in it.

        Tries hidden ``sh`` first (one login-password attempt if it asks for
        a shell password), then legacy visible commands whose arguments reach
        a shell (``; sh`` / ``|| sh`` injection).  A shell is only accepted
        after it answers a computed marker; no session transcript is ever
        returned to the user.  The verified quoted-newline injection is not
        available in this SSH admin cmdsh scope - use the vendor telnet :23
        recovery for that.
        """
        esc_deadline = time.monotonic() + min(15.0, max(6.0, timeout_f - 2.0))
        saw_prompt = False
        for cand in self.ESCAPE_CANDS:
            if time.monotonic() > esc_deadline - 1.6:
                break
            try:
                ps = self._open_proc(user, port)
            except OSError:
                return "unreachable", 1, CLI_ESCAPE_FAIL

            def _settle(off2: int, max_wait: float) -> None:
                t = time.monotonic()
                last = ps.snapshot()
                changed = t
                while ps.alive() and time.monotonic() - t < max_wait:
                    cur = ps.snapshot()
                    if cur != last:
                        last = cur
                        changed = time.monotonic()
                    elif cur > off2 and time.monotonic() - changed > 0.18:
                        break
                    time.sleep(0.03)

            try:
                # Wait for the CLI banner/prompt.  plink prints its own
                # "Using username" banner before authentication finishes, so
                # ignore that line and wait for the device to answer + settle.
                # A slow banner still gets the candidate after the wait; PTYs
                # buffer stdin until the CLI reads it.
                t0 = time.monotonic()
                last_sz = -1
                changed_at = t0
                saw_meaningful = False
                prompt_max = min(5.0, max(0.5, esc_deadline - t0 - 2.0))
                while (ps.alive() and time.monotonic() - t0 < prompt_max
                       and time.monotonic() < esc_deadline - 1.6):
                    txt = ps.text()
                    meaningful = re.sub(
                        r"(?im)^\s*using username[^\n]*\n?", "", txt).strip()
                    if meaningful:
                        saw_meaningful = True
                        sz = ps.snapshot()
                        if sz != last_sz:
                            last_sz = sz
                            changed_at = time.monotonic()
                        elif time.monotonic() - changed_at > 0.2:
                            break
                    time.sleep(0.03)
                if not ps.alive():
                    ps.drain(0.4)
                    txt = ps.text()
                    if ssh_auth_failed(txt) or "host key" in txt.lower():
                        return "unreachable", 1, CLI_ESCAPE_FAIL
                    continue
                if not saw_meaningful:
                    if saw_prompt:
                        # Login already reached the cmdsh prompt earlier in
                        # this call; a later re-connect that stays silent is a
                        # failed shell escape, not a wrong password/lockout.
                        return "escape", 1, (
                            CLI_ESCAPE_FAIL + "\n"
                            "login reached the vendor CLI but no cmdsh prompt "
                            "arrived on the next escape session")
                    # KEX/user banner arrived but the device never sent a
                    # prompt: same auth-lockout stall as _pty_attempt.  Do not
                    # spray the remaining escape candidates at a locked unit.
                    return "noreply", 1, (
                        "SSH login gave no prompt or auth reply "
                        "(vendor auth lockout / busy dropbear?)")
                saw_prompt = True
                off = ps.snapshot()
                ps.send((cand + "\n").encode("utf-8"))
                _settle(off, min(2.0, max(0.4,
                                        esc_deadline - time.monotonic() - 1.0)))
                if not ps.alive():
                    continue
                delta = ps.text_since(off)
                dlow = delta.lower()
                if any(k in dlow for k in ("unrecognized command",
                                           "unknown command",
                                           "invalid command",
                                           "can't find command",
                                           "cannot find command")):
                    continue
                if cand == "sh" and ("password" in dlow or "passwd" in dlow):
                    # Hidden 'sh' wants a shell password: try the current SSH
                    # login password once; abort immediately if it is rejected
                    # (a repeated prompt must not loop here).
                    pw = self.password()
                    if not pw:
                        continue
                    off2 = ps.snapshot()
                    ps.send((pw + "\n").encode("utf-8"))
                    _settle(off2, min(1.2, max(0.4,
                                            esc_deadline - time.monotonic() - 0.8)))
                    if not ps.alive():
                        continue
                    d2 = ps.text_since(off2).lower()
                    if ("password" in d2 or "passwd" in d2
                            or any(k in d2 for k in (
                                "incorrect", "invalid", "wrong", "denied",
                                "failed", "failure", "error", "again"))):
                        continue
                # Verify it is a real shell with a computed marker.
                tok = _marker_token()
                probe = '_ZFP=ZF_%s; echo "${_ZFP}_SHOK"' % tok
                marker = "ZF_%s_SHOK" % tok
                off3 = ps.snapshot()
                ps.send((probe + "\n").encode("utf-8"))
                t2 = time.monotonic()
                ok = False
                wait_ok = min(2.5, max(0.6, esc_deadline - t2 - 0.3))
                while time.monotonic() - t2 < wait_ok:
                    seg = ps.text_since(off3)
                    if marker in seg:
                        ok = True
                        break
                    if not ps.alive():
                        break
                    slow = seg.lower()
                    if any(k in slow for k in ("unrecognized command",
                                               "unknown command",
                                               "invalid command",
                                               "can't find command",
                                               "cannot find command")):
                        break
                    time.sleep(0.03)
                if not ok:
                    continue
                return self._exec_escaped(ps, data,
                                          time.monotonic() + timeout_f)
            finally:
                ps.stop()
        return "unreachable", 1, CLI_ESCAPE_FAIL

    def _auto_tool(self) -> bool:
        override = (getattr(self.cfg, "_ssh_tool_override", "") or "").strip()
        return (not override
                and (self.cfg.ssh_tool or "auto").strip().lower() in ("", "auto"))

    def _can_openssh_fallback(self, out: str) -> bool:
        """OpenSSH fallback is only for pre-login tool failures on 'auto'.

        Never retry after a password rejection (that extends the vendor auth
        lockout) and never re-run a command after a transport drop, because the
        device may already have executed part of it.
        """
        if self.tool != "plink" or not self._auto_tool():
            return False
        if ssh_auth_failed(out):
            return False
        kind = ssh_failure_kind(out)
        low = (out or "").lower()
        if kind == "hostkey":
            return True
        if kind == "transport" and any(k in low for k in (
                "connection refused", "network error", "unable to connect",
                "no route to host", "connection failed")):
            return True
        return False

    def _openssh_fallback(self, script: str, timeout: int,
                          user: str) -> tuple[int, str] | None:
        saved = getattr(self.cfg, "_ssh_tool_override", "")
        self.cfg._ssh_tool_override = "ssh"
        try:
            alt = SSH(self.cfg)
            if not alt.available():
                self.cfg._ssh_tool_override = saved
                return None
            rc2, out2 = alt.run(script, timeout=timeout, user=user)
            if rc2 == 0:
                return rc2, out2
        except (OSError, RuntimeError):
            pass
        self.cfg._ssh_tool_override = saved
        return None

    def run(self, script: str, timeout: int = 120,
            user: str | None = None) -> tuple[int, str]:
        user = user or self.user_name()
        data = ("export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin\n"
                + script.replace("\r\n", "\n"))
        if not data.endswith("\n"):
            data += "\n"
        # PTY sessions must be closed explicitly or plink waits for the pty.
        if not re.search(r"(?m)^\s*exit(?:\s+\d+)?\s*$", data):
            data += "exit 0\n"
        if self.cfg.dry:
            print("  " + style("[dry-run] ", "amber", bold=True)
                  + style("ssh %s@%s <<script" % (user, self.cfg.host), "slate"))
            for line in data.splitlines():
                print("    " + style(redact_key_text(line), "dim"))
            return 0, ""
        if not self.tool:
            return 1, "neither plink.exe nor ssh.exe found on PATH"
        port = self.cfg.port or 22
        timeout_f = max(5.0, float(timeout))
        key = self._mode_key(user, port)
        if self._cached_cli(key):
            status, rc, out = self._run_cmdsh(user, port, data, timeout_f)
            if status == "ran":
                return rc, out
            if status == "noreply":
                return 1, out
            # The login shell may have been repaired since (BOOTSTRAP/telnet).
            cache = getattr(self.cfg, "_cli_mode", None)
            if isinstance(cache, dict):
                cache.pop(key, None)
        hostkey_tried = False
        while True:
            deadline = time.monotonic() + timeout_f
            mode, rc, out = self._pty_attempt(user, port, data, deadline)
            if mode == "hostkey" and self.tool == "plink" and not hostkey_tried:
                hostkey_tried = True
                # Learn/refresh even when a hostkey is already saved: a stale
                # saved fingerprint must not lock the tool out of a unit that
                # was reflashed or got a fresh host key.
                fp = hostkey_fingerprint(self.cfg.host, port)
                if fp and fp != self.cfg.hostkey:
                    self.cfg.hostkey = fp
                    save_config(self.cfg)
                    continue
            if mode == "cli":
                status, rc, out = self._run_cmdsh(user, port, data, timeout_f)
                if status == "ran":
                    self._remember_cli(key)
                    return rc, out
                if status == "noreply":
                    return 1, out
                return 1, CLI_ESCAPE_FAIL
            if rc != 0 and self._can_openssh_fallback(out):
                alt = self._openssh_fallback(script, timeout, user)
                if alt is not None:
                    return alt
            return rc, out

    def _check(self, timeout: int = 25) -> bool:
        """One login test; computed marker so a PTY echo cannot fake success."""
        if self.cfg.dry:
            return True
        self.last_error = ""
        self.last_error_kind = ""
        tok = _marker_token()
        rc, out = self.run(
            "M=ZF_%s\necho \"${M}_READY\"\nexit 0\n" % tok, timeout=timeout)
        if rc == 0 and re.search(r"ZF_%s_READY\b" % tok, out or ""):
            return True
        self.last_error = ssh_error_line(out, self.user_name(), self.cfg.host)
        self.last_error_kind = ssh_failure_kind(out)
        return False

    def check(self, timeout: int = 25) -> bool:
        """Verify the saved login and re-probe known accounts if it fails."""
        if self.cfg.dry:
            return True
        ok, _ = _check_saved_login(self.cfg, timeout=timeout, ssh=self)
        if ok:
            self.cfg._login_fail_at = 0.0
            return True
        now = time.monotonic()
        if (self.cfg._login_fail_at
                and now - self.cfg._login_fail_at < LOGIN_RETRY_PAUSE):
            return False
        found = ssh_login_probe(self.cfg, attempts=1, quiet=True)
        if not found:
            self.cfg._login_fail_at = time.monotonic()
        return bool(found)


class TelnetShell:
    """Minimal telnet client for the BOOTSTRAP root shell on :2323 and the
    stock vendor cmdsh console on :23 (used for the newline-injection root
    shell recovery).

    No third-party telnet binary is needed: raw TCP, IAC negotiation stripped,
    commands are sent in small chunks so the PTY input buffer cannot overflow,
    and markers are computed by the shell (PTY echo cannot fake them).
    """

    IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240

    def __init__(self, host: str, port: int = TELNET_PORT,
                 timeout: float = 8.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self._clean = bytearray()
        self._state = 0
        self._cmd = 0

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port),
                                             timeout=self.timeout)
        self.sock.settimeout(0.25)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def __enter__(self) -> "TelnetShell":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def text(self) -> str:
        return (bytes(self._clean).decode("utf-8", "replace")
                .replace("\r\n", "\n").replace("\r", "\n"))

    def since(self, offset: int) -> str:
        """Decoded text received after a snapshot of len(self._clean)."""
        return (bytes(self._clean[offset:]).decode("utf-8", "replace")
                .replace("\r\n", "\n").replace("\r", "\n"))

    def _send(self, data: bytes) -> None:
        if self.sock is None:
            return
        try:
            self.sock.sendall(data)
        except OSError:
            pass

    def _respond(self, cmd: int, opt: int) -> None:
        # Refuse local options (the shell does not need NAWS/TTYPE), accept
        # server-side echo/suppress-go-ahead so it stops asking.
        if cmd == self.DO:
            self._send(bytes((self.IAC, self.WONT, opt)))
        elif cmd == self.WILL:
            reply = self.DO if opt in (1, 3) else self.DONT
            self._send(bytes((self.IAC, reply, opt)))

    def _feed(self, data: bytes) -> None:
        for b in data:
            st = self._state
            if st == 0:
                if b == self.IAC:
                    self._state = 1
                else:
                    self._clean.append(b)
            elif st == 1:
                if b == self.IAC:
                    self._clean.append(b)
                    self._state = 0
                elif b in (self.WILL, self.WONT, self.DO, self.DONT):
                    self._cmd = b
                    self._state = 2
                elif b == self.SB:
                    self._state = 3
                else:
                    self._state = 0
            elif st == 2:
                self._respond(self._cmd, b)
                self._state = 0
            elif st == 3:
                if b == self.IAC:
                    self._state = 4
            elif st == 4:
                self._state = 0 if b == self.SE else (3 if b != self.IAC else 4)

    def _read(self, wait: float = 0.2) -> bool:
        """Read for up to ``wait`` seconds; return False on EOF/close."""
        if self.sock is None:
            return False
        end = time.monotonic() + max(0.0, wait)
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return True
            self.sock.settimeout(max(0.02, min(0.2, left)))
            try:
                data = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return False
            if not data:
                return False
            self._feed(data)

    def wait_ready(self, tok: str, timeout: float = 12.0) -> bool:
        pattern = r"ZF_%s_READY\b" % tok
        probe = ('M=ZF_%s; echo "${M}_READY"\r\n' % tok).encode("ascii")
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self._send(probe)
            stop = min(end, time.monotonic() + 0.4)
            while time.monotonic() < stop:
                alive = self._read(0.1)
                if re.search(pattern, self.text):
                    return True
                if not alive:
                    return False
            if re.search(pattern, self.text):
                return True
        return bool(re.search(pattern, self.text))

    def run_script(self, script: str, done_marker: str,
                   timeout: float = 20.0) -> str:
        data = script.replace("\r\n", "\n").replace("\r", "\n")
        lines = data.split("\n")
        buf = bytearray()
        for line in lines:
            buf += (line + "\r\n").encode("utf-8")
            if len(buf) >= 400:
                self._send(bytes(buf))
                buf = bytearray()
                self._read(0.03)
        if buf:
            self._send(bytes(buf))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            alive = self._read(0.2)
            if done_marker in self.text:
                self._read(0.1)
                break
            if not alive:
                break
        return self.text


def _telnet_wait_re(sh: TelnetShell, pattern: str, since: int,
                    budget: float) -> bool:
    """Read until ``pattern`` matches the text since ``since`` or time ends."""
    rx = re.compile(pattern, re.I)
    end = time.monotonic() + max(0.1, budget)
    while True:
        if rx.search(sh.since(since)):
            return True
        if time.monotonic() >= end:
            return False
        if not sh._read(0.12):
            return bool(rx.search(sh.since(since)))


def open_vendor_telnet_root(cfg: Cfg) -> "TelnetShell | None":
    """Open a root shell through the stock vendor telnet :23 admin/cmdsh login.

    Stock firmware serves the admin console on LAN telnet :23.  Depending on
    the firmware state the login lands either directly in a root BusyBox ash
    shell (``admin@AOD4101ZY:~#``) or in the vendor cmdsh CLI (``>``).  In the
    cmdsh case the verified quoted-newline `deviceinfo show file` injection
    starts an interactive root ash shell.  Either way the shell is accepted
    only after it answers a computed root marker (uid 0).  One login attempt
    uses the saved web UI password (serial fallback).  Returns the open shell
    (caller closes it) or None.  Transcripts (and the password) are never
    printed.
    """
    pw = cfg.web_pass or cfg.serial
    if not pw:
        bad("no web UI password saved for the vendor telnet :%d login"
            % VENDOR_TELNET_PORT)
        info("set it in [A] (Device IP / serial / passwords)")
        return None
    sh = TelnetShell(cfg.host, VENDOR_TELNET_PORT, timeout=8.0)
    try:
        sh.connect()
    except OSError as exc:
        bad("vendor telnet :%d failed: %s" % (VENDOR_TELNET_PORT, exc))
        sh.close()
        return None
    try:
        if not _telnet_wait_re(sh, r"login:\s*$", 0, 5.0):
            bad("vendor telnet :%d did not show a login prompt"
                % VENDOR_TELNET_PORT)
            sh.close()
            return None
        sh._send((VENDOR_USER + "\r\n").encode("ascii"))
        off = len(sh._clean)
        if not _telnet_wait_re(sh, r"password:\s*$", off, 5.0):
            bad("vendor telnet :%d did not ask for the admin password"
                % VENDOR_TELNET_PORT)
            sh.close()
            return None
        sh._send((pw + "\r\n").encode("utf-8"))
        off = len(sh._clean)
        state = ""
        end = time.monotonic() + 8.0
        while time.monotonic() < end:
            txt = sh.since(off)
            low = txt.lower()
            if any(k in low for k in (
                    "incorrect", "invalid password", "login failed",
                    "authentication failed", "denied")):
                state = "denied"
                break
            if re.search(r"(?:^|\n)>\s*$", txt):
                state = "cmdsh"
                break
            if re.search(r"(?:^|\n)[^\n]*[#$] $", txt):
                state = "shell"
                break
            if not sh._read(0.12):
                txt = sh.since(off)
                if re.search(r"(?:^|\n)>\s*$", txt):
                    state = "cmdsh"
                elif re.search(r"(?:^|\n)[^\n]*[#$] $", txt):
                    state = "shell"
                elif any(k in txt.lower() for k in (
                        "incorrect", "invalid password", "login failed",
                        "authentication failed", "denied")):
                    state = "denied"
                break
        if state not in ("cmdsh", "shell"):
            if state == "denied":
                bad("vendor telnet :%d rejected admin + the saved web UI "
                    "password" % VENDOR_TELNET_PORT)
            else:
                bad("vendor telnet :%d connected, but the admin console "
                    "prompt did not answer" % VENDOR_TELNET_PORT)
            sh.close()
            return None
        if state == "cmdsh":
            # Verified injection: literal backslash-n inside the quotes is
            # decoded by cmdsh to a newline that separates `ls /proc/version`
            # from `sh`.
            sh._send((CMDSH_INJECT + "\r\n").encode("ascii"))
            off_inj = len(sh._clean)
            end = time.monotonic() + 3.5
            while time.monotonic() < end:
                if re.search(r"(?:^|\n)[^\n]*[#$] $", sh.since(off_inj)):
                    break
                if not sh._read(0.12):
                    break
        # Computed marker from inside the root shell; echoes of the probe
        # contain ${M}/${U}, never the expanded ZF_<tok>_READY_0 text.
        tok = _marker_token()
        probe = ('M=ZF_%s; U=$(id -u 2>/dev/null); '
                 'echo "${M}_READY_${U}"\r\n' % tok)
        off_pr = len(sh._clean)
        sh._send(probe.encode("ascii"))
        rx_ready = re.compile(r"ZF_%s_READY_0\b" % tok)
        end = time.monotonic() + 5.0
        while time.monotonic() < end:
            if rx_ready.search(sh.since(off_pr)):
                return sh
            if not sh._read(0.12):
                break
        if state == "cmdsh":
            bad("vendor telnet :%d cmdsh injection did not reach a root shell"
                % VENDOR_TELNET_PORT)
        else:
            bad("vendor telnet :%d admin shell is not root (uid not 0)"
                % VENDOR_TELNET_PORT)
        sh.close()
        return None
    except OSError as exc:
        bad("vendor telnet :%d failed: %s" % (VENDOR_TELNET_PORT, exc))
        sh.close()
        return None


LOGIN_RETRY_PAUSE = 12.0


def _marker_token() -> str:
    return binascii.hexlify(os.urandom(4)).decode("ascii").upper()


def ssh_auth_failed(out: str) -> bool:
    """True when plink/ssh output points at a rejected login, not a script error."""
    low = (out or "").lower()
    return any(k in low for k in (
        "access denied", "unable to authenticate",
        "no supported authentication", "authentication failed",
        "too many authentication failures", "permission denied"))


def ssh_failure_kind(out: str) -> str:
    """Classify a failed SSH transcript for safe diagnostics and retry logic."""
    low = (out or "").lower()
    if "no auth reply" in low or "auth lock" in low:
        return "no-auth-reply"
    if "host key" in low or "hostkey" in low:
        return "hostkey"
    if ssh_auth_failed(low):
        return "auth"
    if any(k in low for k in (
            "vendor cli (cmdsh)", "can't find command",
            "cannot find command", "unrecognized command",
            "unknown command", "invalid command")):
        return "cmdsh"
    if any(k in low for k in (
            "connection refused", "unable to connect", "network error",
            "no route to host", "connection reset", "connection closed",
            "closed by remote", "connection dropped")):
        return "transport"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    return "error"


def ssh_error_line(out: str, user: str = "", host: str = "") -> str:
    """Turn plink/OpenSSH noise into one short readable error."""
    txt = SSH._clean(out or "")
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    low = "\n".join(lines).lower()
    who = "%s@%s" % (user or "?", host) if host else (user or "SSH login")
    if "no auth reply" in low:
        return ("SSH login got no auth reply (device auth lockout / "
                "busy dropbear?)")
    if ssh_auth_failed(txt):
        return "%s rejected the password (SSH login failed)" % who
    if "host key" in low:
        return "SSH host key verification failed"
    if "connection refused" in low:
        return "SSH connection refused (port closed?)"
    if "timed out" in low or "timeout" in low:
        return "SSH connection timed out"
    if ("network error" in low or "connection reset" in low
            or "connection closed" in low or "closed by remote" in low):
        return "SSH connection dropped"
    keep = [l for l in lines if not l.lower().startswith("using username")]
    # Never echo a password line from a PTY transcript.
    keep = ["PW=***" if l.startswith("PW=") else l for l in keep]
    if not keep:
        if lines:
            # plink prints this banner on every connect; alone it means the
            # session never reached a shell (password rejected or closed).
            return "%s SSH login failed (no shell - password rejected?)" % who
        return "no output"
    cli_low = "\n".join(keep).lower()
    if any(k in cli_low for k in (
            "unrecognized command", "unknown command", "invalid command",
            "can't find command", "cannot find command", "vendor cli (cmdsh)")):
        for l in reversed(keep):
            if "vendor cli (cmdsh)" in l.lower():
                return l[:160]
        return "SSH landed in the vendor CLI (cmdsh) instead of a shell"
    return keep[-1][:160]


def _ssh_login_candidates(cfg: Cfg) -> list[tuple[str, str, str]]:
    """Ordered (user, password, safe label) SSH login candidates.

    Saved working login first, then the stock admin + web UI password and
    admin + serial logins, and only then custom/previous root passwords.
    Duplicate (user, password) pairs are dropped so a failed probe never
    repeats the same wrong secret and extends the stock auth lockout.
    """
    cands: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(user: str, pw: str, label: str) -> None:
        user = (user or "").strip()
        if not user or not pw:
            return
        key = (user, pw)
        if key in seen:
            return
        seen.add(key)
        cands.append((user, pw, label))

    saved_user = (cfg.login_user or "").strip() or "admin"
    add(saved_user, cfg.login_pass, "saved SSH login")
    add("admin", cfg.web_pass, "web UI password")
    add("admin", cfg.serial, "serial number")
    if cfg._old_web_pass:
        add("admin", cfg._old_web_pass, "previous web password")
    if cfg._old_login_pass:
        add(cfg._old_login_user or saved_user, cfg._old_login_pass,
            "previous SSH login")
        add("admin", cfg._old_login_pass, "previous SSH login")
    add(saved_user, cfg.root_pass, "root password")
    add("admin", cfg.root_pass, "root password")
    add(cfg.user or "admin", cfg.root_pass, "root password")
    add("root", cfg.root_pass, "root password")
    if cfg._old_root_pass:
        add(saved_user, cfg._old_root_pass, "previous root password")
        add("admin", cfg._old_root_pass, "previous root password")
        add("root", cfg._old_root_pass, "previous root password")
    add("root", cfg.web_pass, "web UI password")
    add("root", cfg.serial, "serial number")
    add("root", cfg.login_pass, "saved SSH login")
    return cands


def _check_saved_login(cfg: Cfg, timeout: int = 16,
                       ssh: "SSH | None" = None) -> tuple[bool, "SSH"]:
    """Check the saved login, waiting out a known auth lock and retrying once."""
    s = ssh or SSH(cfg)
    if s._check(timeout=timeout):
        return True, s
    if getattr(s, "last_error_kind", "") in ("no-auth-reply", "timeout"):
        remain = auth_lock_remaining(cfg.host)
        if remain > 0.0:
            if wait_for_auth_unlock(cfg.host, max_wait=min(
                    max(remain + 5.0, 10.0), 45.0), quiet=True, label="SSH"):
                if s._check(timeout=timeout):
                    return True, s
    return False, s


def ssh_login_probe(cfg: Cfg, attempts: int = 1,
                    quiet: bool = False) -> tuple[str, str] | None:
    """Find the account that logs in: stock firmware uses admin + web password.

    The saved login and the stock admin + web/serial login are tried before
    any custom root password, duplicates are skipped, and the vendor auth
    lockout (failed logins pause SSH/web auth for ~30 s) is waited out rather
    than hammered.  A no-reply/timeout attempt retries the same credentials;
    a cmdsh-escape or hostkey failure stops the probe immediately.
    """
    port = cfg.port or 22
    cfg._probe_error = ""
    cfg._probe_errors = []
    cfg._probe_error_kind = ""
    cfg._probe_error_shown = ""
    if not port_up(cfg.host, port, 1.2):
        cfg._probe_error = "SSH port %s is closed" % port
        cfg._probe_error_kind = "transport"
        return None
    cands = _ssh_login_candidates(cfg)
    if not cands:
        cfg._probe_error = "no saved password to try (web/SSH/serial empty)"
        cfg._probe_error_kind = "auth"
        return None
    saved = (cfg.login_user, cfg.login_pass)
    tries = max(1, int(attempts))
    max_lock_waits = 2
    lock_waits = 0
    probe_budget = 85.0
    started = time.monotonic()
    stopped_locked = False
    last_kind = ""
    last_err = ""
    for attempt in range(tries):
        if attempt and not quiet:
            print("  " + style("retrying SSH login probe (%d/%d) ..."
                               % (attempt + 1, tries), "dim"))
        stop_round = False
        for user, pw, label in cands:
            retried_same = False
            fatal_kind = ""
            while True:
                remain = auth_lock_remaining(cfg.host)
                if remain > 0.0:
                    if (lock_waits >= max_lock_waits
                            or time.monotonic() - started + remain > probe_budget):
                        stopped_locked = True
                        last_kind = "lock"
                        last_err = ("device auth lockout is active (~%ds); "
                                    "probing paused to let it expire"
                                    % int(remain))
                        break
                    if not quiet:
                        print("  " + style(
                            "device auth lockout ~%ds - waiting before the "
                            "next SSH attempt" % int(remain), "dim"),
                            flush=True)
                    wait_for_auth_unlock(cfg.host, max_wait=min(
                        max(remain + 5.0, 10.0), 45.0), quiet=True,
                        label="SSH")
                    lock_waits += 1
                    continue
                cfg.login_user, cfg.login_pass = user, pw
                if not quiet:
                    print("  " + style(
                        "ssh %s (%s)@%s ..." % (user, label, cfg.host),
                        "dim"), end="\r", flush=True)
                s = SSH(cfg)
                if s._check(timeout=16):
                    if not quiet:
                        print("  " + style(" " * 60, "dim"), end="\r")
                    ok("SSH login works as %s@%s" % (user, cfg.host))
                    cfg._login_fail_at = 0.0
                    cfg._probe_error = ""
                    cfg._probe_errors = []
                    cfg._probe_error_kind = ""
                    cfg._probe_error_shown = ""
                    save_config(cfg)
                    return user, pw
                kind = getattr(s, "last_error_kind", "") or "error"
                err = getattr(s, "last_error", "") or "SSH login failed"
                last_kind, last_err = kind, err
                cfg._probe_errors.append(
                    "%s + %s: %s" % (user, label, err))
                if (kind in ("no-auth-reply", "timeout", "transport")
                        and not retried_same):
                    retried_same = True
                    # Same credentials, not the next candidate: a lockout or
                    # transient stall is not a password rejection.
                    if auth_lock_remaining(cfg.host) <= 0.0:
                        time.sleep(1.5)
                    continue
                if kind in ("cmdsh", "hostkey"):
                    fatal_kind = kind
                break
            if stopped_locked:
                stop_round = True
                break
            if fatal_kind:
                stop_round = True
                break
        if stopped_locked or stop_round:
            break
        if attempt + 1 < tries:
            if not quiet:
                print("  " + style(" " * 60, "dim"), end="\r")
            time.sleep(2.5)
    if not quiet:
        print("  " + style(" " * 60, "dim"), end="\r")
    cfg._probe_error = last_err or "all SSH login candidates failed"
    cfg._probe_error_kind = ("lock" if stopped_locked
                             else (last_kind or "auth"))
    cfg._probe_error_shown = ""
    cfg._login_fail_at = time.monotonic()
    cfg.login_user, cfg.login_pass = saved
    return None


def print_ssh_probe_failure(cfg: Cfg,
                            heading: str = "SSH probe failed") -> bool:
    """Print a safe explanation of the last failed probe (no secrets)."""
    kind = getattr(cfg, "_probe_error_kind", "") or ""
    err = getattr(cfg, "_probe_error", "") or ""
    errs = list(getattr(cfg, "_probe_errors", []) or [])
    if not kind and not err and not errs:
        return False
    sig = "%s|%s|%d" % (kind, err, len(errs))
    if sig == (getattr(cfg, "_probe_error_shown", "") or ""):
        return False
    cfg._probe_error_shown = sig
    if err:
        warn("%s: %s" % (heading, err[:180]))
    else:
        warn(heading)
    hints = {
        "auth": "the password was rejected - stock login is admin + serial/web password",
        "no-auth-reply": "no reply after SSH KEX - usually the stock auth lockout; wait ~30 s and retry",
        "lock": "stock auth lockout is active - wait ~30 s and retry (probing paused)",
        "hostkey": "SSH host key was not accepted - run stage 1 option 4 to refresh it",
        "cmdsh": "login worked but root-shell escape from vendor cmdsh failed - use stage 1 option 7",
        "transport": "SSH transport failed before login - check the LAN cable / port 22",
        "timeout": "SSH timed out - check the LAN/IP and whether dropbear is busy",
    }
    if kind in hints:
        info(hints[kind])
    combos: list[str] = []
    for item in errs:
        head = item.split(":", 1)[0].strip()
        if head and head not in combos:
            combos.append(head)
    if combos:
        info("tried: " + ", ".join(combos[:8]))
    return True


def ensure_login(cfg: Cfg, label: str = "SSH", force: bool = False,
                 attempts: int = 2, quiet: bool = True) -> bool:
    """Make sure the saved SSH login works; re-probe accounts if needed."""
    if cfg.dry:
        return True
    if not port_up(cfg.host, cfg.port or 22, 1.5):
        return False
    now = time.monotonic()
    if (not force and cfg._login_fail_at
            and now - cfg._login_fail_at < LOGIN_RETRY_PAUSE):
        # Don't replay the whole account probe yet, but do test the saved pair
        # once so a transient dropbear hiccup does not poison the next 12 s.
        ok_saved, _ = _check_saved_login(cfg, timeout=16)
        if ok_saved:
            cfg._login_fail_at = 0.0
            return True
        return False
    ok_saved, _ = _check_saved_login(cfg, timeout=16)
    if ok_saved:
        cfg._login_fail_at = 0.0
        return True
    if not quiet:
        info("%s: saved SSH login did not answer - re-probing accounts" % label)
    found = ssh_login_probe(cfg, attempts=attempts, quiet=quiet)
    if found:
        cfg._login_fail_at = 0.0
        return True
    cfg._login_fail_at = time.monotonic()
    return False


BOOTSTRAP = r"""
mkdir -p /data
# root shell even if a previous vendor reset restored cmdsh
sed -i 's#/bin/cmdsh#/bin/sh#g' /etc/passwd 2>/dev/null || true
# No telnet/adb backdoor: SSH is the only remote shell.  Keep the USB ADB
# service disabled in case a prior build or the stock firmware enabled it.
uci set usb.adb.service_adb_enable='0' 2>/dev/null || true
uci commit usb 2>/dev/null || true
echo "ZF_@@TOK@@_BOOTSTRAP_OK"
exit 0
"""

# BusyBox killall matches /proc/<pid>/comm ("ash" for these scripts), so a
# plain "killall odu_watchdog.sh" leaves duplicates behind.  Match the full
# command line instead, and only start one copy afterwards.
STOP_SCRIPTS = (
    "for pat in '[o]du_watchdog.sh' '[s]im_watch.sh' '[s]im_urc.sh' '[n]et_up.sh'; do\n"
    "    ps | grep \"$pat\" | awk '{print $1}' | while read p; do "
    "kill -9 \"$p\" 2>/dev/null; done\n"
    "done\n"
    "# A killed script can leave its mipc client holding ttyCMIPC6.\n"
    "killall -9 mipc_wan_cli 2>/dev/null || true\n"
    "sleep 1\n"
)

START_WATCHDOGS = (
    "if [ -x /usr/bin/odu_watchdog.sh ] && "
    "! ps | grep -q '[o]du_watchdog.sh'; then\n"
    "    nohup /usr/bin/odu_watchdog.sh >/dev/null 2>&1 &\n"
    "fi\n"
    "if [ -x /data/sim_watch.sh ] && "
    "! ps | grep -q '[s]im_watch.sh'; then\n"
    "    nohup /data/sim_watch.sh >/dev/null 2>&1 &\n"
    "fi\n"
    "if [ -x /data/sim_urc.sh ] && "
    "! ps | grep -q '[s]im_urc.sh'; then\n"
    "    nohup /data/sim_urc.sh >/dev/null 2>&1 &\n"
    "fi\n"
    "if [ -x /data/sim_auto.sh ] && "
    "! ps | grep -q '[s]im_auto.sh'; then\n"
    "    nohup /data/sim_auto.sh >/dev/null 2>&1 &\n"
    "fi\n"
)


def ssh_bootstrap(ssh: "SSH", quiet: bool = False) -> bool:
    """Make a fresh/stock unit usable over SSH: ensure a real root shell.

    The full deploy may have been wiped by a firmware reset, and a vendor
    cmdsh account cannot run our scripts over SSH.  This runs first and is
    retried on every connect; it never touches the SIM or eSIM profiles.
    No telnet/adb backdoor is left behind - SSH is the only remote shell.
    """
    if ssh.cfg.dry:
        if not quiet:
            info("[dry-run] would ensure a root shell over SSH")
        return True
    tok = _marker_token()
    rc, out = ssh.run(BOOTSTRAP.replace("@@TOK@@", tok), timeout=60)
    if rc == 0 and ("ZF_%s_BOOTSTRAP_OK" % tok) in (out or ""):
        # BOOTSTRAP fixes /etc/passwd shells; let the next login re-probe.
        cache = getattr(ssh.cfg, "_cli_mode", None)
        if isinstance(cache, dict):
            cache.clear()
        if not quiet:
            ok("root shell ready")
        return True
    if not quiet:
        warn("could not confirm a root shell (SSH shell may be cmdsh)")
    return False


# ---------------------------------------------------------------------------
# payload (embedded or payload/ directory next to the script)
# ---------------------------------------------------------------------------
def payload(name: str) -> str:
    path = os.path.join(PAYLOAD_DIR, name)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    blob = EMBEDDED.get(name)
    if not blob:
        raise RuntimeError("payload '%s' is not embedded" % name)
    return zlib.decompress(base64.b64decode(blob.encode("ascii"))).decode("utf-8")


def sim_ui_flag(cfg: Cfg) -> bool:
    """SIM slot/switch controls are always hidden in this build (client-safe UI)."""
    return False


def render_payload(name: str, sim_ui: bool | None = None) -> str:
    """Return a payload file.  The LuCI SIM slot/switch controls are always
    stripped from the Cellular card in this build."""
    content = payload(name)
    if name != "overview.htm":
        return content
    if SIM_UI_BEGIN not in content or SIM_UI_END not in content:
        raise RuntimeError("overview.htm is missing the SIM UI markers")
    start = content.index(SIM_UI_BEGIN)
    end = content.index(SIM_UI_END, start) + len(SIM_UI_END)
    line_start = content.rfind("\n", 0, start) + 1
    line_end = content.find("\n", end)
    line_end = len(content) if line_end < 0 else line_end + 1
    return content[:line_start] + content[line_end:]


def ask_sim_ui(cfg: Cfg, context: str = "deployment",
               force: bool = False) -> bool:
    """No-op in this build: the SIM slot/switch controls are always hidden,
    so there is no show/hide prompt."""
    cfg.sim_ui = "off"
    cfg._sim_ui_asked = True
    return False


# remote path <- payload name (mode)
DEPLOY = {
    "/usr/bin/universal_cpe_unlock.sh": ("universal_cpe_unlock.sh", 0o755),
    "/usr/bin/set_led.sh": ("set_led.sh", 0o755),
    "/usr/bin/odu_watchdog.sh": ("odu_watchdog.sh", 0o755),
    "/usr/bin/464xlat.sh": ("464xlat.sh", 0o755),
    "/etc/init.d/universal-cpe": ("universal-cpe", 0o755),
    "/etc/rc.local": ("rc.local", 0o755),
    "/data/net_up.sh": ("net_up.sh", 0o755),
    "/data/vendor_up.sh": ("vendor_up.sh", 0o755),
    "/data/sim_switch.sh": ("sim_switch.sh", 0o755),
    "/data/sim_unlock.sh": ("sim_unlock.sh", 0o755),
    "/data/sim_auto.sh": ("sim_auto.sh", 0o755),
    "/data/sim_urc.sh": ("sim_urc.sh", 0o755),
    "/data/sim_watch.sh": ("sim_watch.sh", 0o755),
    "/data/vendor_status.sh": ("vendor_status.sh", 0o755),
    "/data/vendor_status.cgi": ("vendor_status.cgi", 0o755),
    "/data/about.cgi": ("about.cgi", 0o755),
    "/data/zf_brand.js": ("zf_brand.js", 0o644),
    "/data/zf_acs.cgi": ("zf_acs.cgi", 0o755),
    "/data/zf_security.sh": ("zf_security.sh", 0o755),
    "/data/luci_mirror.sh": ("luci_mirror.sh", 0o755),
    "/data/web_stack.sh": ("web_stack.sh", 0o755),
    "/data/dnsmasq.conf": ("dnsmasq.conf", 0o644),
    "/usr/lib/lua/luci/controller/admin/cellular.lua": ("cellular.lua", 0o644),
    "/usr/lib/lua/luci/view/admin_cellular/overview.htm": ("overview.htm", 0o644),
    "/usr/lib/lua/luci/view/admin_cellular/status.htm": ("status.htm", 0o644),
    "/usr/lib/lua/luci/view/admin_cellular/bands.htm": ("bands.htm", 0o644),
    "/usr/lib/lua/luci/view/admin_cellular/celllock.htm": ("celllock.htm", 0o644),
    "/usr/share/luci/menu.d/luci-app-cellular.json": ("luci-app-cellular.json", 0o644),
    "/www/luci-static/bootstrap/custom.css": ("custom.css", 0o644),
    "/usr/lib/lua/luci/view/themes/bootstrap/header.htm": ("header.htm", 0o644),
    # SMS native RIL adapter and LuCI view
    "/usr/bin/odu_sms.lua": ("odu_sms.lua", 0o755),
    "/www/luci-static/resources/view/sms/sms.js": ("sms_sms.js", 0o644),
    # Safe ACS firewall/DNS block helper
    "/data/zf_acs_block.sh": ("zf_acs_block.sh", 0o755),
}

RESTORE_INIT = """#!/bin/sh /etc/rc.common
# Restore the ZyxelFlow persistence archive on every boot.
# Keep the stock sysupgrade restore: the vendor keeps its config there.
START=00
STOP=99
boot() {
    if [ -f /data/sysupgrade.tgz ]; then
        tar xzf /data/sysupgrade.tgz -C / 2>/dev/null
        rm -f /data/sysupgrade.tgz
    fi
    [ -f /data/custom_backup.tgz ] && tar xzf /data/custom_backup.tgz -C / 2>/dev/null
    return 0
}
start() { boot; }
"""

ARCHIVE_PATHS = [
    "www/luci-static/bootstrap/custom.css",
    "usr/lib/lua/luci/controller/admin/cellular.lua",
    "usr/lib/lua/luci/view/admin_cellular/overview.htm",
    "usr/lib/lua/luci/view/admin_cellular/status.htm",
    "usr/lib/lua/luci/view/admin_cellular/bands.htm",
    "usr/lib/lua/luci/view/admin_cellular/celllock.htm",
    "usr/share/luci/menu.d/luci-app-cellular.json",
    "usr/lib/lua/luci/view/themes/bootstrap/header.htm",
    "data/luciroot/usr/lib/lua/luci/view/admin_status/index/cellular.htm",
    "data/net_up.sh",
    "data/vendor_up.sh",
    "data/sim_switch.sh",
    "data/sim_unlock.sh",
    "data/sim_auto.sh",
    "data/sim_urc.sh",
    "data/sim_watch.sh",
    "data/vendor_status.sh",
    "data/vendor_status.cgi",
    "data/about.cgi",
    "data/zf_brand.js",
    "data/zf_acs.cgi",
    "data/zf_security.sh",
    "data/zf_acs.conf",
    "data/luci_mirror.sh",
    "data/web_stack.sh",
    "data/dnsmasq.conf",
    "usr/bin/universal_cpe_unlock.sh",
    "usr/bin/set_led.sh",
    "usr/bin/odu_watchdog.sh",
    "usr/bin/464xlat.sh",
    "usr/bin/zf_vault",
    "etc/profile.d/zf_guard.sh",
    "usr/lib/zf_guard/zf_guard.sh",
    "etc/init.d/universal-cpe",
    "etc/rc.local",
    "etc/mini_httpd1.conf",
    "etc/mini_httpd2.conf",
    "etc/udhcpd.conf",
    "etc/radvd.conf",
    "etc/syslog.conf",
    "etc/dnsmasq.conf",
    "etc/mycert/web.pem",
    "etc/config/dhcp",
    "etc/config/system",
    # Service files only. Never archive the live message store.
    "usr/lib/odu_sms_ril.so",
    "usr/lib/lua/luci/voice_control.lua",
    "usr/lib/lua/luci/controller/admin/telephony.lua",
    "usr/lib/lua/luci/view/admin_telephony/overview.htm",
    "usr/bin/at-query-guard.lua",
    "etc/init.d/at-query-guard",
    "usr/bin/odu_sms.lua",
    "www/luci-static/resources/view/sms/sms.js",
    "etc/odu_sms/contacts.json",
    "etc/odu_sms/settings.json",
    # Safe ACS block helper
    "data/zf_acs_block.sh",
]


# The stock firmware auth lockout is ~30 s and is shared by the web and SSH
# logins.  Cap a single wait just above it so one pause clears it, and never
# block a deploy for longer than one window.
LOCKOUT_WAIT_CAP = 35.0
# A lockout that was repeatedly re-extended can need more than one window to
# clear; drain in windows but never block a deploy longer than this in total.
LOCKOUT_DRAIN_CEILING = 150.0
# Brief gap between deploy batches so back-to-back plink logins do not stack up
# and trip that lockout in the first place.
DEPLOY_BATCH_PAUSE = 2.0


def auth_lockout_drain(cfg: Cfg, label: str = "") -> bool:
    """Wait until the stock auth lockout has FULLY cleared, not just one window.

    auth_lockout_pause() sleeps one window and retries; that is right for a
    single write, but a deploy that carried a re-extended lockout over from an
    earlier stage needs the countdown polled to zero before the next login is
    spent - otherwise that login times out and the whole batch fails into a
    per-file retry storm.  Polls auth_lock_remaining() in windows, bounded by
    LOCKOUT_DRAIN_CEILING.  Returns True if it waited at all; no-op in dry-run
    or when nothing is locked / the web UI cannot be read.
    """
    if cfg.dry:
        return False
    remaining = auth_lock_remaining(cfg.host)
    if remaining <= 0:
        return False
    info("%sauth lockout active (~%ds) - draining it before the next login"
         % (("%s: " % label) if label else "", int(remaining)))
    deadline = time.monotonic() + LOCKOUT_DRAIN_CEILING
    waited = False
    while remaining > 0 and time.monotonic() < deadline:
        time.sleep(min(remaining + 1.0, LOCKOUT_WAIT_CAP))
        waited = True
        remaining = auth_lock_remaining(cfg.host)
    cfg._login_fail_at = 0.0
    return waited


def auth_lockout_pause(cfg: Cfg, label: str = "") -> bool:
    """Sleep out the stock firmware auth lockout if one is currently active.

    The lockout is shared by the web and SSH logins and its countdown is read
    from login.cgi by auth_lock_remaining().  While it is active a fresh SSH
    login only re-extends it, so pausing here is what lets a retry land instead
    of timing out again.  Returns True if it waited.  No-op in dry-run, or when
    nothing is locked / the web UI cannot be read.
    """
    if cfg.dry:
        return False
    remaining = auth_lock_remaining(cfg.host)
    if remaining <= 0:
        return False
    wait = min(remaining + 1.0, LOCKOUT_WAIT_CAP)
    info("%sauth lockout active (~%ds) - waiting it out before retry"
         % (("%s: " % label) if label else "", int(wait)))
    time.sleep(wait)
    cfg._login_fail_at = 0.0
    return True


# The interactive dropbear PTY eats literal TAB bytes out of a heredoc body
# (confirmed: a tab-indented file loses exactly one byte per tab, so it fails
# its byte-count check or, if the terminator line loses its tabs, hangs the
# read).  base64 sidesteps it entirely - the encoded stream is [A-Za-z0-9+/=]
# in short lines, with no tabs, control bytes, long lines or delimiter clashes
# - and the stock firmware's openssl decodes it.  A plain-heredoc fallback is
# kept for the rare unit without openssl (fine for tab-free files).
B64_DECODE = "openssl base64 -d"


def _b64_block(data: bytes, width: int = 76) -> str:
    """base64 of `data`, wrapped to short lines the PTY cannot mangle."""
    enc = base64.b64encode(data).decode("ascii")
    return "\n".join(enc[i:i + width] for i in range(0, len(enc), width))


def _looks_openssl_missing(out: str) -> bool:
    low = (out or "").lower()
    return ("not found" in low or "command not found" in low) and (
        "openssl" in low or "base64" in low)


def _file_write_script(path: str, data: bytes, mode: int, tok: str,
                       raw: bool = False) -> str:
    """One self-verifying write.  base64+openssl by default (tab-safe); a plain
    heredoc when raw=True (fallback for a unit without openssl)."""
    d = os.path.dirname(path) or "/"
    if raw:
        guard = "ZYF_%s" % tok
        body = data.decode("utf-8", "replace").rstrip("\n")
        sink = "cat > %s <<'%s'\n%s\n%s" % (path, guard, body, guard)
    else:
        guard = "B64_%s" % tok
        sink = "%s > %s <<'%s'\n%s\n%s" % (B64_DECODE, path, guard,
                                           _b64_block(data), guard)
    return (
        "PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin; export PATH\n"
        "mkdir -p %s\n%s\n"
        "chmod %o %s\n"
        "n=$(wc -c < %s 2>/dev/null | tr -dc '0-9')\n"
        "echo WROTE_%s_${n}\n"
        "exit 0\n"
    ) % (d, sink, mode, path, path, tok)


def write_remote(ssh: SSH, path: str, content: str, mode: int = 0o644,
                 timeout: int = 90) -> bool:
    if ssh.cfg.dry:
        body = content.rstrip("\n")
        head = body.splitlines()[0][:64] if body else ""
        print("  " + style("[dry-run] ", "amber", bold=True)
              + style("%-52s %5d B %o" % (path, len(content.encode()), mode), "slate"))
        if head:
            print("    " + style(head, "dim"))
        return True
    cfg = ssh.cfg
    data = (content.rstrip("\n") + "\n").encode("utf-8")
    want = len(data)
    last_out = ""
    raw = False
    for attempt in range(3):
        tok = _marker_token()
        script = _file_write_script(path, data, mode, tok, raw=raw)
        rc, out = ssh.run(script, timeout=timeout)
        last_out = out
        m = re.search(r"WROTE_%s_(\d+)" % tok, out or "")
        if rc == 0 and m and int(m.group(1)) == want:
            return True
        # openssl absent on this unit: switch to the plain-heredoc fallback.
        if not raw and _looks_openssl_missing(out):
            raw = True
            continue
        # A timeout / "no auth reply" is the stock auth lockout, not a bad
        # password: drain it so the retry lands instead of re-tripping it.
        low = (out or "").lower()
        if ssh_failure_kind(out) == "timeout" or "no auth reply" in low:
            auth_lockout_drain(cfg, "write %s" % path)
        # Most other failures are a rejected/stale login: re-probe once, retry.
        if not ensure_login(cfg, label="write %s" % path,
                            attempts=1, quiet=True):
            break
    bad("could not write %s" % path)
    if last_out:
        info(ssh_error_line(last_out, cfg.login_user or cfg.user, cfg.host))
    return False


# Biggest combined heredoc payload sent per SSH connection.  Lines are short
# (the longest shipped file line is ~360 B, well under the PTY canonical limit),
# so the risk is login count, not payload size: a larger budget means fewer
# plink login + KEX + auth cycles over the ~24 files, which is what trips the
# stock auth lockout.  One timeout just re-batches the missing files below.
DEPLOY_BATCH_BYTES = 96 * 1024


def write_remote_batch(ssh: SSH, items: list[tuple[str, str, int]],
                       timeout: int = 120) -> set[int]:
    """Write several files in ONE SSH session; return the indices that verified.

    `items` is a list of (path, content, mode).  Each file is written base64 +
    openssl (tab-safe; see write_remote) and echoes a per-file WROTE marker
    carrying the byte count, so a partial/garbled batch is detected per file
    (the caller re-writes any missing index individually).  No login retry here
    - the caller owns that.
    """
    if ssh.cfg.dry:
        for path, content, mode in items:
            write_remote(ssh, path, content, mode, timeout)
        return set(range(len(items)))
    tok = _marker_token()
    parts = ["PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin; export PATH"]
    wants: list[int] = []
    for i, (path, content, mode) in enumerate(items):
        data = (content.rstrip("\n") + "\n").encode("utf-8")
        wants.append(len(data))
        guard = "B64_%s_%d" % (tok, i)
        parts.append("mkdir -p %s" % (os.path.dirname(path) or "/"))
        parts.append("%s > %s <<'%s'\n%s\n%s"
                     % (B64_DECODE, path, guard, _b64_block(data), guard))
        parts.append("chmod %o %s" % (mode, path))
        parts.append("n=$(wc -c < %s 2>/dev/null | tr -dc '0-9')" % path)
        parts.append("echo WROTE_%s_%d_${n}" % (tok, i))
    parts.append("exit 0\n")
    rc, out = ssh.run("\n".join(parts), timeout=timeout)
    done: set[int] = set()
    if rc != 0:
        return done
    for i, want in enumerate(wants):
        m = re.search(r"WROTE_%s_%d_(\d+)" % (tok, i), out or "")
        if m and int(m.group(1)) == want:
            done.add(i)
    return done


def deploy_payload(ssh: SSH, names: list[str] | None = None,
                   timeout: int = 90,
                   sim_ui: bool | None = None) -> tuple[int, int]:
    cfg = ssh.cfg
    if sim_ui is None:
        sim_ui = sim_ui_flag(cfg)
    pending = [(remote, name, mode)
               for remote, (name, mode) in DEPLOY.items()
               if not names or name in names]
    # Render every file first, then push them in byte-budgeted batches so one
    # SSH login covers many files instead of one login per file.
    rendered: list[tuple[str, str, int]] = []
    for remote, name, mode in pending:
        try:
            rendered.append((remote, render_payload(name, sim_ui), mode))
        except RuntimeError as exc:
            bad(str(exc))
    good = 0
    i = 0
    n = len(rendered)
    # Clear any lockout carried over from an earlier stage BEFORE spending the
    # first login, so this stage's opening batch does not time out and cascade.
    auth_lockout_drain(cfg, "deploy")
    while i < n:
        batch: list[tuple[str, str, int]] = []
        size = 0
        while i < n:
            path, content, mode = rendered[i]
            clen = len(content.encode("utf-8"))
            if batch and size + clen > DEPLOY_BATCH_BYTES:
                break
            batch.append((path, content, mode))
            size += clen
            i += 1
        bt = max(timeout, 30 + len(batch) * 15)
        done = write_remote_batch(ssh, batch, bt)
        # A partial/empty batch mid-deploy is almost always the stock auth
        # lockout tripped by the batch's own login.  Re-send the MISSING files
        # as ONE batch after draining the lockout, a few rounds, before ever
        # falling to a per-file retry - N per-file logins into an active lockout
        # is exactly what produced the 8/9 and 5/7 cascades.
        rounds = 0
        while len(done) < len(batch) and rounds < 3 and not cfg.dry:
            rounds += 1
            auth_lockout_drain(cfg, "deploy")
            if not ensure_login(cfg, label="deploy", attempts=1, quiet=True):
                break
            missing = [k for k in range(len(batch)) if k not in done]
            sub = [batch[k] for k in missing]
            sub_done = write_remote_batch(ssh, sub, max(bt, 30 + len(sub) * 15))
            for off, k in enumerate(missing):
                if off in sub_done:
                    done.add(k)
            if len(done) < len(batch):
                time.sleep(DEPLOY_BATCH_PAUSE)
        for j, (path, content, mode) in enumerate(batch):
            if j in done:
                good += 1
                continue
            # Still missing after the batch retries: last-resort single write
            # (its own lockout backoff inside), re-probing the login once if
            # that is what broke.
            if write_remote(ssh, path, content, mode, timeout):
                good += 1
            elif not ensure_login(cfg, label="deploy", attempts=1, quiet=True):
                left = n - (i - len(batch)) - j - 1
                if left > 0:
                    bad("SSH login is not working - %d remaining file(s) skipped"
                        % left)
                return good, len(pending)
        if i < n and not cfg.dry:
            # Pace the next batch so back-to-back logins do not stack up and
            # trip the stock auth lockout.
            time.sleep(DEPLOY_BATCH_PAUSE)
    return good, len(pending)


# ---------------------------------------------------------------------------
# live state probe
# ---------------------------------------------------------------------------
PROBE = r"""
say() { printf 'ZF %s=%s\n' "$1" "$2"; }
run_t() { s=$1; f=$2; shift 2; "$@" >"$f" 2>&1 & p=$!; i=0
          while [ $i -lt $s ] && kill -0 $p 2>/dev/null; do sleep 1; i=$((i+1)); done
          kill -9 $p 2>/dev/null; cat "$f" 2>/dev/null; rm -f "$f"; }
at()  { run_t 5 /tmp/zf_at.$$ mipc_wan_cli --at_cmd "$1" | tr -d '\r'; }
cli() { run_t 5 /tmp/zf_cli.$$ mipc_wan_cli "$@" | tr -d '\r'; }
say model     "$(cat /tmp/sysinfo/model 2>/dev/null || echo NR7002)"
say fw        "$(sed -n 's/^DISTRIB_DESCRIPTION=//p' /etc/openwrt_release 2>/dev/null | tr -d '"')"
say uptime    "$(cut -d. -f1 /proc/uptime 2>/dev/null)"
say imei      "$(cli --get_imei | head -n1)"
say sim       "$(cli --show_sim_status)"
say simmode   "$(cat /data/sim_mode 2>/dev/null | tr -d '\r\n')"
say esimmap   "$(at 'AT+ESIMMAP?' | grep -o 'ESIMMAP: [0-9]*' | head -n1)"
say esims     "$(at 'AT+ESIMS?' | grep -o '+ESIMS: [0-9]*' | head -n1)"
say psim      "$(cat /tmp/psim_present 2>/dev/null | tr -d '\r\n')"
say urc       "$(ps 2>/dev/null | grep -c '[s]im_urc.sh')"
say simauto   "$(cat /data/sim_auto 2>/dev/null | tr -d '\r\n')"
say autostate "$(cat /tmp/sim_auto.state 2>/dev/null | tr -d '\r\n')"
say imsi_at   "$(at 'AT+CIMI' | grep -oE '[0-9]{14,15}' | head -n1)"
say nw        "$(cli --check_nw_status)"
say cpin      "$(at 'AT+CPIN?' | grep -c READY)"
say esmlck    "$(at 'AT+ESMLCK?' | grep -o '+ESMLCK: .*' | head -n1)"
say emmch     "$(at 'AT+EMMCHLCK?' | grep -o '+EMMCHLCK:.*' | head -n1)"
say edmf      "$(at 'AT+EDMFAPP=6,10' | grep -o '+EDMFAPP: .*' | awk -F, 'NF>m{m=NF;l=$0} END{print l}')"
say cell      "$(at 'AT+EDMFAPP=6,3' | grep -o '+EDMFAPP: .*' | head -n1)"
say wan6      "$(ip -6 addr show scope global 2>/dev/null | awk '/inet6 2/{print $2; exit}')"
say wan6dev   "$(ip -6 addr show scope global 2>/dev/null | awk '/inet6 2/{print $NF; exit}')"
say wan4      "$(ip -4 -o addr show 2>/dev/null | awk '/ccmni[0-9]+ /{print $4; exit}')"
say clat6     "$(grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null | head -n1 | cut -d' ' -f2)"
say clat4     "$(ip -4 -o addr show dev 464-clatd 2>/dev/null | awk '{print $4}' | head -n1)"
say dns       "$(pidof dnsmasq 2>/dev/null | head -n1)"
say cm        "$(pidof cm 2>/dev/null || echo 0)"
say hachi     "$(pidof hachi 2>/dev/null || echo 0)"
say ccc       "$(pidof ccc_be 2>/dev/null || echo 0)"
say scd       "$(pidof scd 2>/dev/null || echo 0)"
say gre       "$(ip link show gretap1 >/dev/null 2>&1 && echo yes || echo no)"
say grebr     "$(brctl show br0 2>/dev/null | grep -cw gretap1)"
say cmconn    "$(run_t 7 /tmp/zf_cm.$$ cmctl get apnInfo 1 2>/dev/null | tr -d '\r' | sed -n 's/.*apnConnStatus[[:space:]]*:[[:space:]]*\([0-9]*\).*/\1/p' | head -n1)"
say cereg     "$(at 'AT+CEREG?' | grep -o '+CEREG:.*' | head -n1)"
say watch     "$(ps 2>/dev/null | grep -c '[s]im_watch.sh')"
say uhttpd    "$([ -x /usr/sbin/uhttpd ] && [ -f /www/cgi-bin/luci ] && echo yes || echo no)"
say vendor443 "$(netstat -lnt 2>/dev/null | grep -q ':443 ' && echo yes || echo no)"
say luci      "$([ -f /usr/lib/lua/luci/controller/admin/cellular.lua ] && echo yes || echo no)"
say dark      "$(grep -c 'AOD4101ZY - dark theme' /www/luci-static/bootstrap/custom.css 2>/dev/null)"
say unlock    "$([ -f /usr/bin/universal_cpe_unlock.sh ] && echo yes || echo no)"
say persist   "$([ -f /data/custom_backup.tgz ] && [ -x /etc/init.d/1restore ] && echo yes || echo no)"
say archive   "$(wc -c < /data/custom_backup.tgz 2>/dev/null | tr -d ' ')"
say rclocal   "$(grep -c 'sim_watch' /etc/rc.local 2>/dev/null)"
echo "${M}_END=yes"
"""


def parse_probe(out: str) -> dict:
    st = {}
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("ZF ") and "=" in line:
            k, _, v = line[3:].partition("=")
            st[k.strip()] = v.strip()
    st.pop("END", None)
    for k in ("fw", "model"):
        if k in st:
            st[k] = st[k].strip("'\"")
    return st


def state(cfg: Cfg, force: bool = False, max_age: float | None = None) -> dict:
    now = time.time()
    ttl = STATE_TTL if max_age is None else max_age
    if (not force and _CACHE["state"] is not None
            and now - _CACHE["t2"] < ttl):
        return _CACHE["state"]
    st: dict = {}
    if getattr(cfg, "probe", True) and not cfg.dry:
        ssh = SSH(cfg)
        if ssh.available() and ensure_login(cfg, label="state", quiet=True):
            tok = _marker_token()
            script = "M=ZF_%s\n" % tok + PROBE
            rc, out = spin("reading ODU state", ssh.run, script, timeout=90)
            if rc == 0 and ("ZF_%s_END=yes" % tok) in (out or ""):
                st = parse_probe(out)
    _CACHE.update(t2=time.time(), state=st)
    return st


def refresh(cfg: Cfg) -> None:
    # Ports are a cheap TCP check - always refresh them.  State is the slow
    # probe: only re-run it when the cache is already stale beyond
    # REFRESH_MIN_AGE, so returning to a menu after a quick action reuses the
    # warm cache instead of paying for a full probe on every selection.
    ports(cfg, force=True)
    state(cfg, max_age=REFRESH_MIN_AGE)


VENDOR_SNAPSHOT = r"""
say() { printf 'ZFV %s=%s\n' "$1" "$2"; }
rb() { s=$1; shift; "$@" >/tmp/zf_vs.$$ 2>&1 & p=$!; i=0
       while [ $i -lt $s ] && kill -0 $p 2>/dev/null; do sleep 1; i=$((i+1)); done
       kill -9 $p 2>/dev/null; cat /tmp/zf_vs.$$ 2>/dev/null; rm -f /tmp/zf_vs.$$; }
CMOUT=$(rb 8 cmctl get apnInfo 1 2>/dev/null)
say mode    "$(tr -d ' \r\n' < /data/sim_mode 2>/dev/null)"
say esimmap "$(rb 8 mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)"
say imsi    "$(rb 8 mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n1)"
say cops    "$(rb 8 mipc_wan_cli --at_cmd 'AT+COPS?' 2>/dev/null | grep -o '+COPS:.*' | head -n1)"
say apn     "$(rb 8 mipc_wan_cli --at_cmd 'AT+CGDCONT?' 2>/dev/null | sed -n 's/.*+CGDCONT:[[:space:]]*1,"[^"]*","\([^"]*\)".*/\1/p' | head -n1)"
say cm      "$(printf '%s\n' "$CMOUT" | sed -n 's/.*apnConnStatus[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)"
say hachi   "$(pidof hachi 2>/dev/null | head -n1)"
say ccc     "$(pidof ccc_be 2>/dev/null | head -n1)"
say scd     "$(pidof scd 2>/dev/null | head -n1)"
say gre     "$(ip link show gretap1 >/dev/null 2>&1 && echo yes || echo no)"
say br      "$(brctl show br0 2>/dev/null | grep -cw gretap1)"
say ccmni   "$(ip -4 -o addr show 2>/dev/null | awk '/ccmni[0-9]/{print $4; exit}')"
say route   "$(ip route show default 2>/dev/null | head -n1)"
say dns     "$(sed -n 's/^nameserver[[:space:]]*//p' /tmp/fyi/sys/dns 2>/dev/null | head -n1)"
say web443  "$(netstat -lnt 2>/dev/null | grep -c ':443 ')"
say web80   "$(netstat -lnt 2>/dev/null | grep -c ':80 ')"
echo "${M}_SNAPSHOT_OK"
"""


def vendor_snapshot(cfg: Cfg, quiet: bool = False) -> dict:
    """Read the working vendor eSIM path before anything is changed.

    Read-only: no slot write, no APN change, no service restart.
    """
    if cfg.dry:
        if not quiet:
            info("[dry-run] would read the working vendor eSIM path (read-only)")
        return {}
    if not ensure_login(cfg, label="vendor snapshot", attempts=2, quiet=True):
        if not quiet:
            warn("could not read the vendor path (SSH login failed)")
        return {}
    ssh = SSH(cfg)
    snap: dict = {}
    for attempt in range(2):
        tok = _marker_token()
        script = "M=ZF_%s\n" % tok + VENDOR_SNAPSHOT
        rc, out = ssh.run(script, timeout=75)
        if rc == 0 and ("ZF_%s_SNAPSHOT_OK" % tok) in (out or ""):
            for line in (out or "").splitlines():
                line = line.strip()
                if line.startswith("ZFV ") and "=" in line:
                    k, _, v = line[4:].partition("=")
                    snap[k.strip()] = v.strip()
            break
        if attempt == 0 and not ensure_login(cfg, label="vendor snapshot retry",
                                              attempts=1, quiet=True):
            break
    if not quiet and snap:
        info("vendor snapshot (read-only): slot %s | IMSI %s | APN %s"
             % (snap.get("esimmap") or "?", snap.get("imsi") or "?",
                snap.get("apn") or "?"))
        info("  cm %s | hachi %s | ccc_be %s | scd %s | gretap1 %s | in br0 %s"
             % (snap.get("cm") or "0", snap.get("hachi") or "0",
                snap.get("ccc") or "0", snap.get("scd") or "0",
                snap.get("gre") or "no", snap.get("br") or "0"))
        if snap.get("ccmni") or snap.get("route"):
            info("  IPv4 %s | route %s"
                 % (snap.get("ccmni") or "-", snap.get("route") or "-"))
        info("  web :443 %s | web :80 %s | DNS %s"
             % ("up" if snap.get("web443") not in ("", "0") else "down",
                "up" if snap.get("web80") not in ("", "0") else "down",
                snap.get("dns") or "-"))
    elif not quiet:
        warn("could not read the vendor path (SSH/probe failed)")
    return snap


# ---------------------------------------------------------------------------
# ESMLCK parsing / code resolution
# ---------------------------------------------------------------------------
ESMLCK_STATE = {1: "locked", 2: "unlocked", 3: "auto-lock", 4: "disabled"}


def parse_esmlck(text: str) -> dict:
    """(cat,state,max,?,?,tries,?) x7 + IMSI + trailing values."""
    groups = re.findall(r"\((\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+)\)", text or "")
    imsi = ""
    m = re.search(r'\)\s*,\s*"(\d{10,})"', text or "")
    if m:
        imsi = m.group(1)
    g = [dict(cat=int(x[0]), state=int(x[1]), retry=int(x[2]), size=int(x[5]))
         for x in groups]
    # +ESMLCK? state: 1 locked, 2 unlocked, 3 auto-lock, 4 disabled (permanent unlock)
    unlocked = bool(g) and all(x["state"] in (2, 4) for x in g)
    locked = [x for x in g if x["state"] not in (2, 4)]
    return {"groups": g, "unlocked": unlocked, "locked": locked,
            "imsi": imsi, "raw": (text or "").strip()}


def esmlck_candidates(imei: str, imsi: str) -> list[str]:
    """Best-effort vendor code guesses; a verified code always wins (config)."""
    out = []
    bases = [imei, imsi, imei[:14], imsi[:14], imei + imsi, imsi + imei]
    for base in bases:
        if not base:
            continue
        for salt in ("", "MTK", "mtk", " ", "ESMLCK", "unlock"):
            data = (base + salt).encode()
            for algo in ("md5", "sha1", "sha256"):
                h = getattr(hashlib, algo)(data).hexdigest()
                n = int(h, 16)
                out.append(str(n % 10 ** 8).zfill(8))
                out.append(str(n)[-8:])
                out.append(str(int(h[-8:], 16) % 10 ** 8).zfill(8))
    seen, uniq = set(), []
    for c in out:
        if c not in seen and c.isdigit() and len(c) == 8:
            seen.add(c)
            uniq.append(c)
    return uniq[:12]


def device_code_ex(ssh: SSH, timeout: int = 50) -> tuple[str, str]:
    """Read the unit's own ESMLCK code and report where it came from.

    The modem verifies the NCK; it does not expose it as a status field or
    store it as plaintext.  A code becomes readable only after this tool (or
    a previous unlock) writes it to /data/esmlck.code or logs the successful
    AT+ESMLCK=0,0,"<code>" command.  Never returns another unit's code.
    """
    script = (
        "CODE=''; SRC=''\n"
        "for f in /data/esmlck.code /data/esmlck /data/nck /data/nck.txt "
        "/etc/esmlck.code /etc/nck /tmp/esmlck.code /tmp/nck; do\n"
        "    [ -s \"$f\" ] || continue\n"
        "    C=$(tr -dc '0-9' < \"$f\" | tail -c 8)\n"
        "    [ ${#C} -eq 8 ] && CODE=\"$C\" && SRC=\"$f\" && break\n"
        "done\n"
        "if [ -z \"$CODE\" ]; then\n"
        "    for f in $(find /data /etc /tmp -maxdepth 3 -type f "
        "\\( -iname '*nck*' -o -iname '*esmlck*' \\) 2>/dev/null | head -n 8); do\n"
        "        C=$(tr -dc '0-9' < \"$f\" | tail -c 8)\n"
        "        [ ${#C} -eq 8 ] && CODE=\"$C\" && SRC=\"$f\" && break\n"
        "    done\n"
        "fi\n"
        "if [ -z \"$CODE\" ]; then\n"
        "    for f in /usr/script/Airtel_plmn_lock.sh "
        "/usr/script/MSPLL_plmn_lock.sh "
        "$(ls /usr/script/*plmn* 2>/dev/null | head -n 4); do\n"
        "        [ -s \"$f\" ] || continue\n"
        "        C=$(grep -oE 'code=\"[0-9]{8}\"' \"$f\" 2>/dev/null "
        "| head -n 1 | tr -dc '0-9')\n"
        "        [ ${#C} -eq 8 ] || C=$(grep -oE "
        "'ESMLCK=0,0,\"[0-9]{8}\"' \"$f\" 2>/dev/null | head -n 1 "
        "| tr -dc '0-9' | tail -c 8)\n"
        "        [ ${#C} -eq 8 ] && CODE=\"$C\" && SRC=\"$f\" && break\n"
        "    done\n"
        "fi\n"
        "if [ -z \"$CODE\" ]; then\n"
        "    L=$(grep -hi 'ESMLCK=0,' /data/log_backup/boot.log* "
        "/data/mdlog/bootupLog/* /tmp/*.log 2>/dev/null | tail -n 1 "
        "| tr 'a-z' 'A-Z')\n"
        "    CODE=$(echo \"$L\" | sed -n "
        "'s/.*ESMLCK=0,[0-9]*,\"\\([0-9]*\\)\".*/\\1/p' | head -n 1)\n"
        "    if [ ${#CODE} -eq 8 ]; then "
        "SRC='previous AT+ESMLCK log'; else CODE=''; fi\n"
        "fi\n"
        "printf 'ZF_NCK=%s\\n' \"$CODE\"\n"
        "printf 'ZF_SRC=%s\\n' \"$SRC\"\n"
        "exit 0\n")
    rc, out = ssh.run(script, timeout=timeout)
    code, src = "", ""
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith("ZF_NCK="):
            m = re.fullmatch(r"ZF_NCK=([0-9]{8})", line)
            if m:
                code = m.group(1)
        elif line.startswith("ZF_SRC="):
            src = line[len("ZF_SRC="):].strip()
    if code and not src:
        src = "device code file"
    return code, (src if code else "")


def device_code(ssh: SSH, timeout: int = 50) -> str:
    return device_code_ex(ssh, timeout=timeout)[0]


def nck_audit(cfg: Cfg, st: dict | None = None) -> bool:
    """Read-only: show whether this unit exposes its NCK and where.

    The answer for a stock ODU is normally "not stored": the NCK is a
    carrier-issued secret the modem only verifies.  The audit proves that by
    checking every documented location instead of guessing codes.
    """
    if st is None:
        st = state(cfg)
    if not st and not cfg.dry:
        bad("SSH is not up - stage 1 first")
        return False
    ssh = SSH(cfg)
    code, src = device_code_ex(ssh)
    step_header("NCK", "Unlock-code storage audit",
                "read-only; never guesses or brute-forces")
    info("unit: %s  IMEI %s" % (device_label(cfg), st.get("imei") or "?"))
    if code:
        ok("this unit's own unlock code is readable (value hidden)")
        info("source: %s" % src)
        info("Stage 2 -> 2 uses it automatically; no need to type it again")
        return True

    rc, extra = ssh.run(
        "echo ZF_CFG=$(grep -rhoE '[^0-9][0-9]{8}[^0-9]' /etc/config "
        "/data/*.conf /data/*.json /data/*.txt 2>/dev/null "
        "| tr -dc '0-9\\n' | sort -u | head -n 3 | tr '\\n' ' ')\n"
        "echo ZF_NV=$(grep -raoE '[^0-9][0-9]{8}[^0-9]' "
        "/mnt/vendor/nvdata/AllMap /mnt/vendor/nvdata/APCFG 2>/dev/null "
        "| head -n 3 | tr '\\n' ';')\n"
        "echo ZF_SP=$(find /mnt/vendor/nvdata/md/NVRAM/NVD_DATA "
        "-name 'SP*' -type f 2>/dev/null | wc -l)\n"
        "exit 0\n", timeout=45)
    cfg_hits = nv_hits = ""
    sp = "0"
    for line in (extra or "").splitlines():
        line = line.strip()
        if line.startswith("ZF_CFG="):
            cfg_hits = line[7:].strip()
        elif line.startswith("ZF_NV="):
            nv_hits = line[5:].strip()
        elif line.startswith("ZF_SP="):
            sp = re.sub(r"\D", "", line[6:]) or "0"

    warn("no NCK is stored in readable form on this ODU")
    info("checked: /data/esmlck.code, /data/nck, /etc/*, /tmp/*, "
         "old AT+ESMLCK logs, /etc/config, /data/*.conf|json|txt")
    if cfg_hits:
        n_hits = len([h for h in cfg_hits.split() if h])
        info("possible 8-digit values in config/data: %d found "
             "(not trusted, values hidden)" % n_hits)
    if nv_hits:
        n_hits = len([h for h in re.split(r"[;\s]+", nv_hits) if h])
        info("possible 8-digit values in NVRAM index: %d found "
             "(not trusted, values hidden)" % n_hits)
    info("modem NVRAM: AllMap/APCFG have no lock-code item; %s SP* records "
         "are LDI-encrypted (not plaintext)" % sp)
    info("the NCK is issued per unit by Airtel/Zyxel and only verified by the modem")
    info("supply it once:  python ZyxelFlow.py --code <8 digits> 2")
    info("then the tool writes /data/esmlck.code and reads it back over SSH")
    return False


def resolve_code(cfg: Cfg, imei: str, imsi: str,
                 ssh: SSH | None = None, ask_user: bool = True) -> str:
    if cfg.code:
        return cfg.code
    saved = cfg.codes.get(imei) or cfg.codes.get(imsi)
    if saved:
        return saved
    if ssh is not None and not cfg.dry:
        found = getattr(cfg, "_device_code", "")
        src = ""
        if not found:
            found, src = device_code_ex(ssh)
            cfg._device_code = found
        if found:
            ok("unlock code read from the device (value hidden)")
            if src:
                info("source: %s" % src)
            if imei:
                cfg.codes[imei] = found
                save_config(cfg)
            ssh.run("printf '%%s\\n' '%s' > /data/esmlck.code\n"
                    "chmod 600 /data/esmlck.code\nexit 0\n" % found,
                    timeout=30)
            return found
    if not imei or not ask_user:
        return ""
    print()
    info("IMEI %s  (unlock code is unique per unit)" % imei)
    info("candidates are derived locally; a wrong one only costs an attempt")
    info("paste the code if you already have it (blank = try derived ones)")
    typed = ask("ESMLCK unlock code (8 digits, blank = auto)")
    if typed:
        return re.sub(r"\D", "", typed)[:12]
    if imsi:
        info("IMSI in the modem table: %s" % imsi)
    if confirm("try %d locally derived codes (max 3)?" % 3, False, cfg):
        cfg._candidates = esmlck_candidates(imei, imsi)
    return ""


def disable_plmn_relock(ssh: SSH) -> None:
    """Stop the stock Airtel PLMN lock from re-arming after an unlock.

    /usr/script/Airtel_plmn_lock.sh and MSPLL_plmn_lock.sh run from the vendor
    boot hook and re-apply AT+ESMLCK=0,0,"<code>" + 0,2,"<code>","<plmn>".
    Back both up to /data and remove their execute bits; the eSIM path and all
    SIM data are untouched.
    """
    ssh.run(
        "for f in /usr/script/Airtel_plmn_lock.sh "
        "/usr/script/MSPLL_plmn_lock.sh; do\n"
        "    [ -f \"$f\" ] || continue\n"
        "    b=/data/$(basename \"$f\").stock\n"
        "    [ -s \"$b\" ] || cp -f \"$f\" \"$b\" 2>/dev/null\n"
        "    chmod 000 \"$f\" 2>/dev/null\n"
        "done\n"
        "exit 0\n", timeout=30)


def apply_esmlck(ssh: SSH, code: str) -> tuple[bool, str]:
    script = (
        "mipc_wan_cli --at_cmd 'AT+ESMLCK=0,0,\"%s\"' 2>&1 | tr -d '\\r'\n"
        "mipc_wan_cli --at_cmd 'AT+ESMLCK=0,3' 2>&1 | tr -d '\\r'\n"
        "mipc_wan_cli --at_cmd 'AT+ESMLCK=0,4' 2>&1 | tr -d '\\r'\n"
        "sleep 2\n"
        "mipc_wan_cli --at_cmd 'AT+ESMLCK?' 2>&1 | tr -d '\\r'\n"
        "exit 0\n" % code)
    rc, out = ssh.run(script, timeout=90)
    parsed = parse_esmlck(out)
    return (rc == 0 and parsed["unlocked"]), out


def unlock_esmlck(cfg: Cfg, ssh: SSH, st: dict) -> bool:
    table = parse_esmlck(st.get("esmlck", ""))
    imei = st.get("imei", "")
    # Always look for the unit's own saved/logged code first - never brute-force.
    code = resolve_code(cfg, imei, table.get("imsi", ""), ssh, ask_user=False)
    if table["unlocked"]:
        ok("ESMLCK already unlocked (all groups unlocked/disabled)")
        return True
    if not table["groups"]:
        warn("could not read AT+ESMLCK? - is the modem awake?")
        return False
    warn("ESMLCK locked groups: %s"
         % ", ".join(str(g["cat"]) for g in table["locked"]))

    if not code:
        code = resolve_code(cfg, imei, table.get("imsi", ""), ssh, ask_user=True)
    tried: list[str] = []
    queue: list[str] = []
    if code:
        queue.append(code)
    queue += list(getattr(cfg, "_candidates", []) or [])[:3]
    attempt = 0
    for cand in queue:
        if cand in tried:
            continue
        tried.append(cand)
        attempt += 1
        info("trying unlock code #%d (value hidden) ..." % attempt)
        good, out = apply_esmlck(ssh, cand)
        if good:
            ok("network unlocked; code #%d accepted (value hidden)" % attempt)
            disable_plmn_relock(ssh)
            if imei:
                cfg.codes[imei] = cand
                save_config(cfg)
            ssh.run("printf '%%s\\n' '%s' > /data/esmlck.code\n"
                    "chmod 600 /data/esmlck.code\nexit 0\n" % cand,
                    timeout=30)
            return True
        low = (out or "").lower()
        if "cme error" in low:
            warn("modem rejected code #%d (value hidden)" % attempt)
    bad("no code worked")
    info("run stage 2 again with:  --code <8 digits>")
    info("the IMEI to quote: %s" % (imei or "unknown"))
    return False


# ---------------------------------------------------------------------------
# work order
# ---------------------------------------------------------------------------
STAGES = {
    1: "Connect & SSH",
    2: "Carrier unlock",
    3: "Gateway scripts",
    4: "LuCI & theme",
    5: "Diagnostics",
    6: "Maintenance",
}

GLYPH = {
    "done": ("✓ ", "ok  "),
    "warn": ("! ", "!!  "),
    "todo": ("○ ", "[ ] "),
    "opt": ("– ", "--  "),
}
STATE_COLOR = {"done": "green", "warn": "amber", "todo": "red", "opt": "dim"}


def _uptime(sec) -> str:
    try:
        sec = int(float(sec))
    except (TypeError, ValueError):
        return "?"
    if sec >= 86400:
        return "%dd %dh" % (sec // 86400, (sec % 86400) // 3600)
    if sec >= 3600:
        return "%dh %dm" % (sec // 3600, (sec % 3600) // 60)
    return "%dm" % max(1, sec // 60)


def work_order(cfg: Cfg) -> list[dict]:
    st = state(cfg)
    online = bool(st)
    sim_raw = (st.get("sim") or "").replace("MIPC_SIM_STATUS_", "")
    sim_ok = sim_raw.endswith("READY")
    nw = (st.get("nw") or "").replace("MIPC_NW_REGISTER_STATE_", "")
    reg = "HOME" in (st.get("nw") or "") or "ROAM" in (st.get("nw") or "")
    wo = []

    if not online:
        s = ("todo", "web UI only - enable SSH in stage 1")
    else:
        s = ("done", "%s@%s · %s" % (cfg.user, cfg.host,
                                     st.get("model", "ODU") or "ODU"))
    wo.append(dict(num=1, state=s[0], note=s[1]))

    tbl = parse_esmlck(st.get("esmlck", ""))
    if not online:
        s = ("todo", "needs SSH")
    elif tbl["unlocked"] and sim_ok:
        s = ("done", "ESMLCK permanent unlock active")
    elif tbl["unlocked"]:
        s = ("warn", "ESMLCK unlocked · SIM %s (reseat)" % (sim_raw or "?"))
    elif tbl["groups"]:
        s = ("todo", "%d lock group(s) still active" % len(tbl["locked"]))
    else:
        s = ("warn", "ESMLCK state unreadable")
    wo.append(dict(num=2, state=s[0], note=s[1]))

    v4_ok = st.get("clat4") or st.get("wan4")
    if not online:
        s = ("todo", "needs SSH")
    elif v4_ok and st.get("dns") and (st.get("watch") or "").strip() not in ("", "0"):
        if reg or st.get("wan6") or st.get("wan4"):
            s = ("done", "%s, DNS up, watchdog running" % (
                ("CLAT " + st["clat4"]) if st.get("clat4") else ("WAN " + st["wan4"])))
        else:
            s = ("warn", "scripts up · waiting for the SIM (%s)" % (sim_raw or "?"))
    elif st.get("unlock") == "yes":
        s = ("warn", "scripts deployed, data plane not complete")
    else:
        s = ("todo", "deploy universal_cpe_unlock.sh + net_up.sh")
    wo.append(dict(num=3, state=s[0], note=s[1]))

    if not online:
        s = ("todo", "needs SSH")
    elif (st.get("uhttpd") == "yes" and st.get("luci") == "yes"
          and st.get("vendor443") == "yes" and st.get("dark") not in ("", "0")):
        s = ("done", "LuCI :80 + vendor HTTPS :443 + dark theme ready")
    elif st.get("uhttpd") == "yes" and st.get("luci") == "yes" and st.get("vendor443") != "yes":
        s = ("warn", "LuCI :80 up, vendor HTTPS :443 missing")
    elif st.get("luci") == "yes" and st.get("uhttpd") != "yes":
        s = ("warn", "cellular files present, base LuCI/uhttpd missing")
    elif st.get("luci") == "yes":
        s = ("warn", "cellular app present, theme not applied")
    else:
        s = ("todo", "install LuCI + cellular app")
    wo.append(dict(num=4, state=s[0], note=s[1]))

    if online:
        rsrp, sinr = signal_of(st)
        s = ("done", "RSRP %s dBm · SINR %s dB" % (rsrp or "-", sinr or "-"))
    else:
        s = ("todo", "needs SSH")
    wo.append(dict(num=5, state=s[0] if online else "todo", note=s[1]))

    if online:
        s = ("opt", "backup %s B · %s"
             % (st.get("archive") or "0",
                "persistence on" if st.get("persist") == "yes" else "persistence off"))
    else:
        s = ("todo", "needs SSH")
    wo.append(dict(num=6, state=s[0], note=s[1]))
    return wo


def next_stage(cfg: Cfg) -> int | None:
    for s in work_order(cfg):
        if s["state"] == "todo":
            return s["num"]
    for s in work_order(cfg):
        if s["state"] == "warn":
            return s["num"]
    return None


def signal_of(st: dict) -> tuple[str, str]:
    """+EDMFAPP: 6,10,... last three: sinr_idx, rsrp, rsrq_tenth.

    The modem prints a short ``6,10,0,1`` capability line first and the
    measurement line (``...,"NR PCC",...``) last.  Pick whichever line
    carries the most values instead of trusting head/tail.
    """
    raw = st.get("edmf", "") or ""
    best: list[int] = []
    for line in (raw.splitlines() or [raw]):
        nums = [int(n) for n in re.findall(r"-?\d+", line)]
        if len(nums) > len(best):
            best = nums
    rsrp = sinr = ""
    # a short reply means the modem had no measurement (SIM missing)
    if len(best) >= 7:
        try:
            idx, r = best[-3], best[-2]
            if -200 < r < 0:
                rsrp = str(r)
            if 0 < idx < 256:
                sinr = ("%.1f" % ((idx - 40) / 2.0)).rstrip("0").rstrip(".")
        except ValueError:
            pass
    return rsrp, sinr


def cell_of(st: dict) -> dict:
    """+EDMFAPP: 6,3 -> serving records ... <status>,<band>,<act>,<pci>,<arfcn>.

    The reply carries several candidate records; the serving one ends with a
    large ARFCN/EARFCN.  act 11 = NR, 7 = LTE.
    """
    raw = st.get("cell", "") or ""
    nums = [int(n) for n in re.findall(r"-?\d+", raw)]
    out = {"band": "", "pci": "", "tac": "", "arfcn": "", "act": ""}
    if nums[:2] == [6, 3]:
        nums = nums[2:]
    picks = [i for i, n in enumerate(nums) if 10000 < n < 700000]
    for i in reversed(picks):
        if i < 3:
            continue
        band, act, pci = nums[i - 3], nums[i - 2], nums[i - 1]
        if act in (7, 11) and 0 < band < 300 and 0 <= pci <= 1007:
            out.update(band=str(band), pci=str(pci), arfcn=str(nums[i]),
                       act="NR" if act == 11 else "LTE")
            return out
    return out


def render_work_order(cfg: Cfg) -> None:
    st = state(cfg)
    rows: list[str] = []
    if st:
        rows.append(kv("device",
                       "%s · %s · up %s" % (st.get("model") or "NR7002",
                                            st.get("fw") or "?",
                                            _uptime(st.get("uptime"))), "white"))
        rsrp, sinr = signal_of(st)
        sim = "ready" if st.get("sim", "").endswith("READY") else "no SIM"
        nw = (st.get("nw") or "").replace("MIPC_NW_REGISTER_STATE_", "").lower()
        nw_ok = sim == "ready" and (nw in ("home", "roaming") or ("register" in nw and "not" not in nw))
        rows.append(kv("cellular",
                       "%s · %s · RSRP %s dBm" % (sim, nw or "?", rsrp or "-"),
                       "green" if nw_ok else "amber"))
        if st.get("clat4") or st.get("wan4"):
            rows.append(kv("data", "%s · IPv6 %s" % (
                ("CLAT " + st["clat4"]) if st.get("clat4") else ("WAN " + st["wan4"]),
                st.get("wan6") or "-"), "green"))
    else:
        p = ports(cfg)
        if p["443"] or p["80"]:
            rows.append(kv("device", "web UI up - SSH not readable yet", "amber"))
        else:
            rows.append(kv("device", "not reachable on :80 / :443 / :22", "red"))
    rows.append("")
    nxt = next_stage(cfg)
    for s in work_order(cfg):
        g, ga = GLYPH[s["state"]]
        col = STATE_COLOR[s["state"]]
        mark = ga if ASCII else g
        is_next = (s["num"] == nxt)
        left = style("[%d]" % s["num"], "slate", bold=True) + " " \
            + style(mark, col, bold=True) \
            + style(STAGES[s["num"]], "white", bold=is_next)
        note = s["note"]
        if is_next:
            note = style(("NEXT: " if ASCII else "▶ ") + note, "amber", bold=True)
        rows.append(fit(left, note))
    panel("WORK ORDER", "live from %s  ·  read-only" % cfg.host, rows)


# ---------------------------------------------------------------------------
# stage 1 - connect & SSH
# ---------------------------------------------------------------------------
def first_run_setup(cfg: Cfg, ask_pass: bool = True,
                    ask_serial: bool = True) -> None:
    banner()
    step_header("SETUP", "Devices + the root password to set",
                "serial number = stock web password (printed on the label)")
    if ask_serial:
        serial = ask("Device serial number (label: AZYODC...)",
                     cfg.serial if ask_pass else "")
        if serial:
            cfg.serial = serial
    if not cfg.serial:
        warn("no serial number - nothing saved")
        return
    cfg.host = ask("ODU IP address", cfg.host or DEFAULT_HOST)
    note = ask("Label for this unit (optional, e.g. ghar / shop)",
               cfg.note if ask_pass else "")
    if note:
        cfg.note = note
    if not cfg.web_pass:
        wp = ask_secret("Web UI password (blank = the serial number)")
        cfg.web_pass = wp or cfg.serial
    print()
    info("device           : %s" % device_label(cfg))
    info("web UI password  : %s" % mask_pw(cfg.web_pass))
    if (ask_pass or not cfg.root_pass) and cfg.ask_root:
        print()
        info("The tool logs in over SSH with this password, so pick one you")
        info("will remember. It sets the root + admin shadow hashes (MD5 crypt).")
        rp = ask_secret("Root password to SET on the ODU (blank = web UI password)")
        if rp:
            cfg.root_pass = rp
        elif not cfg.root_pass:
            cfg.root_pass = cfg.web_pass or cfg.serial
        cfg._pass_asked = bool(cfg.root_pass)
    info("root password    : %s" % mask_pw(cfg.root_pass))
    save_config(cfg)
    info("saved to %s  (%d device(s) stored)"
         % (CONFIG_PATH, len(load_store()["devices"])))
    cfg.cred_ready = True


def ssh_set_root_pw_script(tok: str, pw_sq: str) -> str:
    """Remote script (SSH) that sets root's shadow password safely.

    chpasswd/openssl read from a pipe and write the crypt hash directly, so
    the password never depends on a PTY prompt.  ``passwd`` is deliberately
    NOT used here: under plink's PTY it can read the terminal instead of the
    pipe and consume the rest of the script.
    """
    script = r"""M=ZF_@@TOK@@
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
PW='@@PW@@'
OLD=$(grep '^root:' /etc/shadow 2>/dev/null | head -n1 | cut -d: -f2)
if ! grep -q '^root:' /etc/passwd 2>/dev/null; then
    printf 'root:x:0:0:root:/root:/bin/sh\n' >> /etc/passwd
fi
awk 'BEGIN{FS=OFS=":"} $1=="root"{$7="/bin/sh"} {print}' /etc/passwd > /tmp/zf_passwd.new && cat /tmp/zf_passwd.new > /etc/passwd
sed -i 's#/bin/cmdsh#/bin/sh#g' /etc/passwd 2>/dev/null || true
mkdir -p /root
if ! grep -q '^root:' /etc/shadow 2>/dev/null; then
    printf 'root:*:19000:0:99999:7:::\n' >> /etc/shadow
fi
SET=none
if command -v chpasswd >/dev/null 2>&1; then
    printf 'root:%s\n' "$PW" | chpasswd -m >/dev/null 2>&1 && SET=md5
    [ "$SET" = none ] && printf 'root:%s\n' "$PW" | chpasswd --md5 >/dev/null 2>&1 && SET=md5
fi
# Run openssl whenever chpasswd did not set it this run (SET=none), even if a
# previous repair already left a $-hash: chpasswd is absent on this BusyBox, so
# openssl is the only working path, and it must re-apply the requested password
# (fresh salt -> the hash changes -> chg=1) instead of being skipped.
if [ "$SET" = none ] && command -v openssl >/dev/null 2>&1; then
    H=$(printf '%s\n' "$PW" | openssl passwd -1 -stdin 2>/dev/null)
    if [ -n "$H" ]; then
        awk -v h="$H" 'BEGIN{FS=OFS=":"} $1=="root"{$2=h} {print}' /etc/shadow > /tmp/zf_shadow.new && cat /tmp/zf_shadow.new > /etc/shadow && SET=openssl
    fi
fi
NEW=$(grep '^root:' /etc/shadow 2>/dev/null | head -n1 | cut -d: -f2)
chmod 600 /etc/shadow 2>/dev/null || true
printf '%s\n' "$NEW" > /data/root_shadow.line
chmod 600 /data/root_shadow.line 2>/dev/null || true
n=${#NEW}
chg=0
[ -n "$NEW" ] && [ "$NEW" != "$OLD" ] && chg=1
echo "${M}_PWSET_${n}_${chg}_${SET}"
exit 0
"""
    return script.replace("@@TOK@@", tok).replace("@@PW@@", pw_sq)


def telnet_repair_script(tok: str, pw_sq: str) -> str:
    """Root-shell script (telnet :2323 root shell or vendor :23 injection)
    that repairs /etc/passwd + shadow.

    Sets both root and admin to the saved root password with an MD5 crypt
    hash (chpasswd -m, or openssl passwd -1).  MD5 avoids the 8-character DES
    truncation of a 16-char serial.  The hash is also saved to
    /data/root_shadow.line, the LAN SSH ACCEPT rule is restored, and one
    diagnostic line (lengths/prefixes only - never the hash or password) is
    printed for the caller.
    """
    script = r"""M=ZF_@@TOK@@
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
PW='@@PW@@'
UID_NOW=$(id -u 2>/dev/null || echo 0)
mkdir -p /data /root 2>/dev/null
if ! grep -q '^root:' /etc/passwd 2>/dev/null; then
    printf 'root:x:0:0:root:/root:/bin/sh\n' >> /etc/passwd
fi
if ! grep -q '^admin:' /etc/passwd 2>/dev/null; then
    printf 'admin:x:0:0:admin:/:/bin/sh\n' >> /etc/passwd
fi
awk 'BEGIN{FS=OFS=":"} $1=="root"{$7="/bin/sh"} $1=="admin"{$7="/bin/sh"} {print}' /etc/passwd > /tmp/zf_passwd.new && cat /tmp/zf_passwd.new > /etc/passwd
if ! grep -q '^root:' /etc/shadow 2>/dev/null; then
    printf 'root:*:19000:0:99999:7:::\n' >> /etc/shadow
fi
if ! grep -q '^admin:' /etc/shadow 2>/dev/null; then
    printf 'admin:*:19000:0:99999:7:::\n' >> /etc/shadow
fi
SET=none
if command -v chpasswd >/dev/null 2>&1; then
    printf 'root:%s\nadmin:%s\n' "$PW" "$PW" | chpasswd -m >/dev/null 2>&1 && SET=md5
    [ "$SET" = none ] && printf 'root:%s\nadmin:%s\n' "$PW" "$PW" | chpasswd --md5 >/dev/null 2>&1 && SET=md5
fi
RH=$(grep '^root:' /etc/shadow 2>/dev/null | head -n1 | cut -d: -f2)
AH=$(grep '^admin:' /etc/shadow 2>/dev/null | head -n1 | cut -d: -f2)
R1=$(printf '%s' "$RH" | cut -c1)
A1=$(printf '%s' "$AH" | cut -c1)
if [ "$R1" != '$' ] || [ "$A1" != '$' ]; then
    if command -v openssl >/dev/null 2>&1; then
        H=$(printf '%s\n' "$PW" | openssl passwd -1 -stdin 2>/dev/null)
        if [ -n "$H" ]; then
            awk -v h="$H" 'BEGIN{FS=OFS=":"} ($1=="root"||$1=="admin"){$2=h} {print}' /etc/shadow > /tmp/zf_shadow.new && cat /tmp/zf_shadow.new > /etc/shadow && SET=openssl
        fi
    fi
fi
RH=$(grep '^root:' /etc/shadow 2>/dev/null | head -n1 | cut -d: -f2)
AH=$(grep '^admin:' /etc/shadow 2>/dev/null | head -n1 | cut -d: -f2)
R1=$(printf '%s' "$RH" | cut -c1)
A1=$(printf '%s' "$AH" | cut -c1)
chmod 600 /etc/shadow 2>/dev/null || true
if [ -n "$RH" ]; then
    printf '%s\n' "$RH" > /data/root_shadow.line
    chmod 600 /data/root_shadow.line 2>/dev/null || true
fi
iptables -C INPUT -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || true
sync
SHLINK=$(readlink /etc/shadow 2>/dev/null | tr -d ' \r\n')
[ -n "$SHLINK" ] || SHLINK=file
SSHUP=$(netstat -lnt 2>/dev/null | grep -c ':22 ')
echo "${M}_DIAG uid=${UID_NOW} set=${SET} rh=${#RH} ah=${#AH} r1=${R1} a1=${A1} link=${SHLINK} ssh=${SSHUP}"
echo "${M}_DONE"
exit 0
"""
    return script.replace("@@TOK@@", tok).replace("@@PW@@", pw_sq)


def _telnet_repair_result(cfg: Cfg, out: str, tok: str, via: str,
                          probe_ssh: bool = True) -> bool:
    """Validate a telnet repair run and restore the normal SSH login.

    With ``probe_ssh=False`` the function stops once the crypt hash is
    confirmed written to /etc/shadow and returns True without probing SSH.
    That is for the stage-1 "set root password BEFORE enabling SSH" step,
    where dropbear is not up yet, so an SSH probe here would always fail.
    """
    done = ("ZF_%s_DONE" % tok) in out
    m = re.search(r"ZF_%s_DIAG ([^\r\n]*)" % tok, out)
    diag = m.group(1).strip() if m else ""
    if not done:
        bad("%s repair script did not finish" % via)
        if diag:
            info("%s diag: %s" % (via, diag[:200]))
        return False
    info("%s diag: %s" % (via, diag[:200]))
    fields = dict(re.findall(r"(\w+)=([^\s]*)", diag))
    if fields.get("uid") not in (None, "0"):
        bad("%s shell is not root (uid %s) - cannot repair /etc/shadow"
            % (via, fields.get("uid")))
        return False
    if fields.get("set") == "none" or fields.get("r1") != "$" or fields.get("a1") != "$":
        bad("could not write a crypt hash to /etc/shadow over %s" % via)
        info("the hash prefix/lengths are in the diag line above")
        return False
    ok("root + admin password reset over %s (saved root hash kept in /data)"
       % via)
    cfg._login_fail_at = 0.0
    if not probe_ssh:
        # SSH is enabled by the caller next; nothing to probe yet.
        save_config(cfg)
        return True
    found = ssh_login_probe(cfg, attempts=3, quiet=False)
    if found:
        cfg.ssh_ready = True
        save_config(cfg)
        ok("SSH login restored as %s@%s" % (cfg.login_user, cfg.host))
        ssh_bootstrap(SSH(cfg), quiet=True)
        return True
    bad("SSH still rejects admin/root after the %s reset" % via)
    print_ssh_probe_failure(cfg, "SSH probe after telnet reset")
    info("checked the saved, web, serial and root passwords on admin + root")
    info("if /etc/shadow is a symlink (%s) the hash may be on another layer;"
         % (fields.get("link") or "?"))
    info("reboot the ODU (power cycle), then rerun stage 1 option 7")
    return False


def recover_ssh_via_telnet(cfg: Cfg) -> bool:
    """Reset root/admin SSH passwords from the BOOTSTRAP telnet :2323 shell.

    That no-auth root shell only exists if BOOTSTRAP ran on this unit before.
    The transcript is never printed (PTY echo contains the password); only
    the non-secret DIAG line is shown.  On success the normal SSH probe picks
    the working pair and saves it.
    """
    if cfg.dry:
        info("[dry-run] would repair root/admin SSH passwords over telnet :%d"
             % TELNET_PORT)
        return True
    if not port_up(cfg.host, TELNET_PORT, 1.5):
        bad("telnet :%d is not open on %s" % (TELNET_PORT, cfg.host))
        info("it is only created after BOOTSTRAP has run once on this unit")
        info("trying the vendor telnet :%d cmdsh recovery instead ..."
             % VENDOR_TELNET_PORT)
        return False
    pw = cfg.root_pass or cfg.web_pass or cfg.serial
    if not pw:
        bad("no root password saved - set it in [A] (Device IP / serial / passwords)")
        return False
    if not cfg.port:
        cfg.port = 22
    info("telnet :%d root shell is open - repairing /etc/passwd + /etc/shadow"
         % TELNET_PORT)
    tok = _marker_token()
    pw_sq = pw.replace("'", "'\"'\"'")
    out = ""
    try:
        with TelnetShell(cfg.host, TELNET_PORT) as sh:
            if not sh.wait_ready(tok, timeout=12.0):
                bad("telnet :%d connected, but the root shell did not answer"
                    % TELNET_PORT)
                return False
            out = sh.run_script(
                telnet_repair_script(tok, pw_sq),
                "ZF_%s_DONE" % tok, timeout=25.0)
    except OSError as exc:
        bad("telnet :%d failed: %s" % (TELNET_PORT, exc))
        return False
    return _telnet_repair_result(cfg, out, tok, "telnet :%d" % TELNET_PORT)


def recover_ssh_via_vendor_telnet(cfg: Cfg) -> bool:
    """Reset root/admin SSH passwords through the stock vendor telnet :23.

    Unlike :2323 this needs no prior BOOTSTRAP: it logs in as admin with the
    saved web UI password (serial fallback) with one attempt, opens a root
    shell through the verified cmdsh newline/quotes injection, and runs the
    same /etc/passwd + /etc/shadow repair and LAN :22 ACCEPT restore.  Only
    the non-secret DIAG line is shown.
    """
    if cfg.dry:
        info("[dry-run] would repair root/admin SSH over vendor telnet :%d "
             "(cmdsh newline injection)" % VENDOR_TELNET_PORT)
        return True
    if not port_up(cfg.host, VENDOR_TELNET_PORT, 1.5):
        bad("vendor telnet :%d is not open on %s"
            % (VENDOR_TELNET_PORT, cfg.host))
        return False
    pw = cfg.root_pass or cfg.web_pass or cfg.serial
    if not pw:
        bad("no root password saved - set it in [A] (Device IP / serial / passwords)")
        return False
    if not (cfg.web_pass or cfg.serial):
        bad("no web UI password saved for the vendor telnet :%d login"
            % VENDOR_TELNET_PORT)
        info("set it in [A] (Device IP / serial / passwords)")
        return False
    if not cfg.port:
        cfg.port = 22
    info("vendor telnet :%d is open - opening a root shell via cmdsh injection"
         % VENDOR_TELNET_PORT)
    sh = open_vendor_telnet_root(cfg)
    if sh is None:
        return False
    tok = _marker_token()
    pw_sq = pw.replace("'", "'\"'\"'")
    try:
        out = sh.run_script(telnet_repair_script(tok, pw_sq),
                            "ZF_%s_DONE" % tok, timeout=25.0)
    finally:
        sh.close()
    return _telnet_repair_result(cfg, out, tok,
                                 "vendor telnet :%d" % VENDOR_TELNET_PORT)


def recover_ssh_access(cfg: Cfg, note: bool = True) -> bool:
    """Try the available telnet root-shell paths to repair SSH logins.

    Order: BOOTSTRAP's no-auth root shell on :2323 when open, then the stock
    vendor telnet :23 admin/cmdsh console through the verified newline/quotes
    injection.  Both run the same shadow repair script and re-probe SSH.
    """
    if cfg.dry:
        info("[dry-run] would repair root/admin SSH over telnet :%d or vendor "
             "telnet :%d cmdsh injection" % (TELNET_PORT, VENDOR_TELNET_PORT))
        return True
    if port_up(cfg.host, TELNET_PORT, 1.0):
        if note:
            info("telnet :%d is open - trying the root shell recovery first"
                 % TELNET_PORT)
        if recover_ssh_via_telnet(cfg):
            return True
    if port_up(cfg.host, VENDOR_TELNET_PORT, 1.0):
        if note:
            info("vendor telnet :%d is open - trying the cmdsh injection "
                 "recovery ..." % VENDOR_TELNET_PORT)
        if recover_ssh_via_vendor_telnet(cfg):
            return True
        return False
    if note:
        bad("neither telnet :%d nor vendor telnet :%d is open on %s"
            % (TELNET_PORT, VENDOR_TELNET_PORT, cfg.host))
    return False


def stage1_set_root_via_telnet(cfg: Cfg) -> bool:
    """Set the root (+admin) password over the vendor telnet root shell.

    Runs in stage 1 AFTER the vendor telnet enable and BEFORE the SSH enable,
    so the SSH login turned on next authenticates against a known password on
    the first probe instead of needing a later recovery pass.  Opens the stock
    vendor telnet :%d root shell (cmdsh newline injection) and runs the same
    /etc/shadow repair used by recovery.  Defaults to the saved root/web
    password (serial fallback) and prompts only when none is set.  The trailing
    SSH probe is skipped (dropbear is enabled next).  Non-fatal: a failure here
    just means the password is set later, over SSH or the recovery path.
    """ % VENDOR_TELNET_PORT
    if cfg.dry:
        info("[dry-run] would set the root/admin password over vendor telnet :%d "
             "(cmdsh root shell) BEFORE enabling SSH" % VENDOR_TELNET_PORT)
        return True
    pw = cfg.root_pass or cfg.web_pass or cfg.serial
    if interactive() and cfg.ask_root and not pw:
        typed = ask_secret("Root password to set (blank = use the web UI password)")
        if typed:
            pw = typed
    if not pw:
        warn("no root/web password available to set over telnet - skipping")
        info("SSH will be enabled; set the password later with option 5 / option 7")
        return False
    # The telnetd just enabled over the web form may need a moment to listen.
    for _ in range(6):
        if port_up(cfg.host, VENDOR_TELNET_PORT, 1.0):
            break
        time.sleep(1)
    if not port_up(cfg.host, VENDOR_TELNET_PORT, 1.0):
        warn("vendor telnet :%d did not open - will set the password over SSH instead"
             % VENDOR_TELNET_PORT)
        return False
    cfg.root_pass = pw
    save_config(cfg)
    info("vendor telnet :%d open - setting root/admin password via the cmdsh root shell"
         % VENDOR_TELNET_PORT)
    sh = open_vendor_telnet_root(cfg)
    if sh is None:
        warn("could not open the vendor telnet root shell - will set the password over SSH")
        return False
    tok = _marker_token()
    pw_sq = pw.replace("'", "'\"'\"'")
    try:
        out = sh.run_script(telnet_repair_script(tok, pw_sq),
                            "ZF_%s_DONE" % tok, timeout=25.0)
    finally:
        sh.close()
    return _telnet_repair_result(cfg, out, tok,
                                 "vendor telnet :%d" % VENDOR_TELNET_PORT,
                                 probe_ssh=False)


def stage1_enable_telnet(cfg: Cfg, api: "WebUI", interface: str = "LAN") -> bool:
    """Ensure the vendor telnet recovery channel is enabled on `interface`.

    Run FIRST, inside the same authenticated web session as the SSH enable, so
    a root-shell fallback (vendor telnet :%d, cmdsh newline injection) is open
    before we disturb SSH.  Reuses the caller's logged-in `api` - no second web
    login.  Non-fatal: a failure here only costs the recovery channel, so the
    caller continues to the SSH enable regardless of the return value.
    """ % VENDOR_TELNET_PORT
    if cfg.dry:
        info("[dry-run] would enable vendor telnet (recovery channel) on %s "
             "through /cgi-bin/RemMagTELNET.cgi, before SSH" % interface)
        return True
    try:
        now = api.enable_telnet(interface)
    except (RuntimeError, OSError, urllib.error.URLError) as exc:
        warn("vendor telnet enable skipped: %s" % exc)
        info("not fatal - the vendor CGI may already be replaced by LuCI;")
        info("continuing to the SSH enable")
        return False
    if now and now.upper() != interface.upper():
        warn("telnet page reads back '%s' (wanted %s) - continuing" % (now, interface))
        return False
    ok("vendor telnet recovery channel enabled on %s (port %d)"
       % (interface, VENDOR_TELNET_PORT))
    return True


def stage1_enable_ssh(cfg: Cfg) -> bool:
    print()
    if cfg.dry:
        info("[dry-run] would enable vendor telnet (recovery channel) on LAN "
             "through /cgi-bin/RemMagTELNET.cgi FIRST")
        info("[dry-run] would then set the root/admin password over vendor "
             "telnet :%d (cmdsh root shell)" % VENDOR_TELNET_PORT)
        info("[dry-run] would then enable SSH on LAN:22 through /cgi-bin/RemMagSSH.cgi")
        return True
    if port_up(cfg.host, cfg.port or 22):
        found = ssh_login_probe(cfg, attempts=2)
        if found:
            ok("SSH is already enabled and the login works")
            info("nothing to do - the vendor web UI is not needed on this unit")
            cfg.ssh_ready = True
            save_config(cfg)
            return True
        warn("port %s is open, but none of the known passwords log in"
             % (cfg.port or 22))
        print_ssh_probe_failure(cfg)
        if recover_ssh_access(cfg, note=True):
            cfg.ssh_ready = True
            save_config(cfg)
            return True
        info("trying the vendor web UI to re-apply SSH ...")
    if not cfg.web_pass:
        cfg.web_pass = ask_secret("ODU web UI password (serial number)") or cfg.serial
    api = web_login(cfg)
    if not api:
        bad("web login failed - check the password / that the ODU answers on http")
        info("default password is the serial number printed on the label")
        info("if the LuCI gateway scripts are already deployed the vendor CGI")
        info("is gone, which is fine: use stage 1 option 4 to test SSH")
        return False
    ok("web UI login ok")
    # Telnet FIRST: open the vendor telnet recovery channel in this same web
    # session before touching SSH, so a root-shell fallback exists if the SSH
    # ACL or password handling misbehaves below.
    stage1_enable_telnet(cfg, api, "LAN")
    # Root password SECOND: use that just-opened telnet root shell to set a
    # known root/admin password, so the SSH login enabled below authenticates
    # on the first probe instead of needing a later recovery pass.
    stage1_set_root_via_telnet(cfg)
    iface = ask("SSH access interface (LAN/WAN/Both/Disable)", "LAN").upper()
    if iface not in ("LAN", "WAN", "BOTH", "DISABLE"):
        iface = "LAN"
    port_s = ask("SSH port", str(cfg.port or 22))
    try:
        port = int(port_s or 22)
    except ValueError:
        port = 22
    cfg.port = port
    try:
        now = api.enable_ssh(iface, port)
    except (RuntimeError, OSError, urllib.error.URLError) as exc:
        bad("could not write the SSH page: %s" % exc)
        return False
    if now.upper() != iface:
        warn("page reads back '%s' (wanted %s)" % (now, iface))
    else:
        ok("SSH enabled on %s, port %s" % (iface, port))
    for _ in range(20):
        if port_up(cfg.host, port):
            break
        time.sleep(2)
    if not port_up(cfg.host, port):
        bad("port %s did not open" % port)
        return False
    ok("port %s is open" % port)
    # The stock ACL accepts LAN 80/443/53 but drops :22, so the vendor SSH
    # setting can look enabled while every login times out.  Dropbear can
    # also need a few seconds after RemMagSSH is applied: probe twice with
    # retries before declaring failure.
    found = ssh_login_probe(cfg, attempts=2)
    if not found:
        cfg.ssh_ready = False
        save_config(cfg)
        warn("port %s answers, but no known account logged in" % port)
        print_ssh_probe_failure(cfg)
        info("tried admin/root with saved, web, serial and root passwords")
        if recover_ssh_access(cfg, note=True):
            cfg.ssh_ready = True
            save_config(cfg)
            return True
        info("the vendor ACL may still be dropping :%s, or the daemon is not ready" % port)
        if port == 22:
            info("wait 10 s and run option 4 (test SSH), or option 7 (telnet recovery)")
            info("from the telnet root shell run:")
            info("  iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT")
        else:
            info("wait 10 s and run option 4 (test SSH) with the right --port")
            info("or run option 7 (telnet :%d / vendor :%d recovery)"
                 % (TELNET_PORT, VENDOR_TELNET_PORT))
        return False
    if port == 22:
        tok = _marker_token()
        rc, out = SSH(cfg).run(
            "M=ZF_%s\n"
            "iptables -C INPUT -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || "
            "iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || true\n"
            "echo \"${M}_ACL\"\nexit 0\n" % tok, timeout=20)
        if rc == 0 and ("ZF_%s_ACL" % tok) in (out or ""):
            ok("LAN SSH allowed through the vendor ACL")
    cfg.ssh_ready = True
    save_config(cfg)
    return True


def retire_vendor_telnet(cfg: Cfg) -> None:
    """Silently shut the vendor telnet :23 console once SSH + a password work.

    The stock cmdsh telnet on :23 is used only to gain the first root shell on a
    fresh unit.  Once the SSH login is confirmed there is no reason to leave an
    unauthenticated console exposed, so kill telnetd and disable any telnet init
    (the watchdog also keeps telnetd down on every tick).  Best-effort and
    quiet - never blocks or warns.
    """
    if cfg.dry:
        return
    try:
        SSH(cfg).run(
            "killall -9 telnetd 2>/dev/null || true\n"
            "for f in /etc/init.d/telnet /etc/init.d/telnetd /etc/init.d/utelnetd; do\n"
            "    [ -x \"$f\" ] && { \"$f\" stop >/dev/null 2>&1 || true; "
            "\"$f\" disable >/dev/null 2>&1 || true; }\n"
            "done\n"
            "exit 0\n", timeout=20)
    except (RuntimeError, OSError, subprocess.SubprocessError):
        pass


def set_root_password(cfg: Cfg, ssh: SSH) -> bool:
    if ssh.cfg.dry:
        info("[dry-run] would set the root password and save /data/root_shadow.line")
        return True
    pw = cfg.root_pass
    if interactive() and cfg.ask_root and not cfg._pass_asked:
        hint = "Root password to set (blank = %s)" % (
            "keep the saved one" if pw else "use the web UI password")
        typed = ask_secret(hint)
        if typed:
            pw = cfg.root_pass = typed
    cfg._pass_asked = False
    if not pw:
        pw = cfg.web_pass or cfg.serial
    if not pw:
        bad("no root password yet - run stage 1 option 5 (setup) first")
        return False
    cfg.root_pass = pw
    prev_user, prev_pass = cfg.login_user, cfg.login_pass
    save_config(cfg)
    if not ensure_login(cfg, label="set root password", force=True,
                        attempts=2, quiet=False):
        bad("SSH login is not working - run stage 1 option 4 / option 1 first")
        return False
    pw_sq = pw.replace("'", "'\"'\"'")
    set_ok = False
    last_out = ""
    for attempt in range(2):
        tok = _marker_token()
        script = ssh_set_root_pw_script(tok, pw_sq)
        rc, out = ssh.run(script, timeout=60, user=ssh.user_name())
        last_out = out
        m = re.search(r"ZF_%s_PWSET_(\d+)_(\d)_(\w+)" % tok, out or "")
        if rc == 0 and m and int(m.group(1)) > 0 and m.group(2) == "1":
            set_ok = True
            break
        if attempt == 0 and not ensure_login(
                cfg, label="set root password retry", force=True,
                attempts=1, quiet=True):
            break
    if not set_ok:
        warn("could not set the root password (continuing)")
        if last_out:
            info(ssh_error_line(last_out, ssh.user_name(), cfg.host))
        return False
    ok("root password set (%s) + shadow line saved to /data" % mask_pw(pw))
    cfg.ssh_ready = True
    # Changing root's shadow entry can invalidate what the vendor dropbear
    # accepted before.  Verify the new password on the saved user + admin +
    # root (brief dropbear delays are retried), then the old pair.
    cands: list[tuple[str, str]] = []

    def addc(u: str, p: str) -> None:
        if u and p and (u, p) not in cands:
            cands.append((u, p))

    if prev_user:
        addc(prev_user, pw)
    addc(cfg.user or "admin", pw)
    addc("admin", pw)
    addc("root", pw)
    if prev_pass:
        if prev_user:
            addc(prev_user, prev_pass)
        addc("admin", prev_pass)
        addc("root", prev_pass)
    chosen = ("", "")
    for rnd in range(3):
        for u, p in cands:
            cfg.login_user, cfg.login_pass = u, p
            if SSH(cfg)._check(timeout=15):
                chosen = (u, p)
                break
        if chosen[0]:
            break
        if rnd < 2:
            time.sleep(2.0)
    if chosen[0]:
        cfg.login_user, cfg.login_pass = chosen
        if chosen[1] == pw:
            ok("SSH login now uses %s + the new password" % chosen[0])
        else:
            ok("SSH login still uses %s + the previous password" % chosen[0])
            info("the root password was changed separately; this login still works")
        save_config(cfg)
        retire_vendor_telnet(cfg)
        return True
    cfg.login_user, cfg.login_pass = prev_user, prev_pass
    save_config(cfg)
    warn("root password was changed, but SSH re-login is not working yet")
    info("the next attempt re-probes admin/root with the new password")
    return False


FRAG = """# --- ZyxelFlow: keep SSH + root shadow after reboot ---
# The stock ACL accepts LAN 80/443/53 but silently drops :22.
iptables -C INPUT -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || \\
    iptables -I INPUT 1 -i br0 -p tcp --dport 22 -j ACCEPT 2>/dev/null || true
if [ -f /data/root_shadow.line ]; then
    HASH=$(tr -d '\\r\\n' < /data/root_shadow.line)
    HASH=${HASH#root:}
    if [ -n "$HASH" ]; then
        awk -v h="$HASH" 'BEGIN{FS=OFS=":"} $1=="root"{$2=h}1' /etc/shadow > /tmp/shadow.new && mv /tmp/shadow.new /etc/shadow
        chmod 600 /etc/shadow
    fi
fi
[ -x /etc/init.d/dropbear ] && /etc/init.d/dropbear enable 2>/dev/null
[ -x /etc/init.d/sshd ] && /etc/init.d/sshd enable 2>/dev/null
mkdir -p /root
"""


def persist_ssh(cfg: Cfg, ssh: SSH) -> bool:
    if ssh.cfg.dry:
        info("[dry-run] would back up rc.local, write the gateway rc.local,")
        info("          merge /data/zf_frag and restore the root shadow line")
        return True
    if not ensure_login(cfg, label="persist SSH", attempts=2, quiet=False):
        bad("SSH login is not working - persistence skipped")
        return False
    # 1. write the fragment that restores the root shadow line on every boot
    if not write_remote(ssh, "/data/zf_frag", FRAG, 0o644, timeout=45):
        warn("persistence: /data/zf_frag was not written")
        return False
    # 2. back up the stock rc.local, replace it with the gateway one when it is stock
    rc_now = ""
    try:
        rc_now = payload("rc.local")
    except RuntimeError:
        rc_now = ""
    ssh.run(
        "[ -f /etc/rc.local ] && [ ! -f /data/rc.local.stock ] && cp /etc/rc.local /data/rc.local.stock\n"
        "exit 0\n", timeout=45)
    if rc_now:
        if write_remote(ssh, "/etc/rc.local", rc_now, 0o755, timeout=60):
            info("rc.local updated (stock copy in /data/rc.local.stock)")
        else:
            warn("persistence: /etc/rc.local was not replaced")
            return False
    # 3. merge the fragment before 'exit 0' and restore the shadow line right now
    good = False
    for attempt in range(2):
        tok = _marker_token()
        script = "M=ZF_%s\n" % tok + r"""
if ! grep -q 'ZyxelFlow' /etc/rc.local 2>/dev/null; then
    n=$(grep -n '^exit 0' /etc/rc.local 2>/dev/null | head -n1 | cut -d: -f1)
    if [ -n "$n" ]; then
        head -n $((n-1)) /etc/rc.local > /tmp/rc.new
        cat /data/zf_frag >> /tmp/rc.new
        tail -n +$n /etc/rc.local >> /tmp/rc.new
        mv /tmp/rc.new /etc/rc.local
    else
        cat /data/zf_frag >> /etc/rc.local
    fi
fi
chmod 755 /etc/rc.local
if [ -s /data/root_shadow.line ]; then
    HASH=$(tr -d '\r\n' < /data/root_shadow.line)
    HASH=${HASH#root:}
    if [ -n "$HASH" ]; then
        awk -v h="$HASH" 'BEGIN{FS=OFS=":"} $1=="root"{$2=h}1' /etc/shadow > /tmp/shadow.new && mv /tmp/shadow.new /etc/shadow
        chmod 600 /etc/shadow
    fi
fi
mkdir -p /root
echo "${M}_PERSIST"
exit 0
"""
        rc, out = ssh.run(script, timeout=60)
        if rc == 0 and ("ZF_%s_PERSIST" % tok) in (out or ""):
            good = True
            break
        if attempt == 0 and not ensure_login(
                cfg, label="persist SSH retry", attempts=1, quiet=True):
            break
    if good:
        ok("rc.local keeps SSH/shadow after reboot")
    else:
        warn("persistence fragment not applied")
    return good


def stage1(cfg: Cfg) -> None:
    while True:
        st = state(cfg)
        step_header("STAGE 1", "Connect & SSH",
                    "web UI -> telnet recovery -> enable SSH -> root password -> persist")
        panel("options", "vendor web UI (HTTP) + ssh", [
            two_col("1", "Enable telnet recovery + SSH via the web UI",
                    "telnet first, then LAN:22", "green"),
            two_col("2", "Set the root password", mask_pw(cfg.root_pass), "blue"),
            two_col("3", "Persist SSH + shadow across reboots", "rc.local + /data", "teal"),
            two_col("4", "Test the SSH login", "read-only", "cyan"),
            two_col("5", "Devices: add / switch / edit", "profiles", "violet"),
            two_col("6", "Vendor web page state", "RemMagSSH + RemMagTELNET read-back", "amber"),
            two_col("7", "Recover SSH via vendor telnet :23",
                    "cmdsh injection + reset shadow", "red"),
            "",
            two_col("i", "SSH now", ("yes, " + st.get("model", "")) if st else "no",
                    "dim"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            stage1_enable_ssh(cfg)
            pause(cfg)
        elif ch == "2":
            ssh = SSH(cfg)
            if ssh.check():
                set_root_password(cfg, ssh)
            else:
                bad("SSH is not answering yet - run option 1 first")
            pause(cfg)
        elif ch == "3":
            ssh = SSH(cfg)
            if ssh.check():
                persist_ssh(cfg, ssh)
            else:
                bad("SSH is not answering yet")
            pause(cfg)
        elif ch == "4":
            ssh = SSH(cfg)
            cmd = "uname -a; echo; cat /tmp/sysinfo/model 2>/dev/null\nexit 0\n"
            rc, out = ssh.run(cmd, timeout=30)
            if rc != 0 and ensure_login(cfg, label="SSH test", force=True,
                                        attempts=2, quiet=False):
                ssh = SSH(cfg)
                rc, out = ssh.run(cmd, timeout=30)
            if rc != 0:
                bad("SSH login failed: %s"
                    % ssh_error_line(out, ssh.user_name(), cfg.host))
                print_ssh_probe_failure(cfg, "SSH probe")
                info("checked admin/root with saved, web, serial and root passwords")
                if recover_ssh_access(cfg, note=True):
                    ssh = SSH(cfg)
                    rc, out = ssh.run(cmd, timeout=30)
                if rc != 0:
                    info("wait 10 s after enabling SSH, or type the current password")
                    info("in [A] (device IP / serial / passwords) and test again")
                    info("or run option 7 (telnet :%d / vendor :%d recovery)"
                         % (TELNET_PORT, VENDOR_TELNET_PORT))
            if rc == 0:
                ok("SSH login works as %s@%s" % (ssh.user_name(), cfg.host))
                lines = [l.strip() for l in (out or "").splitlines() if l.strip()]
                pick = next((l for l in lines if l.startswith("Linux ")), None)
                if pick or lines:
                    info((pick or lines[0])[:120])
                cfg.ssh_ready = True
                save_config(cfg)
                ssh_bootstrap(ssh)
            pause(cfg)
        elif ch == "5":
            device_menu(cfg)
            pause(cfg)
        elif ch == "6":
            api = web_login(cfg)
            if not api:
                warn("vendor web UI (CGI) is not answering")
                info("after the LuCI deploy the vendor CGI is replaced by uhttpd;")
                info("that is expected - use option 4 to test SSH instead")
            else:
                try:
                    ok("RemMagSSH: %s" % api.ssh_state())
                except (RuntimeError, OSError) as exc:
                    bad(str(exc))
                try:
                    tfields = api.telnet_state()
                    iface = tfields.get("TELNETAccessInterface", "?")
                    ok("RemMagTELNET: interface=%s" % iface)
                except (RuntimeError, OSError) as exc:
                    bad(str(exc))
            pause(cfg)
        elif ch == "7":
            recover_ssh_access(cfg, note=True)
            pause(cfg)
        else:
            bad("no such option: " + ch)
        refresh(cfg)


# ---------------------------------------------------------------------------
# stage 2 - carrier unlock
# ---------------------------------------------------------------------------
BAND_MASK = ('"00000082","00000091","0000000500000080",'
             '"000000050000008000002000"')


def stage2_show(cfg: Cfg) -> None:
    if cfg.dry:
        info("[dry-run] would read AT+ESMLCK? / AT+EMMCHLCK? / AT+EDMFAPP")
        return
    st = state(cfg, force=True)
    if not st:
        bad("SSH is not up - stage 1 first")
        return
    tbl = parse_esmlck(st.get("esmlck", ""))
    rsrp, sinr = signal_of(st)
    cell = cell_of(st)
    rows = [
        kv("IMEI", st.get("imei") or "?", "white"),
        kv("ESMLCK", "unlocked (all groups state 2/4)" if tbl["unlocked"]
           else ("%d group(s) locked" % len(tbl["locked"]) if tbl["groups"]
                 else "unreadable"),
           "green" if tbl["unlocked"] else "red"),
        kv("cell lock", (st.get("emmch") or "-"), "slate"),
        kv("SIM", (st.get("sim") or "-").replace("MIPC_SIM_STATUS_", ""), "white"),
        kv("network", (st.get("nw") or "-").replace("MIPC_NW_REGISTER_STATE_", ""),
           "green" if "HOME" in (st.get("nw") or "") else "amber"),
        kv("band / PCI / ARFCN", "%s / %s / %s" % (cell["band"] or "-",
                                                   cell["pci"] or "-",
                                                   cell["arfcn"] or "-"), "white"),
        kv("TAC", cell["tac"] or "-", "slate"),
        kv("RSRP / SINR", "%s dBm / %s dB" % (rsrp or "-", sinr or "-"), "teal"),
    ]
    panel("carrier state  (live)", None, rows)
    if tbl["groups"]:
        rows2 = []
        for g in tbl["groups"]:
            rows2.append(kv("group %d" % g["cat"],
                            "%s  set=%d  retry=%d" % (
                                ESMLCK_STATE.get(g["state"], "state=%d" % g["state"]),
                                g["size"], g["retry"]),
                            "green" if g["state"] in (2, 4) else "red"))
        panel("ESMLCK groups", "2 = unlocked, 4 = permanently disabled", rows2)


def stage2_apply(cfg: Cfg) -> None:
    if cfg.dry:
        info("[dry-run] would read AT+ESMLCK?, ask/pick the code, then run")
        info("          AT+ESMLCK=0,0,\"<code>\" / 0,3 / 0,4 and verify")
        return
    st = state(cfg, force=True)
    if not st:
        bad("SSH is not up - stage 1 first")
        return
    ssh = SSH(cfg)
    unlock_esmlck(cfg, ssh, st)
    refresh(cfg)


def detect_sim_mode(cfg: Cfg, ssh: "SSH | None" = None,
                    refresh_state: bool = False) -> str:
    """Return 'esim' or 'psim' without writing anything to the modem.

    Order: saved profile -> /data/sim_mode -> AT+ESIMMAP? -> IMSI prefix.
    2 = eSIM slot, 1 = pSIM slot.  Airtel IMSIs start with 404 and Jio
    with 405, so the prefix is only a tie-breaker.
    """
    if cfg.sim_mode in ("esim", "psim"):
        return cfg.sim_mode
    if cfg.dry:
        return cfg.sim_mode or ""
    ssh = ssh or SSH(cfg)
    if not ssh.check():
        return ""
    rc, out = ssh.run(r"""
echo "MODE=$(tr -d ' \r\n' < /data/sim_mode 2>/dev/null)"
echo "ESIMMAP=$(mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)"
echo "IMSI=$(mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n1)"
exit 0
""", timeout=45)
    vals: dict = {}
    for line in (out or "").splitlines():
        line = line.strip()
        if line.startswith(("MODE=", "ESIMMAP=", "IMSI=")):
            k, _, v = line.partition("=")
            vals[k] = v.strip()
    mode = (vals.get("MODE") or "").lower()
    if mode not in ("esim", "psim"):
        if vals.get("ESIMMAP") == "2":
            mode = "esim"
        elif vals.get("ESIMMAP") == "1":
            mode = "psim"
        elif (vals.get("IMSI") or "").startswith("404"):
            mode = "esim"
        elif (vals.get("IMSI") or "").startswith("405"):
            mode = "psim"
    if mode in ("esim", "psim"):
        cfg.sim_mode = mode
        save_config(cfg)
        info("active SIM slot: %s (ESIMMAP %s, IMSI %s)"
             % (mode, vals.get("ESIMMAP") or "?", vals.get("IMSI") or "?"))
        if refresh_state:
            refresh(cfg)
    return mode


def stage2_radio(cfg: Cfg, auto: bool = False, refresh_state: bool = True) -> bool:
    if refresh_state:
        st = state(cfg, force=True)
        if not st and not cfg.dry:
            bad("SSH is not up")
            return False
    ssh = SSH(cfg)
    print()
    info("band mask (LTE B1/B3/B40 + NR n1/n3/n40/n78), RAT and APN")
    mode = detect_sim_mode(cfg, ssh, refresh_state=False)
    if auto:
        rat = "19"
        # eSIM: cm owns the APN (airtelfwamdu.com) - never overwrite the
        # pSIM profile or CGDCONT context here.  The radio can still be
        # set to the same LTE/NR mask, which every carrier uses.
        # Unknown slot = leave the APN alone (a stock eSIM path must not
        # be broken by a wrong APN because detection failed).
        # pSIM: only pin the APN here when the user set one explicitly; an
        # un-pinned pSIM is auto-detected from its IMSI at data bring-up
        # (Jio / VI / BSNL / Airtel), so detection drives the carrier.
        write_apn = mode == "psim" and cfg.apn_explicit
        apn = (cfg.apn or "jionet") if write_apn else "airtelfwamdu.com"
        if mode == "esim":
            info("full deploy: RAT %s + vendor APN %s (eSIM legacy/management)" % (rat, apn))
            info("note: Airtel eSIM data service is discontinued; pSIM is the internet path")
        elif mode == "psim" and write_apn:
            info("full deploy: RAT %s + APN %s (pSIM, pinned)" % (rat, apn))
        elif mode == "psim":
            apn = cfg.apn or "jionet"
            info("full deploy: RAT %s (pSIM) - APN auto-detected from the SIM "
                 "(Jio/VI/BSNL/Airtel)" % rat)
        else:
            apn = cfg.apn or "jionet"
            info("full deploy: RAT %s only - SIM slot unknown, APN untouched"
                 % rat)
    else:
        rat = ask("RAT (3=4G only, 15=5G only, 19=4G/5G, 21=3G/4G/5G)", "19")
        apn = ask("APN ('auto' = detect from SIM: Jio/VI/BSNL/Airtel)",
                  cfg.apn if cfg.apn_explicit else "auto")
        write_apn = bool(apn) and apn.strip().lower() != "auto"
        if mode == "esim":
            warn("unit is on eSIM - writing a pSIM APN can break the vendor path")
        shown = apn if write_apn else "auto-detect"
        if not confirm("write band mask + RAT %s + APN %s?" % (rat, shown), True, cfg):
            return False
    if write_apn:
        cfg.apn = apn
        cfg.apn_explicit = True
    elif not auto:
        cfg.apn_explicit = False
    save_config(cfg)
    apn_sq = apn.replace("'", "'\"'\"'")
    script = "mkdir -p /data\n"
    if write_apn:
        script += "printf '%%s\\n' '%s' > /data/custom_apn\n" % apn_sq
    script += (
        "mipc_wan_cli --at_cmd 'AT+EPBSEH=%s' 2>&1 | tail -2\n"
        "mipc_wan_cli --nw_set_rat %s 2>&1 | tail -1\n"
        "mipc_wan_cli --at_cmd 'AT+ERAT=%s' 2>&1 | tail -1\n"
        % (BAND_MASK, rat, rat))
    if write_apn:
        script += (
            "mipc_wan_cli --at_cmd 'AT+CGDCONT=1,\"IPV4V6\",\"%s\"' 2>&1 | tail -1\n"
            "mipc_wan_cli --at_cmd 'AT+CGDCONT=2,\"IPV4V6\",\"%s\"' 2>&1 | tail -1\n"
            "mipc_wan_cli --apn_ia_set '{\"apn\":\"%s\",\"protocol\":3,\"roaming_protocol\":3}' 2>&1 | tail -2\n"
            % (apn_sq, apn_sq, apn_sq))
    script += (
        "mipc_wan_cli --at_cmd 'AT+EPBSEH?' 2>&1 | tr -d '\\r' | grep -o '+EPBSEH:.*'\n"
        "exit 0\n")
    rc, out = ssh.run(script, timeout=120)
    if cfg.dry:
        info("[dry-run] band mask / RAT / APN not written")
        return True
    lines = [ln.strip() for ln in (out or "").splitlines()
             if ln.strip() and "Using username" not in ln]
    ep_line = next((ln for ln in reversed(lines) if "+EPBSEH:" in ln), "")
    if rc == 0:
        ok("radio settings written")
        if ep_line or lines:
            info((ep_line or lines[-1])[:120])
        if refresh_state:
            refresh(cfg)
        return True
    bad("failed: %s" % (out or "").strip()[:140])
    if refresh_state:
        refresh(cfg)
    return False


def stage2_cell_lock(cfg: Cfg, auto: bool = False, refresh_state: bool = True) -> bool:
    if refresh_state:
        st = state(cfg, force=True)
        if not st and not cfg.dry:
            bad("SSH is not up")
            return False
    ssh = SSH(cfg)
    print()
    info("clears the MediaTek EMM cell lock and re-inits the modem (FPLMN)")
    if not auto and not confirm("clear the cell lock now?", True, cfg):
        return False
    script = (
        "echo '--- cell_lock ---'\n"
        "mipc_wan_cli --at_cmd 'AT+EMMCHLCK=0' 2>&1 | tr -d '\\r' | tail -2\n"
        "mipc_wan_cli --at_cmd 'AT+CFUN=0' 2>&1 | tr -d '\\r' | tail -1\n"
        "sleep 6\n"
        "mipc_wan_cli --at_cmd 'AT+CFUN=1' 2>&1 | tr -d '\\r' | tail -1\n"
        "sleep 10\n"
        "mipc_wan_cli --at_cmd 'AT+EMMCHLCK?' 2>&1 | tr -d '\\r' | tail -3\n"
        "exit 0\n")
    rc, out = ssh.run(script, timeout=150)
    body = (out or "").split("--- cell_lock ---", 1)[-1]
    lines = [ln.strip() for ln in body.splitlines()
             if ln.strip() and "Using username" not in ln]
    if lines:
        print("  " + style(" | ".join(lines)[-160:], "dim"))
    if cfg.dry:
        info("[dry-run] cell lock not changed")
        return True
    if rc == 0:
        ok("cell lock cleared, modem re-initialised")
        if refresh_state:
            refresh(cfg)
        return True
    bad("cell lock clear failed")
    if refresh_state:
        refresh(cfg)
    return False


# ---------------------------------------------------------------------------
# SIM slot switch (eSIM / pSIM) - no profile is ever deleted
# ---------------------------------------------------------------------------
SIM_PROFILE = {
    "esim": {
        "label": "eSIM (Airtel)",
        "esimmap": "2",
        "apns": "airtelfwamdu.com airtelgprs.com",
        "primary": "airtelfwamdu.com",
    },
    "psim": {
        "label": "pSIM",
        "esimmap": "1",
        "apns": "jionet",
        "primary": "jionet",
    },
}


def sim_apply(cfg: Cfg, mode: str, auto: bool = False,
              refresh_state: bool = True) -> bool:
    """Flip the SIM slot with /data/sim_switch.sh (profiles are never erased)."""
    prof = SIM_PROFILE[mode]
    # pSIM carrier is generic (Jio / VI / BSNL / Airtel).  When the user pinned
    # an APN it drives the data call; otherwise the device auto-detects it from
    # the live IMSI.  eSIM stays on the vendor Airtel APN that cm owns.
    psim_explicit = (mode == "psim" and cfg.apn_explicit and bool(cfg.apn)
                     and cfg.apn.strip().lower() != "auto")
    if mode != "psim":
        primary_apn = prof["primary"]
    elif psim_explicit:
        primary_apn = cfg.apn
    else:
        primary_apn = "auto-detect from SIM"
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up - stage 1 first")
        return False
    if not cfg.dry:
        ssh_bootstrap(ssh, quiet=True)
    if not auto and mode == "esim":
        warn("Airtel eSIM data service is discontinued: this restores the legacy "
             "management/vendor slot only; the pSIM is the internet path")
    if not auto and not confirm(
            "switch to %s now? (eSIM profiles and user data are kept)"
            % prof["label"], True, cfg):
        return False
    if cfg.dry:
        if mode == "psim":
            info("[dry-run] would write /data/psim_apn=%s" % primary_apn)
        info("[dry-run] would run /data/sim_switch.sh %s --manual" % mode)
        info("  AT+CFUN=4 -> AT+ESIMMAP=%s -> 25 s -> AT+CFUN=1, APN %s"
             % (prof["esimmap"], primary_apn))
        return True
    print()
    info("switching to %s via /data/sim_switch.sh (profiles stay intact)"
         % prof["label"])
    if mode == "psim":
        # Pin the IMSI prefix from the live SIM either way so the switch's
        # slot-confirmation gate matches any Indian pSIM.  When the user pinned
        # an APN, write it to /data/psim_apn; otherwise clear psim_apn and the
        # custom_apn so the on-device switch auto-detects the carrier from the
        # live IMSI (Jio / VI / BSNL / Airtel) rather than reusing a stale one.
        if psim_explicit:
            apn_sq = cfg.apn.replace("'", "'\"'\"'")
            pre = (
                "printf '%%s\\n' '%s' > /data/psim_apn\n"
                "IMSI=$(mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n1)\n"
                "[ -n \"$IMSI\" ] && printf '%%s\\n' \"$(echo \"$IMSI\" | cut -c1-3)\" > /data/psim_prefix\n"
                "echo ZF_PSIM_APN=$(cat /data/psim_apn 2>/dev/null)\n"
                "exit 0\n" % apn_sq)
            prc, pout = ssh.run(pre, timeout=45)
            if ("ZF_PSIM_APN=%s" % cfg.apn) in (pout or ""):
                info("pSIM APN pinned to %s (used by the slot switch + data call)"
                     % cfg.apn)
            else:
                warn("could not pre-write /data/psim_apn - the switch will "
                     "auto-detect the APN from the SIM instead")
        else:
            pre = (
                "rm -f /data/psim_apn /data/custom_apn 2>/dev/null\n"
                "IMSI=$(mipc_wan_cli --at_cmd 'AT+CIMI' 2>/dev/null | grep -oE '[0-9]{14,15}' | head -n1)\n"
                "[ -n \"$IMSI\" ] && printf '%%s\\n' \"$(echo \"$IMSI\" | cut -c1-3)\" > /data/psim_prefix\n"
                "echo ZF_PSIM_AUTO=1\n"
                "exit 0\n")
            ssh.run(pre, timeout=45)
            info("pSIM APN: auto-detect from the SIM (Jio/VI/BSNL/Airtel)")
    rc, out = ssh.run(
        "[ -x /data/sim_switch.sh ] || { echo ZF_NO_SWITCH_SCRIPT; exit 0; }\n"
        "/data/sim_switch.sh %s --manual 2>&1\nexit 0\n" % mode, timeout=340)
    txt = out or ""
    if "ZF_NO_SWITCH_SCRIPT" in txt:
        bad("/data/sim_switch.sh is missing - deploy stage 4 first")
        return False
    tags: dict = {}
    for line in txt.splitlines():
        line = line.strip()
        if line.startswith("ZF_") and "=" in line:
            k, _, v = line.partition("=")
            tags[k] = v.strip()
    if "ZF_SIM_APPLIED" not in txt:
        bad("SIM switch did not finish (rc=%s)" % rc)
        if txt:
            info(txt.strip()[-180:])
        info("saved mode is '%s' with APN %s - the boot watchdog keeps "
             "enforcing it" % (mode, primary_apn))
        if refresh_state:
            refresh(cfg)
        return False
    if tags.get("ZF_SLOT") == "bad":
        bad("%s not confirmed: modem reports %s"
            % (prof["label"], tags.get("ZF_ESIMMAP") or "unknown slot"))
        info("mode '%s' is saved; reboot or re-run to let the guard retry" % mode)
        if refresh_state:
            refresh(cfg)
        return False
    imsi = tags.get("ZF_IMSI", "")
    # eSIM is Airtel (404); a pSIM may be any Indian MNO (404 BSNL/Airtel,
    # 405 Jio), so only flag a pSIM IMSI that is not Indian at all.
    want_prefix = "404" if mode == "esim" else "40"
    ok("%s selected" % prof["label"])
    cfg.sim_mode = mode
    save_config(cfg)
    info("ESIMMAP %s | IMSI %s | APN %s"
         % (tags.get("ZF_ESIMMAP", "?"), imsi or "?",
            tags.get("ZF_APN", "?")))
    if tags.get("ZF_CCID"):
        info("ICCID %s | %s" % (tags["ZF_CCID"], tags.get("ZF_COPS", "")))
    info("registration %s | IPv6 %s"
         % ((tags.get("ZF_REG", "?") or "?").replace(
             "MIPC_NW_REGISTER_STATE_", ""),
            tags.get("ZF_V6", "none") or "none"))
    if imsi and not imsi.startswith(want_prefix):
        warn("IMSI does not look like the selected SIM (%s...)" % want_prefix)
    if mode == "esim":
        if tags.get("ZF_DATA") == "ok":
            ok("eSIM management/vendor path ready (cm %s, gretap1 %s, in br0 %s)"
               % (tags.get("ZF_CM", "?"), tags.get("ZF_GRE", "?"),
                  tags.get("ZF_BR", "?")))
        else:
            warn("eSIM selected, but the legacy vendor/management path is not ready yet")
            info("run stage 4 -> 3 to heal the vendor path")
        warn("Airtel eSIM data service is discontinued - no internet is expected "
             "on eSIM; switch to pSIM for internet")
    elif tags.get("ZF_DATA") == "ok":
        ok("data path ready (IPv4 default route via ccmni/CLAT)")
    else:
        warn("pSIM selected, but no IPv4/default route yet")
        info("run stage 4 -> 3 to retry the pSIM data call")
    if tags.get("ZF_PING") == "ok":
        ok("internet reachable (ping 8.8.8.8)")
    if refresh_state:
        refresh(cfg)
    return True


def sim_auto_toggle(cfg: Cfg) -> None:
    """Turn the hot-plug auto-switch on/off from the tool (no LuCI needed)."""
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up")
        return
    st = state(cfg, force=True) or {}
    cur = (st.get("simauto") or "on").strip() or "on"
    want = ask("Auto-switch (hot-plug) on/off",
               "off" if cur != "off" else "on").strip().lower()
    if want in ("0", "no", "false", "disable", "disabled", "hide"):
        want = "off"
    elif want in ("1", "yes", "true", "enable", "enabled", "show"):
        want = "on"
    if want not in ("on", "off"):
        bad("say on or off")
        return
    if cfg.dry:
        info("[dry-run] would write /data/sim_auto = %s" % want)
        return
    rc, out = ssh.run(
        "echo %s > /data/sim_auto\n"
        "chmod 644 /data/sim_auto\n"
        "rm -f /data/sim_auto_hold /data/sim_auto_fail 2>/dev/null\n"
        "if [ -x /data/sim_auto.sh ] && ! ps | grep -q '[s]im_auto.sh'; then\n"
        "    nohup /data/sim_auto.sh >/dev/null 2>&1 &\n"
        "fi\n"
        "echo ZF_AUTO=%s\n"
        "exit 0\n" % (want, want), timeout=45)
    if ("ZF_AUTO=" + want) in (out or ""):
        ok("auto-switch %s" % want)
        if want == "on":
            info("pSIM insert/remove switches slots after the hysteresis window")
        else:
            info("manual only: use options 1/2 or ZyxelFlow.py esim|psim")
    else:
        bad("could not update /data/sim_auto")
    refresh(cfg)


def stage_sim(cfg: Cfg) -> None:
    while True:
        st = state(cfg)
        mode = (st.get("simmode") or "").strip()
        label = SIM_PROFILE.get(mode, {}).get("label", "not set")
        step_header("SIM", "Switch SIM slot",
                    "pSIM = internet; eSIM = legacy/management only (Airtel data discontinued)")
        panel("options", "pick one (the choice is saved in /data/sim_mode)", [
            two_col("1", "Revert back to use eSIM", "Airtel / ESIMMAP=2 (management only)", "green"),
            two_col("2", "Apply settings to use pSIM", "Jio / ESIMMAP=1 (internet path)", "cyan"),
            two_col("3", "Auto-switch (hot-plug) on/off",
                    "currently %s" % (st.get("simauto") or "on"), "amber"),
            "",
            two_col("i", "saved mode", label, "dim"),
            two_col("i", "slot now",
                    "ESIMMAP %s | IMSI %s" % (st.get("esimmap") or "?",
                                              st.get("imsi_at") or "?"), "dim"),
            two_col("i", "pSIM detect",
                    "%s | URC %s | auto %s" % (st.get("psim") or "?",
                                               st.get("urc") or "0",
                                               st.get("simauto") or "on"), "dim"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            sim_apply(cfg, "esim")
            pause(cfg)
        elif ch == "2":
            sim_apply(cfg, "psim")
            pause(cfg)
        elif ch == "3":
            sim_auto_toggle(cfg)
            pause(cfg)
        else:
            bad("no such option: " + ch)
        refresh(cfg)


def stage2(cfg: Cfg) -> None:
    while True:
        st = state(cfg)
        tbl = parse_esmlck(st.get("esmlck", "")) if st else {"unlocked": False}
        step_header("STAGE 2", "Carrier unlock",
                    "ESMLCK code -> band mask -> RAT/APN -> cell lock")
        panel("options", "mipc_wan_cli --at_cmd / --nw_set_rat", [
            two_col("1", "Read the lock state (IMEI + 7 groups)", "read-only", "cyan"),
            two_col("2", "Unlock ESMLCK", "auto code / paste code", "green"),
            two_col("3", "Band mask + RAT + APN", "Jio 5G SA n78", "teal"),
            two_col("4", "Clear cell lock / re-init modem", "EMMCHLCK + CFUN", "amber"),
            two_col("5", "NCK storage audit", "read-only / show source", "violet"),
            "",
            two_col("i", "ESMLCK now", "unlocked" if tbl.get("unlocked") else "locked/unknown",
                    "dim"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            stage2_show(cfg)
            pause(cfg)
        elif ch == "2":
            stage2_apply(cfg)
            pause(cfg)
        elif ch == "3":
            stage2_radio(cfg)
            pause(cfg)
        elif ch == "4":
            stage2_cell_lock(cfg)
            pause(cfg)
        elif ch == "5":
            nck_audit(cfg, st)
            pause(cfg)
        else:
            bad("no such option: " + ch)
        refresh(cfg)


# ---------------------------------------------------------------------------
# stage 4 - gateway scripts
# ---------------------------------------------------------------------------
def stage4_deploy(cfg: Cfg) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up - stage 1 first")
        return False
    print()
    # Read the working vendor values before changing anything.
    vendor_snapshot(cfg)
    names = ["universal_cpe_unlock.sh", "set_led.sh", "odu_watchdog.sh", "464xlat.sh",
             "universal-cpe", "net_up.sh", "vendor_up.sh", "sim_switch.sh",
             "sim_unlock.sh", "sim_auto.sh", "sim_urc.sh", "sim_watch.sh",
             "vendor_status.sh", "vendor_status.cgi", "about.cgi", "zf_brand.js",
             "zf_acs.cgi", "zf_security.sh", "zf_acs_block.sh",
             "luci_mirror.sh", "web_stack.sh", "dnsmasq.conf", "rc.local"]
    info("writing %d files (gateway + safe ACS block + vendor UI + vault + SIM switch)" % len(names))
    good, total = deploy_payload(ssh, names)
    if good != total:
        bad("%d/%d files written" % (good, total))
        return False
    ok("%d/%d files written" % (good, total))
    if ssh.cfg.dry:
        info("[dry-run] init service + rc.local hooks not applied")
        return True
    # Seed custom_apn only for a known carrier: the vendor eSIM APN, or an
    # explicitly pinned pSIM APN.  A non-pinned pSIM is left empty so net_up
    # auto-detects the carrier (Jio/VI/BSNL/Airtel) from the live IMSI instead
    # of being seeded onto a wrong default.
    if cfg.sim_mode == "psim":
        seed_apn = (cfg.apn if (cfg.apn_explicit and cfg.apn
                                and cfg.apn.strip().lower() != "auto") else "")
    elif cfg.sim_mode == "esim":
        seed_apn = "airtelfwamdu.com"
    else:
        # Unknown slot: never seed the eSIM APN onto a pSIM.  Leave it empty
        # so net_up / odu_watchdog auto-detect from the live IMSI.
        seed_apn = ""
    apn_sq = seed_apn.replace("'", "'\"'\"'")
    hooks = ""
    hooks_ok = False
    last_out = ""
    last_rc = 0
    for attempt in range(2):
        tok = _marker_token()
        script = "M=ZF_%s\n" % tok + (
            "PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin; export PATH\n"
            "mkdir -p /data\n"
            # No saved SIM intent yet (fresh deploy / wiped /data): resolve it
            # from the active slot so net_up.sh does not fall back to the
            # vendor path on a pSIM.  An existing sim_mode is never overridden.
            "SIM_MODE=$(tr -d ' \\r\\n' < /data/sim_mode 2>/dev/null)\n"
            "if [ -z \"$SIM_MODE\" ]; then\n"
            "    SLOT=$(mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null | sed -n 's/.*ESIMMAP:[[:space:]]*\\([0-9][0-9]*\\).*/\\1/p' | head -n1)\n"
            "    case \"$SLOT\" in 1) SIM_MODE=psim ;; 2) SIM_MODE=esim ;; esac\n"
            "    [ -n \"$SIM_MODE\" ] && printf '%%s\\n' \"$SIM_MODE\" > /data/sim_mode\n"
            "fi\n"
            # Seed custom_apn only for a known carrier; a non-pinned pSIM stays
            # empty so net_up auto-detects the APN from the live IMSI.
            "if [ -n '%s' ] && [ ! -s /data/custom_apn ]; then\n"
            "    printf '%%s\\n' '%s' > /data/custom_apn\n"
            "fi\n"
            "chmod 755 /usr/bin/universal_cpe_unlock.sh /usr/bin/set_led.sh "
            "/usr/bin/odu_watchdog.sh /usr/bin/464xlat.sh /etc/init.d/universal-cpe "
            "/data/net_up.sh /data/vendor_up.sh /data/sim_switch.sh "
            "/data/sim_unlock.sh /data/sim_auto.sh /data/sim_urc.sh /data/sim_watch.sh "
            "/data/vendor_status.sh /data/vendor_status.cgi /data/about.cgi "
            "/data/zf_acs.cgi /data/zf_security.sh /data/zf_acs_block.sh "
            "/data/luci_mirror.sh /data/web_stack.sh 2>/dev/null\n"
            "[ -x /etc/init.d/universal-cpe ] && /etc/init.d/universal-cpe enable 2>/dev/null\n"
            "grep -q '^exit 0' /etc/rc.local 2>/dev/null || echo 'exit 0' >> /etc/rc.local\n"
            "grep -q 'universal_cpe_unlock.sh' /etc/rc.local 2>/dev/null || "
            "sed -i '/^exit 0/i /usr/bin/universal_cpe_unlock.sh >/dev/null 2>&1 &' /etc/rc.local\n"
            "grep -q 'sim_watch.sh' /etc/rc.local 2>/dev/null || "
            "sed -i '/^exit 0/i if [ -x /data/sim_watch.sh ] \\&\\& ! ps | grep -v grep | grep -q sim_watch.sh; then /data/sim_watch.sh >/dev/null 2>\\&1 \\& fi' /etc/rc.local\n"
            "grep -q 'sim_urc.sh' /etc/rc.local 2>/dev/null || "
            "sed -i '/^exit 0/i if [ -x /data/sim_urc.sh ] \\&\\& ! ps | grep -v grep | grep -q sim_urc.sh; then /data/sim_urc.sh >/dev/null 2>\\&1 \\& fi' /etc/rc.local\n"
            "grep -q 'net_up.sh' /etc/rc.local 2>/dev/null || "
            "sed -i '/^exit 0/i [ -x /data/net_up.sh ] \\&\\& /data/net_up.sh >/dev/null 2>\\&1 \\&' /etc/rc.local\n"
            + STOP_SCRIPTS
            + START_WATCHDOGS +
            "if [ \"$SIM_MODE\" != \"psim\" ] && "
            "[ -x /data/vendor_up.sh ]; then\n"
            "    nohup /data/vendor_up.sh >/tmp/vendor_up.out 2>&1 &\n"
            "fi\n"
            "[ -x /data/vendor_status.sh ] && /data/vendor_status.sh install >/dev/null 2>&1 || true\n"
            "echo \"${M}_MODE=$SIM_MODE\"\n"
            "echo \"${M}_HOOKS=$(grep -c 'sim_watch.sh' /etc/rc.local 2>/dev/null)\"\n"
            "echo \"${M}_RC_OK\"\n"
            "exit 0\n"
        ) % (apn_sq, apn_sq)
        rc, out = ssh.run(script, timeout=90)
        last_out = out
        last_rc = rc
        m = re.search(r"ZF_%s_HOOKS=(\d+)" % tok, out or "")
        hooks = m.group(1) if m else ""
        if rc == 0 and ("ZF_%s_RC_OK" % tok) in (out or "") and hooks not in ("", "0"):
            mm = re.search(r"ZF_%s_MODE=(esim|psim)" % tok, out or "")
            if mm:
                cfg.sim_mode = mm.group(1)
                save_config(cfg)
            hooks_ok = True
            break
        if attempt == 0 and not ensure_login(
                cfg, label="stage 4 hooks retry", attempts=1, quiet=True):
            break
    if hooks_ok:
        ok("init service enabled + rc.local hooks + watchdog running")
        return True
    warn("persistence hooks not fully applied")
    if last_rc != 0 and last_out and ssh_auth_failed(last_out):
        info(ssh_error_line(last_out, cfg.login_user or cfg.user, cfg.host))
    return False


def stage4_apply(cfg: Cfg, auto: bool = False, refresh_state: bool = True) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up")
        return False
    print()
    if cfg.dry:
        info("[dry-run] would run /usr/bin/universal_cpe_unlock.sh on the ODU")
        return True
    if not auto and not confirm("run universal_cpe_unlock.sh on the ODU now?", True, cfg):
        return False
    rc, out = ssh.run("/usr/bin/universal_cpe_unlock.sh 2>&1 | tail -25\nexit 0\n",
                      timeout=240)
    print()
    print("  " + style((out or "").strip()[:1400], "dim"))
    good = rc == 0 and "Complete" in (out or "")
    ok("unlock script finished") if good else bad("unlock script did not finish cleanly (rc=%s)" % rc)
    if refresh_state:
        refresh(cfg)
    return good


def _stage4_data_psim(cfg: Cfg, refresh_state: bool = True) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up")
        return False
    print()
    if cfg.dry:
        info("[dry-run] would run net_up.sh + sim_watch.sh and print WAN/DNS/HTTP/LAN rules")
        return True
    info("data call -> native IPv4 (CLAT only for IPv6-only) -> DNS/NAT + LAN forwarding")
    script = r"""
""" + STOP_SCRIPTS + r"""
rm -rf /tmp/net_up.lock 2>/dev/null || true
# No saved SIM intent yet: adopt pSIM when the active slot is already slot 1
# (ESIMMAP=1), otherwise net_up.sh would take the stock vendor path.
M=$(tr -d ' \r\n' < /data/sim_mode 2>/dev/null)
if [ "$M" != "psim" ]; then
    EM=$(mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
    if [ "$EM" = "1" ]; then
        printf 'psim\n' > /data/sim_mode
        echo "sim_mode: set psim (ESIMMAP=1, was '${M:-empty}')"
    fi
fi
[ -x /data/net_up.sh ] && /data/net_up.sh >/tmp/net_up.out 2>&1
if [ -x /data/sim_urc.sh ] && ! ps | grep -q '[s]im_urc.sh'; then
    nohup /data/sim_urc.sh >/dev/null 2>&1 &
fi
if [ -x /data/sim_watch.sh ] && ! ps | grep -q '[s]im_watch.sh'; then
    nohup /data/sim_watch.sh >/dev/null 2>&1 &
fi
sleep 2
echo "--- net_up ---"; tail -10 /tmp/net_up.log 2>/dev/null
echo "--- addr ---"; ip -4 -o addr show dev 464-clatd 2>/dev/null; ip -4 -o addr show 2>/dev/null | grep 'ccmni'; ip -6 addr show scope global 2>/dev/null | awk '/inet6 2/{print $2, $NF; exit}'
echo "--- route ---"; ip -4 route 2>/dev/null | head -4; ip -6 route show default 2>/dev/null | head -2
echo "--- ping ---"; ping -c 2 -W 3 8.8.8.8 2>&1 | tail -3
echo "--- dns ---"; BRIP=$(ip -4 -o addr show br0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1); [ -n "$BRIP" ] || BRIP=192.168.0.1; echo "dns-server=$BRIP"; nslookup www.google.com "$BRIP" 2>&1 | tail -6
echo "--- http ---"; wget -q -O /dev/null http://connectivitycheck.gstatic.com/generate_204 && echo HTTP-204-OK || echo HTTP-FAIL
echo "--- watch ---"; tail -3 /tmp/sim_watch.log 2>/dev/null
exit 0
"""
    rc, out = ssh.run(script, timeout=300)
    txt = out or ""
    if "--- net_up ---" in txt:
        txt_disp = "--- net_up ---" + txt.split("--- net_up ---", 1)[1]
    else:
        txt_disp = txt
    print()
    print("  " + style(txt_disp.strip()[:2200], "dim"))
    ping_ok = bool(re.search(r"(?<!\d)0%\s*packet loss", txt))
    http_ok = "HTTP-204-OK" in txt
    dns_part = txt.split("--- dns ---", 1)[-1].split("--- http ---", 1)[0]
    dns_ok = ("Address" in dns_part) and ("timed out" not in dns_part.lower())
    # HTTP 204 over a hostname is the authoritative end-to-end signal: it proves
    # DNS resolution + IPv6/CLAT routing + NAT already work.  ICMP echo and the
    # local-dnsmasq query are advisory only - carriers routinely block ICMP, and
    # system name resolution can work fine even when the dnsmasq-direct probe
    # does not - so neither failing fails the stage once HTTP 204 passes.
    if ping_ok:
        ok("ICMP to 8.8.8.8 works")
    elif http_ok:
        info("ICMP to 8.8.8.8 blocked (normal on cellular; data path is up)")
    else:
        bad("ICMP to 8.8.8.8 failed (100% loss)")
    if dns_ok:
        ok("LAN DNS via dnsmasq (br0) works")
    elif http_ok:
        info("dnsmasq probe did not answer, but name resolution works "
             "(HTTP 204 resolved a hostname)")
    else:
        bad("LAN DNS via dnsmasq (br0) failed")
    if http_ok:
        ok("HTTP 204 connectivity check works")
    else:
        warn("HTTP failed - check data call / routes / NAT (stage 4)")
    if refresh_state:
        refresh(cfg)
    return http_ok


def esim_backhaul_probe(cfg: Cfg, quiet: bool = False) -> bool:
    """Diagnostic DHCP probe for the legacy eSIM L2 path on gretap1.

    The vendor path is L2 passthrough, so ping/DNS from the ODU prove
    nothing.  A DHCP reply from Airtel's BNG was the proof of eSIM data,
    but Airtel has discontinued the eSIM data service: no reply is expected
    and eSIM remains management-only.  The lease is logged but never applied
    - no address, route or DNS is changed.
    """
    ssh = SSH(cfg)
    if not ssh.check():
        if not quiet:
            bad("SSH is not up")
        return False
    if cfg.dry:
        if not quiet:
            info("[dry-run] would run the legacy DHCP probe on gretap1 "
                 "(no config; Airtel eSIM data service is discontinued)")
        return True
    script = r"""
[ -e /sys/class/net/gretap1 ] || { echo "PROBE missing"; exit 0; }
ps | grep -q '[u]dhcpc.*gretap1' && { echo "PROBE busy"; exit 0; }
cat > /tmp/zf_dhcp_probe.sh <<'EOF'
#!/bin/sh
echo "PROBE event=$1 ip=$ip mask=$mask gw=$router dns=$dns" >> /tmp/zf_dhcp_probe.log
exit 0
EOF
chmod 755 /tmp/zf_dhcp_probe.sh
: > /tmp/zf_dhcp_probe.log
RX0=$(cat /sys/class/net/gretap1/statistics/rx_packets 2>/dev/null || echo 0)
TX0=$(cat /sys/class/net/gretap1/statistics/tx_packets 2>/dev/null || echo 0)
ip link set gretap1 up 2>/dev/null
udhcpc -i gretap1 -s /tmp/zf_dhcp_probe.sh -t 3 -T 3 -q -n -f >/tmp/zf_dhcp_probe.out 2>&1
RC=$?
RX1=$(cat /sys/class/net/gretap1/statistics/rx_packets 2>/dev/null || echo 0)
TX1=$(cat /sys/class/net/gretap1/statistics/tx_packets 2>/dev/null || echo 0)
echo "PROBE rc=$RC rx=$((RX1-RX0)) tx=$((TX1-TX0))"
cat /tmp/zf_dhcp_probe.log 2>/dev/null
tail -n 2 /tmp/zf_dhcp_probe.out 2>/dev/null
exit 0
"""
    rc, out = ssh.run(script, timeout=70)
    txt = out or ""
    lease = bool(re.search(r"PROBE event=(?:bound|renew)\b", txt))
    m = re.search(r"PROBE rc=\d+ rx=(\d+) tx=(\d+)", txt)
    rx = int(m.group(1)) if m else 0
    tx = int(m.group(2)) if m else 0
    if not quiet:
        print()
        info("eSIM L2 backhaul probe (legacy diagnostic; Airtel data service discontinued)")
        if "PROBE missing" in txt:
            bad("gretap1 is missing - the legacy vendor EoGRE path is not up")
        elif "PROBE busy" in txt:
            warn("a DHCP client is already running on gretap1")
        elif lease:
            ok("DHCP lease received from the Airtel BNG (legacy eSIM data path responded)")
            lm = re.search(r"PROBE event=(?:bound|renew)[^\n]*", txt)
            if lm:
                info(lm.group(0)[:180])
        elif rx > 0:
            warn("GRE frames are arriving, but no DHCP lease yet (%d RX)" % rx)
            info("Airtel eSIM data service is discontinued; no internet is expected on eSIM")
        else:
            bad("no reply from the carrier (%d TX, %d RX)" % (tx, rx))
            info("Airtel eSIM data service is discontinued - this is expected and "
                 "not an ODU/script fault")
            info("eSIM stays management-only; pSIM is the internet path. "
                 "No profile or APN change is needed.")
    ssh.run("rm -f /tmp/zf_dhcp_probe.* 2>/dev/null\nexit 0\n", timeout=20)
    return lease


def _stage4_data_esim(cfg: Cfg, refresh_state: bool = True) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up")
        return False
    print()
    if cfg.dry:
        info("[dry-run] would run vendor_up.sh and verify the legacy eSIM "
             "management path (Airtel data service discontinued)")
        return True
    warn("Airtel eSIM data service is discontinued: restoring the legacy "
         "vendor/management path only")
    info("pSIM is the internet path; eSIM LAN stays management-only, "
         "so gretap1 must stay detached from br0")
    info("eSIM vendor path: ccc_be -> cm -> ccmniX -> EoGRE gretap1")
    script = r"""
rb() { s=$1; shift; "$@" >/tmp/zf_g4.$$ 2>&1 & p=$!; i=0
       while [ $i -lt $s ] && kill -0 $p 2>/dev/null; do sleep 1; i=$((i+1)); done
       kill -9 $p 2>/dev/null; cat /tmp/zf_g4.$$ 2>/dev/null; rm -f /tmp/zf_g4.$$; }
[ -x /data/vendor_up.sh ] && /data/vendor_up.sh >/tmp/vendor_up.out 2>&1
sleep 2
echo "--- vendor_up ---"; tail -10 /tmp/vendor_up.log 2>/dev/null
echo "--- cm ---"; rb 10 cmctl get apnInfo 1 2>/dev/null | tr -d '\r' | grep -E 'apnConnStatus|connUpTime|ifName|IPv4.addr|IPv4.gateway|IPv4.dns1' | head -n 8
echo "--- proc ---"; echo "cm=$(pidof cm) hachi=$(pidof hachi) ccc=$(pidof ccc_be) scd=$(pidof scd)"
echo "--- gre ---"; ip -d link show gretap1 2>/dev/null | head -n 2
echo "--- br0 ---"; brctl show br0 2>/dev/null
echo "--- addr ---"; ip -4 -o addr show 2>/dev/null | grep ccmni; ip -6 addr show scope global 2>/dev/null | awk '/inet6 2/{print $2; exit}'
echo "--- dns ---"; nslookup www.google.com 127.0.0.1 2>&1 | tail -n 6
echo "--- web ---"; netstat -lnt 2>/dev/null | grep -E ':(80|443) ' | head -n 4
exit 0
"""
    rc, out = ssh.run(script, timeout=260)
    txt = out or ""
    print()
    if "--- vendor_up ---" in txt:
        txt_disp = "--- vendor_up ---" + txt.split("--- vendor_up ---", 1)[1]
    else:
        txt_disp = txt
    print("  " + style(txt_disp.strip()[:2200], "dim"))
    cm_ok = bool(re.search(r"apnConnStatus\s*:\s*1\b", txt))
    gre_ok = bool(re.search(r"gretap1", txt)) and "does not exist" not in txt
    br_part = txt.split("--- br0 ---", 1)[-1].split("--- addr ---", 1)[0]
    br_ok = "gretap1" not in br_part
    dns_part = txt.split("--- dns ---", 1)[-1].split("--- web ---", 1)[0]
    dns_ok = ("Address" in dns_part) and ("timed out" not in dns_part.lower())
    web_part = txt.split("--- web ---", 1)[-1]
    web_ok = ":443 " in web_part and ":80 " in web_part
    if cm_ok:
        ok("cm reports apnConnStatus:1 (Airtel PDP up)")
    else:
        bad("cm has no connected PDP")
    if gre_ok:
        ok("EoGRE gretap1 exists")
    else:
        bad("gretap1 is missing")
    if br_ok:
        ok("gretap1 is detached from br0 (LAN stays isolated)")
    else:
        bad("gretap1 is bridged to br0 - LAN isolation broken")
    if dns_ok:
        ok("carrier DNS resolves through ccmni1")
    else:
        warn("carrier DNS lookup failed (expected with the discontinued eSIM data service)")
    if web_ok:
        ok("web stack listening on :80 (LuCI) and :443 (vendor)")
    else:
        warn("one of the web listeners (:80/:443) is down")
    info("eSIM is L2 passthrough: no ICMP/HTTP from the ODU by design; "
         "the DHCP probe is a legacy diagnostic")
    backhaul_ok = esim_backhaul_probe(cfg)
    if refresh_state:
        refresh(cfg)
    return cm_ok and gre_ok and br_ok and backhaul_ok


def stage4_data(cfg: Cfg, refresh_state: bool = True) -> bool:
    st = state(cfg)
    mode = (st.get("simmode") or cfg.sim_mode or "").strip().lower()
    if not mode:
        # No saved intent: ask the active slot before guessing from cm.
        mode = detect_sim_mode(cfg, refresh_state=False)
    if not mode:
        mode = "esim" if (st.get("cm") or "0") not in ("", "0") else "psim"
    if mode == "esim":
        return _stage4_data_esim(cfg, refresh_state)
    return _stage4_data_psim(cfg, refresh_state)


def _stage4_verify_internet(cfg: Cfg) -> bool:
    print()
    info("client-side check (this PC, through the ODU)")
    ok4 = port_up("8.8.8.8", 53, timeout=2.5)
    print("  " + style("  TCP 8.8.8.8:53 : %s" % ("reachable" if ok4 else "FAILED"),
                       "green" if ok4 else "red"))
    dns_tcp_ok = False
    http_ok = False
    try:
        s = socket.create_connection(("www.google.com", 443), timeout=6)
        s.close()
        ok("DNS + TCP 443 to www.google.com works")
        dns_tcp_ok = True
    except OSError as exc:
        bad("DNS/TCP test failed: %s" % exc)
    try:
        with urllib.request.urlopen(
                "http://connectivitycheck.gstatic.com/generate_204", timeout=8) as r:
            ok("HTTP 204 (status %s)" % r.status)
            http_ok = True
    except (urllib.error.URLError, OSError) as exc:
        bad("HTTP test failed: %s" % exc)
    return ok4 and dns_tcp_ok and http_ok


def _stage4_verify_web(cfg: Cfg) -> bool:
    print()
    info("eSIM mode: management-only (Airtel data service is discontinued); "
         "pSIM routes LAN internet")
    info("checking both local web UIs on %s (laptop Wi-Fi untouched)" % cfg.host)
    ctx = ssl._create_unverified_context()
    vendor_ok = False
    luci_ok = False
    try:
        with urllib.request.urlopen("https://%s/" % cfg.host, timeout=8,
                                    context=ctx) as r:
            vendor_ok = r.status in (200, 302)
            ok("vendor UI https://%s/ responds (%s)" % (cfg.host, r.status))
    except urllib.error.HTTPError as exc:
        vendor_ok = exc.code in (200, 302, 401, 403)
        ok("vendor UI https://%s/ responds (%s)" % (cfg.host, exc.code))
    except (urllib.error.URLError, OSError) as exc:
        bad("vendor UI https://%s/ failed: %s" % (cfg.host, exc))
    try:
        with urllib.request.urlopen("http://%s/" % cfg.host, timeout=8) as r:
            luci_ok = r.status in (200, 302)
            ok("LuCI http://%s/ responds (%s)" % (cfg.host, r.status))
    except urllib.error.HTTPError as exc:
        luci_ok = exc.code in (200, 302, 401, 403)
        ok("LuCI http://%s/ responds (%s)" % (cfg.host, exc.code))
    except (urllib.error.URLError, OSError) as exc:
        bad("LuCI http://%s/ failed: %s" % (cfg.host, exc))
    if vendor_ok and luci_ok:
        info("eSIM UIs are reachable; switch to pSIM for Ethernet LAN / "
             "downstream-router internet")
    return vendor_ok and luci_ok


def stage4_verify(cfg: Cfg) -> bool:
    st = state(cfg)
    mode = (st.get("simmode") or cfg.sim_mode or "").strip().lower()
    if not mode:
        mode = "esim" if (st.get("cm") or "0") not in ("", "0") else "psim"
    if mode == "esim":
        return _stage4_verify_web(cfg)
    return _stage4_verify_internet(cfg)


def stage4(cfg: Cfg) -> None:
    while True:
        step_header("STAGE 4", "Gateway scripts",
                    "pSIM internet path + legacy eSIM management path (data discontinued)")
        panel("options", "deploy / run / verify", [
            two_col("1", "Deploy scripts + boot hooks", "23 files", "green"),
            two_col("2", "Run the universal unlock script", "repo main script", "teal"),
            two_col("3", "Bring up the saved SIM data path", "pSIM internet / eSIM management", "blue"),
            two_col("4", "Verify web UIs / LAN internet", "pSIM LAN internet", "cyan"),
            two_col("5", "Show net_up + watchdog logs", "read-only", "amber"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            stage4_deploy(cfg)
            pause(cfg)
        elif ch == "2":
            stage4_apply(cfg)
            pause(cfg)
        elif ch == "3":
            stage4_data(cfg)
            pause(cfg)
        elif ch == "4":
            stage4_verify(cfg)
            pause(cfg)
        elif ch == "5":
            ssh = SSH(cfg)
            rc, out = ssh.run(
                "echo '--- net_up ---'; tail -12 /tmp/net_up.log 2>/dev/null; "
                "echo '--- watch ---'; tail -8 /tmp/sim_watch.log 2>/dev/null; "
                "echo '--- urc ---'; tail -12 /tmp/sim_urc.log 2>/dev/null; "
                "echo '--- auto ---'; tail -12 /tmp/sim_auto.log 2>/dev/null\nexit 0\n",
                timeout=45)
            print()
            print("  " + style((out or "").strip()[:1600], "dim"))
            pause(cfg)
        else:
            bad("no such option: " + ch)
        refresh(cfg)


# ---------------------------------------------------------------------------
# stage 5 - LuCI & theme
# ---------------------------------------------------------------------------
LUCI_FEED_BASES = (
    "https://archive.openwrt.org/releases/21.02.7/packages/aarch64_cortex-a53",
    "http://ftp.halifax.rwth-aachen.de/openwrt/releases/21.02.7/packages/aarch64_cortex-a53",
    "https://downloads.openwrt.org/releases/21.02.7/packages/aarch64_cortex-a53",
)
LUCI_PKGS = (
    "uhttpd", "uhttpd-mod-ubus", "lua", "liblua5.1.5", "libubus-lua",
    "luci-base", "luci-lib-base", "luci-lib-ip", "luci-lib-jsonc",
    "luci-lib-nixio", "liblucihttp0", "liblucihttp-lua",
    "luci-mod-admin-full", "luci-mod-status", "luci-mod-system",
    "luci-mod-network", "luci-theme-bootstrap", "rpcd-mod-luci",
    "rpcd-mod-iwinfo", "libiwinfo20210430", "libiwinfo-lua", "libiwinfo-data",
    "libubus20210630",
)
UHTTPD_CONFIG = """config uhttpd 'main'
\tlist listen_http '0.0.0.0:80'
\tlist listen_http '[::]:80'
\toption redirect_https '0'
\toption home '/www'
\toption rfc1918_filter '1'
\toption max_requests '3'
\toption max_connections '100'
\toption cgi_prefix '/cgi-bin'
\tlist lua_prefix '/cgi-bin/luci=/usr/lib/lua/luci/sgi/uhttpd.lua'
\toption script_timeout '60'
\toption network_timeout '30'
\toption http_keepalive '20'
\toption tcp_keepalive '1'
\toption ubus_prefix '/ubus'
\toption error_page '/cgi-bin/api'
"""


def _luci_bundle_ok(cache_path: str) -> bool:
    """Cached bundle is reusable only when the LuCI core + Lua runtime are inside it."""
    if not os.path.isfile(cache_path) or os.path.getsize(cache_path) <= 100_000:
        return False
    try:
        with tarfile.open(cache_path, mode="r:gz") as tf:
            names = {m.name.lstrip("./") for m in tf.getmembers()}
    except (OSError, tarfile.TarError, EOFError):
        return False
    needed = ("usr/bin/lua", "usr/lib/lua/luci/dispatcher.lua")
    return all(n in names for n in needed)


def _fetch_luci_bundle(cache_path: str) -> bytes | None:
    """Download OpenWrt 21.02.7 aarch64_cortex-a53 LuCI+uhttpd data into one .tgz."""
    if _luci_bundle_ok(cache_path):
        with open(cache_path, "rb") as fh:
            return fh.read()
    for base in LUCI_FEED_BASES:
        try:
            pkgs: dict[str, tuple[str, str]] = {}
            for feed in ("base", "luci", "packages"):
                req = urllib.request.Request(
                    "%s/%s/Packages.gz" % (base, feed),
                    headers={"User-Agent": "ZyxelFlow/" + VERSION},
                )
                with urllib.request.urlopen(req, timeout=20) as r:
                    raw = gzip.decompress(r.read()).decode("utf-8", "replace")
                cur: dict[str, str] = {}
                for line in raw.splitlines():
                    if not line.strip():
                        if "Package" in cur and "Filename" in cur:
                            pkgs[cur["Package"]] = (feed, cur["Filename"])
                        cur = {}
                    elif ":" in line and not line[0].isspace():
                        k, _, v = line.partition(":")
                        cur[k.strip()] = v.strip()
                if "Package" in cur and "Filename" in cur:
                    pkgs[cur["Package"]] = (feed, cur["Filename"])
            out_buf = io.BytesIO()
            with tarfile.open(fileobj=out_buf, mode="w:gz") as out_tar:
                for name in LUCI_PKGS:
                    entry = pkgs.get(name)
                    if not entry:
                        continue
                    feed, fn = entry
                    req = urllib.request.Request(
                        "%s/%s/%s" % (base, feed, fn),
                        headers={"User-Agent": "ZyxelFlow/" + VERSION},
                    )
                    with urllib.request.urlopen(req, timeout=30) as r:
                        ipk_raw = r.read()
                    with tarfile.open(fileobj=io.BytesIO(ipk_raw), mode="r:gz") as ipk_tf:
                        df = None
                        for m in ipk_tf.getmembers():
                            if m.name.endswith("data.tar.gz"):
                                df = ipk_tf.extractfile(m)
                                break
                        if not df:
                            continue
                        with tarfile.open(fileobj=io.BytesIO(df.read()), mode="r:gz") as dtf:
                            for m in dtf.getmembers():
                                data = dtf.extractfile(m) if m.isfile() else None
                                out_tar.addfile(m, data)
            blob = out_buf.getvalue()
            if len(blob) > 100_000:
                try:
                    with open(cache_path, "wb") as fh:
                        fh.write(blob)
                except OSError:
                    pass
                return blob
        except (OSError, urllib.error.URLError, tarfile.TarError, EOFError):
            continue
    return None


def _upload_binary_b64(ssh: SSH, remote_path: str, data: bytes) -> bool:
    rc, _ = ssh.run("rm -f %s %s.b64\nexit 0\n" % (remote_path, remote_path), timeout=30)
    if rc != 0:
        return False
    if ssh.tool == "plink" and not ssh.cfg.dry and not ssh.in_cmdsh():
        pscp = find_pscp()
        if pscp:
            tmp_path = ""
            try:
                with tempfile.NamedTemporaryFile(delete=False) as tf:
                    tf.write(data)
                    tmp_path = tf.name
                cmd = [pscp, "-scp", "-batch", "-pw", ssh.password(),
                       "-P", str(ssh.cfg.port or 22)]
                if ssh.cfg.hostkey:
                    cmd += ["-hostkey", ssh.cfg.hostkey]
                cmd += [tmp_path, "%s@%s:%s" % (ssh.user_name(), ssh.cfg.host, remote_path)]
                p = subprocess.run(cmd, capture_output=True, timeout=60)
                if p.returncode == 0:
                    rc2, out2 = ssh.run(
                        "echo ZF_UP=$(wc -c < %s 2>/dev/null)\nexit 0\n" % remote_path,
                        timeout=30,
                    )
                    if rc2 == 0 and ("ZF_UP=%d" % len(data)) in (out2 or ""):
                        return True
            except (OSError, subprocess.SubprocessError):
                pass
            finally:
                if tmp_path and os.path.exists(tmp_path):
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            ssh.run("rm -f %s %s.b64\nexit 0\n" % (remote_path, remote_path), timeout=30)
    # Tier 3: ephemeral LAN HTTP pull (PC -> ODU)
    if not ssh.cfg.dry:
        pc_ip = ip_towards(ssh.cfg.host)
        if pc_ip:
            srv = None
            try:
                import http.server
                tok = _marker_token()
                url_path = "/zf_%s.bin" % tok
                payload_bytes = data

                class _OneShotHandler(http.server.BaseHTTPRequestHandler):
                    def do_GET(self):
                        if self.path != url_path:
                            self.send_response(404)
                            self.end_headers()
                            return
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Length", str(len(payload_bytes)))
                        self.end_headers()
                        try:
                            self.wfile.write(payload_bytes)
                        except OSError:
                            pass

                    def log_message(self, format, *args):
                        return

                srv = http.server.ThreadingHTTPServer(("0.0.0.0", 0), _OneShotHandler)
                port_num = srv.server_address[1]
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                url = "http://%s:%d%s" % (pc_ip, port_num, url_path)
                fetch_cmd = (
                    "rm -f %s; "
                    "(uclient-fetch -T 8 -qO %s '%s' 2>/dev/null || "
                    "curl -fsSL --connect-timeout 6 -m 25 -o %s '%s' 2>/dev/null || "
                    "wget -q -T 8 -O %s '%s' 2>/dev/null); "
                    "echo ZF_UP=$(wc -c < %s 2>/dev/null)\nexit 0\n"
                    % (remote_path, remote_path, url, remote_path, url,
                       remote_path, url, remote_path)
                )
                rc_h, out_h = ssh.run(fetch_cmd, timeout=45)
                if rc_h == 0 and ("ZF_UP=%d" % len(data)) in (out_h or ""):
                    return True
            except OSError:
                pass
            finally:
                if srv is not None:
                    try:
                        srv.shutdown()
                        srv.server_close()
                    except OSError:
                        pass
            ssh.run("rm -f %s %s.b64\nexit 0\n" % (remote_path, remote_path), timeout=30)

    # 64-char lines: required by OpenSSL 1.1.1 (openssl base64 -d) on OpenWrt 21.02.7
    b64_raw = base64.b64encode(data).decode("ascii")
    lines = [b64_raw[j:j + 64] for j in range(0, len(b64_raw), 64)]
    dec_pipe = (
        "(if command -v base64 >/dev/null 2>&1; then base64 -d; "
        "elif command -v openssl >/dev/null 2>&1; then openssl base64 -d; "
        "elif [ -x /usr/sbin/openssl ]; then /usr/sbin/openssl base64 -d; "
        "else exit 127; fi)"
    )

    # Tier 4: single-session ssh -T streaming base64 decode (fast, zero .b64 temp file)
    if not ssh.cfg.dry and not ssh.in_cmdsh():
        guard_all = "ZF_B64_ALL"
        stream_cmd = (
            "%s > %s <<'%s'\n%s\n%s\n"
            "echo ZF_UP=$(wc -c < %s 2>/dev/null)\nexit 0\n"
            % (dec_pipe, remote_path, guard_all, "\n".join(lines), guard_all, remote_path)
        )
        rc_s, out_s = ssh.run(stream_cmd, timeout=180)
        if rc_s == 0 and ("ZF_UP=%d" % len(data)) in (out_s or ""):
            return True
        ssh.run("rm -f %s %s.b64\nexit 0\n" % (remote_path, remote_path), timeout=30)

    # Tier 5: safe 384-line (~18 KB raw) chunked decode-on-the-fly fallback
    chunk_lines = 384
    for i in range(0, len(lines), chunk_lines):
        part = "\n".join(lines[i:i + chunk_lines])
        guard = "ZF_B64_%d" % i
        cmd = "%s >> %s <<'%s'\n%s\n%s\nexit 0\n" % (
            dec_pipe, remote_path, guard, part, guard)
        rc = 1
        out_c = ""
        for _try in range(3):
            rc, out_c = ssh.run(cmd, timeout=60)
            if rc == 0:
                break
            time.sleep(1.0)
        if rc != 0:
            info("SSH base64 chunk %d/%d failed (rc=%s)" % (
                i // chunk_lines + 1, (len(lines) + chunk_lines - 1) // chunk_lines, rc))
            return False
    rc, out = ssh.run("echo ZF_UP=$(wc -c < %s 2>/dev/null)\nexit 0\n" % remote_path, timeout=30)
    if rc == 0 and ("ZF_UP=%d" % len(data)) in (out or ""):
        return True
    m_sz = re.search(r"ZF_UP=(\d+)", out or "")
    info("upload size mismatch (got %s, expected %d)" % (
        m_sz.group(1) if m_sz else "none", len(data)))
    return False


def stage5_install_luci(cfg: Cfg) -> bool:
    """Ensure base LuCI + uhttpd are installed in /data/luciroot and serving :80."""
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up - stage 1 first")
        return False
    if cfg.dry:
        info("[dry-run] would ensure uhttpd + LuCI core in /data/luciroot and start :80")
        return True
    # Drain any lockout carried over from an earlier stage before this stage's
    # several logins (bundle upload, extract, uhttpd write) start.
    auth_lockout_drain(cfg, "LuCI install")
    rc, out = ssh.run(
        "[ -x /data/luciroot/usr/sbin/uhttpd -o -x /usr/sbin/uhttpd ] && "
        "[ -f /data/luciroot/www/cgi-bin/luci -o -f /www/cgi-bin/luci ] && "
        "echo ZF_LUCI_BASE=yes || echo ZF_LUCI_BASE=no\nexit 0\n",
        timeout=30,
    )
    if "ZF_LUCI_BASE=no" in (out or ""):
        info("base LuCI + uhttpd missing on ODU - installing into /data/luciroot")
        cache_path = os.path.join(WORKDIR, "luci_21.02.7_a53.tgz")
        bundle = spin("fetching OpenWrt 21.02.7 LuCI packages", _fetch_luci_bundle, cache_path)
        installed_base = False
        if bundle:
            for _fmt in (tarfile.USTAR_FORMAT, tarfile.GNU_FORMAT):
                try:
                    _in_b = io.BytesIO(bundle)
                    _out_b = io.BytesIO()
                    _seen_d: set[str] = set()
                    with tarfile.open(fileobj=_in_b, mode="r:gz") as _src, \
                         tarfile.open(fileobj=_out_b, mode="w:gz", format=_fmt) as _dst:
                        for _m in _src.getmembers():
                            _nm = _m.name.lstrip("/")
                            if _nm in ("", "."):
                                continue
                            if _m.isdir():
                                _dk = _nm.rstrip("/")
                                if _dk in _seen_d:
                                    continue
                                _seen_d.add(_dk)
                            _ti = tarfile.TarInfo(name=_nm)
                            _ti.type = _m.type
                            _ti.mode = _m.mode or (0o755 if _m.isdir() else 0o644)
                            _ti.size = _m.size if _m.isfile() else 0
                            _ti.mtime = _m.mtime
                            _ti.uid = 0
                            _ti.gid = 0
                            _ti.uname = "root"
                            _ti.gname = "root"
                            if _m.issym() or _m.islnk():
                                _ti.linkname = _m.linkname
                            _fd = _src.extractfile(_m) if _m.isfile() else None
                            _dst.addfile(_ti, _fd)
                    bundle = _out_b.getvalue()
                    break
                except (OSError, ValueError, tarfile.TarError):
                    continue
            info("uploading LuCI bundle (%d KB) to /data/luciroot ..." % (len(bundle) // 1024))
            if _upload_binary_b64(ssh, "/tmp/zf_luci_base.tgz", bundle):
                rc, ex_out = ssh.run(
                    "mkdir -p /data/luciroot\n"
                    "tar xzf /tmp/zf_luci_base.tgz -C /data/luciroot 2>&1\n"
                    "if [ ! -x /data/luciroot/usr/sbin/uhttpd ]; then "
                    "gzip -dc /tmp/zf_luci_base.tgz 2>&1 | tar xf - -C /data/luciroot 2>&1; "
                    "fi\n"
                    "rm -f /tmp/zf_luci_base.tgz\n"
                    "if [ -x /data/luciroot/usr/sbin/uhttpd ] && [ -f /data/luciroot/www/cgi-bin/luci ]; then "
                    "echo ZF_EXT=ok; else echo ZF_EXT=fail; df -h /data /tmp 2>/dev/null; fi\nexit 0\n",
                    timeout=120,
                )
                if rc == 0 and "ZF_EXT=ok" in (ex_out or ""):
                    installed_base = True
                else:
                    warn("bundle extraction failed - trying direct download on ODU ...")
                    for _ln in (ex_out or "").splitlines()[-6:]:
                        if _ln.strip():
                            info(_ln.strip())
            else:
                warn("PC upload failed - trying direct download on ODU ...")
        if not installed_base:
            info("downloading OpenWrt 21.02.7 LuCI packages directly on ODU ...")
            pkg_script = (
                "mkdir -p /data/luciroot /tmp/zf_ipks\n"
                "BASE='https://archive.openwrt.org/releases/21.02.7/packages/aarch64_cortex-a53'\n"
                "dl() { uclient-fetch -qO \"$1\" \"$2\" 2>/dev/null || "
                "curl -fsSL -k -m 30 -o \"$1\" \"$2\" 2>/dev/null || "
                "wget -q -T 30 -O \"$1\" \"$2\" 2>/dev/null; }\n"
                "for f in base luci packages; do "
                "dl /tmp/zf_ipks/$f.gz \"$BASE/$f/Packages.gz\" && gzip -dc /tmp/zf_ipks/$f.gz > /tmp/zf_ipks/$f.idx; "
                "rm -f /tmp/zf_ipks/$f.gz; "
                "done\n"
                "for p in " + " ".join(LUCI_PKGS) + "; do "
                "for f in base luci packages; do "
                "[ -s /tmp/zf_ipks/$f.idx ] || continue; "
                "fn=$(awk -v pkg=\"$p\" '$1==\"Package:\"&&$2==pkg{m=1} m&&$1==\"Filename:\"{print $2;exit}' /tmp/zf_ipks/$f.idx); "
                "[ -n \"$fn\" ] && { dl /tmp/zf_ipks/p.ipk \"$BASE/$f/$fn\" && "
                "(tar xzf /tmp/zf_ipks/p.ipk -C /tmp/zf_ipks ./data.tar.gz 2>/dev/null || "
                "tar xzf /tmp/zf_ipks/p.ipk -C /tmp/zf_ipks data.tar.gz 2>/dev/null) && "
                "(tar xzf /tmp/zf_ipks/data.tar.gz -C /data/luciroot 2>/dev/null || "
                "gzip -dc /tmp/zf_ipks/data.tar.gz | tar xf - -C /data/luciroot 2>/dev/null); "
                "rm -f /tmp/zf_ipks/p.ipk /tmp/zf_ipks/data.tar.gz; break; }; "
                "done; done\n"
                "rm -rf /tmp/zf_ipks\n"
                "if [ -x /data/luciroot/usr/sbin/uhttpd ] && [ -f /data/luciroot/www/cgi-bin/luci ]; then echo ZF_EXT=ok; "
                "else echo ZF_EXT=fail; df -h /data /tmp 2>/dev/null; fi\nexit 0\n"
            )
            rc, ex_out = ssh.run(pkg_script, timeout=300)
            if "ZF_EXT=ok" not in (ex_out or ""):
                bad("could not install LuCI packages from PC or ODU")
                for _ln in (ex_out or "").splitlines()[-6:]:
                    if _ln.strip():
                        info(_ln.strip())
                return False
        ok("base LuCI + uhttpd installed to /data/luciroot")
    else:
        ok("base LuCI + uhttpd already present")

    write_remote(ssh, "/data/luciroot/etc/config/uhttpd", UHTTPD_CONFIG, 0o644, timeout=45)
    write_remote(ssh, "/data/web_stack.sh", payload("web_stack.sh"), 0o755, timeout=45)
    start_script = r"""
mkdir -p /data/luciroot/etc/rc.d
[ -e /data/luciroot/etc/init.d/uhttpd ] && ln -sfn ../init.d/uhttpd /data/luciroot/etc/rc.d/S50uhttpd
[ -e /data/luciroot/etc/init.d/ucitrack ] && ln -sfn ../init.d/ucitrack /data/luciroot/etc/rc.d/S60ucitrack
[ -x /data/luci_mirror.sh ] && sh /data/luci_mirror.sh >/dev/null 2>&1
ln -sf /lib/libubus.so.20210603 /usr/lib/libubus.so.20210630 2>/dev/null || true
chmod 755 /data/luciroot/usr/sbin/uhttpd /data/luciroot/www/cgi-bin/luci /data/luciroot/etc/init.d/uhttpd 2>/dev/null || true
[ -x /data/web_stack.sh ] && sh /data/web_stack.sh
sleep 2
ps | grep -q '[u]httpd' && echo ZF_UHTTPD=up || echo ZF_UHTTPD=down
netstat -lnt 2>/dev/null | grep -q ':443 ' && echo ZF_VENDOR=up || echo ZF_VENDOR=down
# LuCI answers 403 with its login page when there is no session; both 200
# and 403 with a LuCI body mean the web UI is serving.
if command -v curl >/dev/null 2>&1; then
    curl -s -o /tmp/zf_luci_probe.html -m 5 -w 'ZF_LUCI_CODE=%{http_code}\n' http://127.0.0.1/cgi-bin/luci/ 2>/dev/null
    grep -qi 'luci' /tmp/zf_luci_probe.html 2>/dev/null && echo ZF_LUCI_HTTP=ok || echo ZF_LUCI_HTTP=fail
    rm -f /tmp/zf_luci_probe.html
    curl -ks -o /dev/null -m 5 -w 'ZF_VENDOR_HTTP=%{http_code}\n' https://127.0.0.1/ 2>/dev/null
else
    wget -q -O - http://127.0.0.1/cgi-bin/luci/ 2>/dev/null | grep -qi 'luci' && echo ZF_LUCI_HTTP=ok || echo ZF_LUCI_HTTP=fail
fi
exit 0
"""
    rc, st_out = ssh.run(start_script, timeout=120)
    txt = st_out or ""
    up = "ZF_UHTTPD=up" in txt
    http_ok = "ZF_LUCI_HTTP=ok" in txt
    vendor = "ZF_VENDOR=up" in txt
    vendor_http = "ZF_VENDOR_HTTP=200" in txt
    if up and http_ok:
        ok("LuCI web UI is live on http://%s/" % cfg.host)
        if vendor and vendor_http:
            ok("vendor web UI is live on https://%s/" % cfg.host)
        elif vendor:
            warn("vendor 443 is bound, but the HTTPS probe did not return 200")
        else:
            warn("vendor HTTPS :443 did not start")
        return bool(vendor)
    if up:
        warn("uhttpd running, but /cgi-bin/luci/ check did not match")
        return bool(vendor)
    bad("uhttpd failed to start")
    return False


def stage5_deploy(cfg: Cfg, ask_choice: bool = True) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up - stage 1 first")
        return False
    print()
    if ask_choice:
        ask_sim_ui(cfg, "manual LuCI deploy", force=True)
    want_sim_ui = "shown" if sim_ui_flag(cfg) else "hidden"
    names = ["cellular.lua", "overview.htm", "status.htm",
             "bands.htm", "celllock.htm", "luci-app-cellular.json",
             "custom.css", "header.htm", "luci_mirror.sh"]
    info("writing the cellular app + dark theme (%d files)" % len(names))
    # Unlink symlink targets first so writing custom files never collides with cp
    if not ssh.cfg.dry:
        ssh.run(
            "for f in /www/luci-static/bootstrap/custom.css "
            "/usr/lib/lua/luci/controller/admin/cellular.lua "
            "/usr/lib/lua/luci/view/themes/bootstrap/header.htm "
            "/usr/share/luci/menu.d/luci-app-cellular.json; do "
            "[ -L \"$f\" ] && rm -f \"$f\"; done\nexit 0\n",
            timeout=30,
        )
    good, total = deploy_payload(ssh, names, sim_ui=sim_ui_flag(cfg))
    if good != total:
        bad("%d/%d written" % (good, total))
        return False
    ok("%d/%d files written" % (good, total))
    if ssh.cfg.dry:
        info("[dry-run] mirror into /data/luciroot not done")
        return True
    script = r"""
mkdir -p /data/luciroot/www/luci-static/bootstrap
mkdir -p /data/luciroot/usr/lib/lua/luci/controller/admin
mkdir -p /data/luciroot/usr/lib/lua/luci/view/admin_cellular
mkdir -p /data/luciroot/usr/lib/lua/luci/view/themes/bootstrap
mkdir -p /data/luciroot/usr/share/luci/menu.d
cp -f /www/luci-static/bootstrap/custom.css /data/luciroot/www/luci-static/bootstrap/custom.css
cp -f /usr/lib/lua/luci/controller/admin/cellular.lua /data/luciroot/usr/lib/lua/luci/controller/admin/cellular.lua
cp -f /usr/lib/lua/luci/view/admin_cellular/*.htm /data/luciroot/usr/lib/lua/luci/view/admin_cellular/
cp -f /usr/lib/lua/luci/view/themes/bootstrap/header.htm /data/luciroot/usr/lib/lua/luci/view/themes/bootstrap/header.htm
cp -f /usr/share/luci/menu.d/luci-app-cellular.json /data/luciroot/usr/share/luci/menu.d/luci-app-cellular.json
mkdir -p /data/luciroot/usr/lib/lua/luci/view/admin_status/index
cp -f /usr/lib/lua/luci/view/admin_cellular/overview.htm /data/luciroot/usr/lib/lua/luci/view/admin_status/index/cellular.htm
mkdir -p /usr/lib/lua/luci/view/admin_status/index
ln -sfn /data/luciroot/usr/lib/lua/luci/view/admin_status/index/cellular.htm /usr/lib/lua/luci/view/admin_status/index/cellular.htm
# LuCI keeps compiled controller/view modules in /tmp.  Without this, a live
# redeploy leaves the old module loaded and new API routes return HTTP 500.
rm -rf /tmp/luci-modulecache /tmp/luci-indexcache* 2>/dev/null
echo ZF_COPY
if grep -q 'id="co-esim"' /usr/lib/lua/luci/view/admin_cellular/overview.htm 2>/dev/null; then
    echo ZF_SIM_UI=shown
else
    echo ZF_SIM_UI=hidden
fi
[ -x /data/sim_switch.sh ] && echo ZF_SIM_SH=yes || echo ZF_SIM_SH=no
[ -x /data/sim_unlock.sh ] && echo ZF_UNLOCK_SH=yes || echo ZF_UNLOCK_SH=no
grep -q 'api_sim_switch' /usr/share/luci/menu.d/luci-app-cellular.json && echo ZF_SIM_API=yes || echo ZF_SIM_API=no
grep -q 'api_sim_auto' /usr/share/luci/menu.d/luci-app-cellular.json && echo ZF_AUTO_API=yes || echo ZF_AUTO_API=no
grep -q 'function api_sim_switch' /usr/lib/lua/luci/controller/admin/cellular.lua && echo ZF_SIM_CTL=yes || echo ZF_SIM_CTL=no
grep -q 'function api_sim_auto' /usr/lib/lua/luci/controller/admin/cellular.lua && echo ZF_AUTO_CTL=yes || echo ZF_AUTO_CTL=no
grep -q 'api_ctl_esim' /usr/share/luci/menu.d/luci-app-cellular.json && echo ZF_CTL_API=yes || echo ZF_CTL_API=no
grep -q 'function api_ctl_esim' /usr/lib/lua/luci/controller/admin/cellular.lua && echo ZF_CTL_FN=yes || echo ZF_CTL_FN=no
grep -q 'id="co-esim"' /usr/lib/lua/luci/view/admin_cellular/overview.htm && echo ZF_CTL_PAGE=yes || echo ZF_CTL_PAGE=no
exit 0
"""
    rc, out = ssh.run(script, timeout=90)
    txt = out or ""
    if rc == 0 and "ZF_COPY" in txt:
        ok("mirrored into /data/luciroot + overview include")
        m_ui = re.search(r"ZF_SIM_UI=(shown|hidden)", txt)
        got_ui = m_ui.group(1) if m_ui else "unknown"
        if got_ui == want_sim_ui:
            ok("LuCI SIM controls: %s" % got_ui)
        else:
            warn("LuCI SIM controls are %s, expected %s" % (got_ui, want_sim_ui))
        if "ZF_SIM_API=yes" in txt and "ZF_SIM_CTL=yes" in txt:
            ok("LuCI SIM switch endpoints ready")
        else:
            warn("LuCI SIM switch endpoints missing - redeploy stage 5")
        if "ZF_AUTO_API=yes" in txt and "ZF_AUTO_CTL=yes" in txt:
            ok("LuCI auto-switch endpoint ready")
        else:
            warn("LuCI auto-switch endpoint missing - redeploy stage 5")
        if ("ZF_CTL_API=yes" in txt and "ZF_CTL_FN=yes" in txt
                and "ZF_CTL_PAGE=yes" in txt):
            ok("Overview 5G NR controls ready (RAT/APN/eSIM in overview)")
        else:
            warn("Overview 5G NR controls missing - redeploy stage 5")
        if "ZF_SIM_SH=yes" not in txt:
            warn("/data/sim_switch.sh missing - run stage 4")
        return True
    warn("mirror copies incomplete")
    return False


SERVICE_FILES = (
    "odu_sms.lua", "sms_sms.js", "cellular.lua",
    "at-query-guard.init", "at-query-guard.lua", "sms_ril.b64",
    "voice_control.lua", "voice_action.lua", "voice_panel.htm",
    "voice_prepare.lua", "install_services.sh",
)


def stage5_sms_install(cfg: Cfg) -> bool:
    """Stage the complete bundle before activating it on compatible firmware."""
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up - stage 1 first")
        return False
    contents = [(name, payload(name)) for name in SERVICE_FILES]
    if cfg.dry:
        info("[dry-run] stage SMS, voice and AT guard: " + ", ".join(SERVICE_FILES))
        return True
    rc, out = ssh.run('umask 077; d=$(mktemp -d /tmp/zfsvc.XXXXXX) && echo "ZF_DIR=$d"\nexit 0\n')
    match = re.search(r"(?m)^ZF_DIR=(/tmp/zfsvc\.[A-Za-z0-9]{6})\s*$", out or "")
    if rc or not match:
        bad("Could not create private service staging directory")
        return False
    directory = match.group(1)
    try:
        pending = [(directory + "/" + name, content, 0o600) for name, content in contents]
        for offset in range(0, len(pending), 3):
            batch = pending[offset:offset+3]
            done = write_remote_batch(ssh, batch)
            for i, item in enumerate(batch):
                if i not in done and not write_remote(ssh, *item):
                    bad("Failed to stage " + item[0])
                    return False
        rc, out = ssh.run("cd " + directory + " && sh install_services.sh 2>&1 || exit 1\nexit 0\n", timeout=120)
        if rc or not re.search(r"(?m)^ZF_SERVICES_OK\s*$", out or ""):
            bad("Service installation failed: " + (out or "")[-500:])
            return False
        ok("SMS, Telephony and AT guard installed. No SMS sent or calls placed.")
        return True
    finally:
        ssh.run("cd " + directory + " && rm -f " + " ".join(SERVICE_FILES) +
                " telephony.lua overview.htm odu_sms_ril.so; rmdir " + directory + "\nexit 0\n")


def stage5_archive(cfg: Cfg, refresh_state: bool = True) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up")
        return False
    print()
    if cfg.dry:
        info("[dry-run] would rebuild /data/custom_backup.tgz + /etc/init.d/1restore")
        return True
    info("rebuilding /data/custom_backup.tgz + /etc/init.d/1restore")
    guard = "ZYF_INIT_END"
    script = (
        "PATH=/bin:/usr/bin:/sbin:/usr/sbin:/usr/local/bin; export PATH\n"
        "rm -rf /tmp/zf_build && mkdir -p /tmp/zf_build\n"
        + "".join("mkdir -p /tmp/zf_build/$(dirname %s)\ncp /%s /tmp/zf_build/%s 2>/dev/null || true\n"
                  % (p, p, p) for p in ARCHIVE_PATHS)
        + "cd /tmp/zf_build && tar czf /tmp/zf_new.tgz . && cd /\n"
          "SZ=$(wc -c < /tmp/zf_new.tgz 2>/dev/null)\n"
          "CORE=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'admin_cellular/status.htm')\n"
          "CTL=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'admin_cellular/overview.htm')\n"
          "VU=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'data/vendor_up.sh')\n"
          "SS=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'data/sim_switch.sh')\n"
          "UL=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'data/sim_unlock.sh')\n"
          "NET=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'data/net_up.sh')\n"
          "WC1=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'etc/mini_httpd1.conf$')\n"
          "WC2=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'etc/mini_httpd2.conf$')\n"
          "WUD=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'etc/udhcpd.conf$')\n"
          "WRD=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -c 'etc/radvd.conf$')\n"
          "SMSF=$(tar tzf /tmp/zf_new.tgz 2>/dev/null | grep -cE '(usr/bin/odu_sms.lua|www/luci-static/resources/view/sms/sms.js|usr/lib/odu_sms_ril.so|usr/lib/lua/luci/voice_control.lua|usr/lib/lua/luci/controller/admin/telephony.lua|usr/lib/lua/luci/view/admin_telephony/overview.htm|usr/bin/at-query-guard.lua|etc/init.d/at-query-guard)$')\n"
          "HAS_SMS=0; [ -f /usr/bin/odu_sms.lua ] && HAS_SMS=1\n"
          "SMS_OK=1; if [ \"$HAS_SMS\" = \"1\" ]; then [ \"$SMSF\" -ge 8 ] || SMS_OK=0; fi\n"
          "if [ \"$SZ\" -gt 1000 ] && [ \"$CORE\" -gt 0 ] && [ \"$CTL\" -gt 0 ] && "
          "[ \"$VU\" -gt 0 ] && [ \"$SS\" -gt 0 ] && [ \"$UL\" -gt 0 ] && [ \"$NET\" -gt 0 ] && "
          "[ \"$WC1\" -gt 0 ] && [ \"$WC2\" -gt 0 ] && [ \"$WUD\" -gt 0 ] && [ \"$WRD\" -gt 0 ] && "
          "[ \"$SMS_OK\" = \"1\" ]; then\n"
          "    cp /tmp/zf_new.tgz /data/custom_backup.tgz\n"
          "    chmod 600 /data/custom_backup.tgz\n"
          "    echo VERIFY=ok\n"
          "else\n"
          "    echo VERIFY=bad\n"
          "fi\n"
          "rm -f /tmp/zf_new.tgz\n"
        + "cat > /etc/init.d/1restore <<'%s'\n%s%s\n" % (guard, RESTORE_INIT, guard)
        + "chmod 755 /etc/init.d/1restore\n"
          "/etc/init.d/1restore enable 2>/dev/null\n"
          "rm -rf /tmp/zf_build\n"
          "echo SIZE=$(wc -c < /data/custom_backup.tgz)\n"
          "echo FILES=$(tar tzf /data/custom_backup.tgz | wc -l)\n"
          "echo CORE=$CORE CTL=$CTL\n"
          "echo VENDOR=$VU SWITCH=$SS UNLOCK=$UL NET=$NET\n"
          "echo ETC=$WC1/$WC2/$WUD/$WRD\n"
          "echo SMS=$SMSF HAS_SMS=$HAS_SMS\n"
          "exit 0\n")
    rc, out = ssh.run(script, timeout=180)
    txt = out or ""
    if rc == 0 and "VERIFY=ok" in txt:
        ok("archive + boot restore ready")
        for line in txt.splitlines():
            if line.startswith(("SIZE=", "FILES=", "CORE=", "CTL=", "VENDOR=",
                                "SMS=")):
                info(line)
        m_files = re.search(r"FILES=(\d+)", txt)
        if m_files and int(m_files.group(1)) < 35:
            warn("archive has only %s entries - check ARCHIVE_PATHS" % m_files.group(1))
        if refresh_state:
            refresh(cfg)
        return True
    bad("archive build failed - the old archive was left in place")
    if txt:
        info(txt.strip().splitlines()[-1][:160])
    if refresh_state:
        refresh(cfg)
    return False


def stage5_cache(cfg: Cfg) -> bool:
    ssh = SSH(cfg)
    if not ssh.check():
        bad("SSH is not up")
        return False
    if cfg.dry:
        info("[dry-run] would clear /tmp/luci-indexcache + module cache")
        return True
    rc, out = ssh.run(
        "rm -f /tmp/luci-indexcache* ; rm -rf /tmp/luci-modulecache/* ; "
        "echo CACHE_CLEARED\nexit 0\n", timeout=45)
    if "CACHE_CLEARED" in (out or ""):
        ok("LuCI cache cleared - reload the page (Ctrl+F5)")
        return True
    warn("cache not cleared")
    return False


def stage5(cfg: Cfg) -> None:
    while True:
        st = state(cfg)
        step_header("STAGE 5", "LuCI + SMS + vendor HTTPS",
                    "LuCI :80 + stock UI :443 + 5G NR controls + SMS + dark theme")
        panel("options", "embedded LuCI payload", [
            two_col("1", "Install LuCI + 5G NR controls + dark theme", "LuCI :80", "green"),
            two_col("2", "Rebuild the persistence archive", "boot restore", "teal"),
            two_col("3", "Clear the LuCI cache", "after any change", "blue"),
            two_col("4", "Open LuCI", "http://%s/" % cfg.host, "cyan"),
            two_col("5", "Open vendor UI", "https://%s/" % cfg.host, "cyan"),
            two_col("6", "Repair SMS + calls", "native SMS, calls and CPU guard", "violet"),
            "",
            two_col("i", "cellular app", st.get("luci") or "-", "dim"),
            two_col("i", "vendor HTTPS", st.get("vendor443") or "-", "dim"),
            two_col("i", "dark theme", "on" if st.get("dark") not in ("", "0", None) else "off",
                    "dim"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            stage5_install_luci(cfg)
            stage5_deploy(cfg)
            stage5_sms_install(cfg)
            stage5_archive(cfg)
            stage5_cache(cfg)
            pause(cfg)
        elif ch == "2":
            stage5_archive(cfg)
            pause(cfg)
        elif ch == "3":
            stage5_cache(cfg)
            pause(cfg)
        elif ch == "4":
            info("LuCI: http://%s/  (login: root / the password you set)" % cfg.host)
            pause(cfg)
        elif ch == "5":
            info("vendor UI: https://%s/  (accept the self-signed certificate)" % cfg.host)
            pause(cfg)
        elif ch == "6":
            stage5_sms_install(cfg)
            pause(cfg)
        else:
            bad("no such option: " + ch)
        refresh(cfg)


# ---------------------------------------------------------------------------
# stage 6 - diagnostics
# ---------------------------------------------------------------------------
def shell_show(cfg: Cfg, script: str, timeout: int = 90) -> str:
    ssh = SSH(cfg)
    rc, out = ssh.run(script + "\nexit 0\n", timeout=timeout)
    print()
    print("  " + style((out or "").strip()[:2600], "slate"))
    return out or ""


def stage6(cfg: Cfg) -> None:
    while True:
        step_header("STAGE 6", "Diagnostics",
                    "read-only checks, logs, speed triage and a remote shell")
        panel("options", None, [
            two_col("1", "Status card", "SSH / unlock / data", "cyan"),
            two_col("2", "Signal + serving cell", "RSRP / SINR / PCI", "teal"),
            two_col("3", "WAN / CLAT / DNS", "addresses + routes", "blue"),
            two_col("4", "Lock + registration state", "ESMLCK / C5GREG", "amber"),
            two_col("5", "Boot + data logs", "read-only", "violet"),
            two_col("6", "PC-side speed triage", "ping / DNS / HTTP", "green"),
            two_col("7", "Run a shell command", "one shot", "slate"),
            two_col("8", "eSIM L2 backhaul probe", "legacy diagnostic (data discontinued)", "yellow"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            st = state(cfg, force=True)
            if not st:
                bad("SSH is not up")
            else:
                rsrp, sinr = signal_of(st)
                cell = cell_of(st)
                panel("status  (live)", None, [
                    kv("model / fw", "%s / %s" % (st.get("model", "?"), st.get("fw", "?")), "white"),
                    kv("uptime", _uptime(st.get("uptime")), "slate"),
                    kv("SIM", (st.get("sim") or "-").replace("MIPC_SIM_STATUS_", ""),
                       "green" if (st.get("sim") or "").endswith("READY") else "red"),
                    kv("network", (st.get("nw") or "-").replace("MIPC_NW_REGISTER_STATE_", ""),
                       "green" if "HOME" in (st.get("nw") or "") else "amber"),
                    kv("band / PCI / ARFCN", "%s / %s / %s" % (cell["band"] or "-",
                                                               cell["pci"] or "-",
                                                               cell["arfcn"] or "-"), "white"),
                    kv("RSRP / SINR", "%s dBm / %s dB" % (rsrp or "-", sinr or "-"), "teal"),
                    kv("CLAT", "%s / %s" % (st.get("clat4") or "-", st.get("clat6") or "-"), "blue"),
                    kv("IPv6", st.get("wan6") or "-", "blue"),
                    kv("dnsmasq / watchdog", "%s / %s" % (st.get("dns") or "-",
                                                          "running" if (st.get("watch") or "0") not in ("", "0") else "stopped"),
                       "green"),
                ])
            pause(cfg)
        elif ch == "2":
            shell_show(cfg, "mipc_wan_cli --at_cmd 'AT+ECSQ' 2>&1 | tr -d '\\r'; "
                            "mipc_wan_cli --at_cmd 'AT+EDMFAPP=6,3' 2>&1 | tr -d '\\r'; "
                            "mipc_wan_cli --at_cmd 'AT+EDMFAPP=6,10' 2>&1 | tr -d '\\r'")
            pause(cfg)
        elif ch == "3":
            shell_show(cfg, "ip -4 -o addr show; echo; ip -6 addr show scope global; echo; "
                            "ip route; echo; grep -o 'local.v6 [^/]*' /proc/net/nat46/control 2>/dev/null; "
                            "echo; cat /etc/resolv.conf")
            pause(cfg)
        elif ch == "4":
            shell_show(cfg, "mipc_wan_cli --at_cmd 'AT+ESMLCK?' 2>&1 | tr -d '\\r'; "
                            "mipc_wan_cli --at_cmd 'AT+EMMCHLCK?' 2>&1 | tr -d '\\r'; "
                            "mipc_wan_cli --at_cmd 'AT+C5GREG?' 2>&1 | tr -d '\\r'; "
                            "mipc_wan_cli --at_cmd 'AT+CEREG?' 2>&1 | tr -d '\\r'")
            pause(cfg)
        elif ch == "5":
            shell_show(cfg, "echo '--- net_up ---'; tail -15 /tmp/net_up.log 2>/dev/null; "
                            "echo '--- watchdog ---'; tail -10 /tmp/sim_watch.log 2>/dev/null; "
                            "echo '--- dmesg ---'; dmesg | tail -10")
            pause(cfg)
        elif ch == "6":
            stage4_verify(cfg)
            pause(cfg)
        elif ch == "7":
            cmd = ask("shell command to run on the ODU", "uname -a")
            shell_show(cfg, cmd)
            pause(cfg)
        elif ch == "8":
            esim_backhaul_probe(cfg)
            pause(cfg)
        else:
            bad("no such option: " + ch)


# ---------------------------------------------------------------------------
# stage 7 - maintenance
# ---------------------------------------------------------------------------
def stage7(cfg: Cfg) -> None:
    while True:
        step_header("STAGE 7", "Maintenance",
                    "backup, re-deploy, reboot, factory reset")
        panel("options", None, [
            two_col("1", "Rebuild the backup archive", "custom_backup.tgz", "teal"),
            two_col("2", "Re-deploy everything", "scripts + LuCI + archive", "green"),
            two_col("3", "Stop the watchdogs", "until the next reboot", "amber"),
            two_col("4", "Reboot the ODU", "asks", "red"),
            two_col("5", "Factory reset (vendor web UI)", "stock only", "red"),
            "",
            two_col("i", "archive", (state(cfg).get("archive") or "?") + " B", "dim"),
            two_col("0", "Back", "main menu", "red"),
        ])
        ch = ask_raw("select")
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch == "1":
            stage5_archive(cfg)
            pause(cfg)
        elif ch == "2":
            stage4_deploy(cfg)
            stage5_install_luci(cfg)
            stage5_deploy(cfg)
            stage5_sms_install(cfg)
            stage5_archive(cfg)
            stage5_cache(cfg)
            pause(cfg)
        elif ch == "3":
            ssh = SSH(cfg)
            rc, out = ssh.run(STOP_SCRIPTS +
                              "echo STOPPED\nexit 0\n", timeout=45)
            if "STOPPED" in (out or ""):
                ok("watchdogs stopped for this boot")
                info("rc.local starts them again after a reboot (by design)")
            else:
                warn("partial - check with stage 6 option 5")
            pause(cfg)
        elif ch == "4":
            reboot_odu(cfg)
            pause(cfg)
        elif ch == "5":
            factory_reset(cfg)
            pause(cfg)
        else:
            bad("no such option: " + ch)
        refresh(cfg)


def reboot_odu(cfg: Cfg) -> None:
    print()
    if cfg.dry:
        info("[dry-run] would run: sync; reboot")
        return
    warn("the ODU reboots and the LAN drops for ~2 minutes")
    if not confirm("reboot %s now?" % cfg.host, False, cfg, forceable=False):
        return
    ssh = SSH(cfg)
    info("stopping the watchdogs and flushing the filesystem ...")
    ssh.run(STOP_SCRIPTS +
            "sync\n"
            "(sleep 2; reboot -f 2>/dev/null || reboot) "
            ">/dev/null 2>&1 &\n"
            "echo ZF_REBOOT_SCHEDULED\nexit 0\n", timeout=30)
    info("waiting for the LAN to drop ...")
    t0 = time.time()
    down = False
    while time.time() - t0 < 90:
        if not port_up(cfg.host, 22, timeout=1.0):
            down = True
            break
        time.sleep(2)
    if not down:
        warn("the ODU is still answering - forcing the reboot")
        ssh.run("sync; (sleep 1; reboot -f) >/dev/null 2>&1 &\nexit 0\n",
                timeout=15)
        t0 = time.time()
        while time.time() - t0 < 45:
            if not port_up(cfg.host, 22, timeout=1.0):
                down = True
                break
            time.sleep(2)
    if not down:
        bad("the ODU did not reboot - it may be wedged")
        info("power-cycle it (unplug PoE for 30 s), then re-run stage 1/6")
        return
    info("device is rebooting - waiting for SSH/LuCI ...")
    t0 = time.time()
    back = False
    while time.time() - t0 < 300:
        if port_up(cfg.host, 22) or port_up(cfg.host, 80):
            back = True
            break
        time.sleep(3)
    _CACHE.update(ports=None, state=None, t=0.0, t2=0.0)
    if back:
        ok("device is back")
        for _ in range(15):
            ssh = SSH(cfg)
            if ssh.check(timeout=20):
                ssh_bootstrap(ssh, quiet=True)
                ok("SSH login works again")
                return
            time.sleep(5)
        warn("the LAN is up, but SSH is not answering yet")
        info("wait another minute, then run stage 1 option 4")
    else:
        bad("device did not come back in 5 minutes")
        info("power-cycle the ODU (unplug PoE for 30 s) and run stage 1/6")
        info("if the next boot also hangs, boot with the stock rc.local:")
        info("  mount /data, rename /data/custom_backup.tgz, then power-cycle")


def factory_reset(cfg: Cfg) -> None:
    print()
    if cfg.dry:
        info("[dry-run] would POST /cgi-bin/setting_resetDefaultSetting.cgi")
        return
    bad("FACTORY RESET wipes the device configuration")
    info("vendor web UI action; the ODU reboots and loses the unlock state")
    if not confirm("continue?", False, cfg, forceable=False):
        return
    api = web_login(cfg)
    if not api:
        bad("web login failed")
        return
    # Stock AOD4101ZY CGI (Airtel/AOD UI).  The old ResetToFactory path is
    # kept as a fallback for other vendor builds.
    attempts = (
        ("/cgi-bin/setting_resetDefaultSetting.cgi",
         {"SystemCFG_reset_action_flag": "1"}),
        ("/cgi-bin/ResetToFactory.cgi", {"submitValue": "1"}),
    )
    last: Exception | None = None
    for path, data in attempts:
        try:
            api.req(path, data, ajax=True)
            ok("factory reset requested - the ODU will reboot")
            return
        except (urllib.error.URLError, OSError) as exc:
            last = exc
    bad("reset request failed: %s" % last)


# ---------------------------------------------------------------------------
# wizard
# ---------------------------------------------------------------------------
def wizard(cfg: Cfg) -> None:
    ask_credentials(cfg)
    banner(big=False)
    status_line(cfg)
    nxt = next_stage(cfg)
    if not nxt or nxt > 5:
        ok("LUCI + SMS work order complete (stages 1-5)")
        info("use the stage menus for diagnostics or maintenance")
        return
    step_header("WIZARD", "work order from stage %d" % nxt,
                "each step asks before it runs")
    if (not cfg.web_pass and not cfg.serial) or (cfg.ask_root and not cfg.root_pass):
        first_run_setup(cfg)
    if nxt <= 1:
        if confirm("stage 1: enable telnet recovery + SSH + set the root password?", True, cfg):
            if not stage1_enable_ssh(cfg):
                warn("stage 1 stopped: SSH login is not available - fix that first")
            elif not ensure_login(cfg, label="stage 1", force=True,
                                  attempts=2, quiet=False):
                bad("SSH login failed after enabling SSH")
                info("run stage 1 option 4 after a few seconds, or check the password")
            else:
                ssh = SSH(cfg)
                ssh_bootstrap(ssh, quiet=True)
                if set_root_password(cfg, ssh):
                    if persist_ssh(cfg, ssh):
                        ok("stage 1 complete: SSH + root password + persistence")
                    else:
                        warn("stage 1 incomplete: SSH persistence failed")
                else:
                    warn("stage 1 incomplete: root password / SSH re-login failed - persistence skipped")
        pause(cfg)
        refresh(cfg)
    if nxt <= 4 and not ensure_login(cfg, label="wizard", attempts=2, quiet=True):
        bad("SSH login is not working - stopping the wizard")
        info("fix access in stage 1 (option 4 tests the login), then run W again")
        return
    if nxt <= 2:
        if confirm("stage 2: unlock the network (ESMLCK + bands)?", True, cfg):
            st = state(cfg, force=True)
            if not st:
                bad("could not read the ODU state over SSH - stage 2 skipped")
            else:
                unlock_esmlck(cfg, SSH(cfg), st)
                stage2_radio(cfg)
        pause(cfg)
        refresh(cfg)
    if nxt <= 3:
        if confirm("stage 3: deploy the gateway scripts and bring data up?", True, cfg):
            if not stage4_deploy(cfg):
                warn("stage 4 stopped - files were not all deployed; apply/data skipped")
            else:
                stage4_apply(cfg)
                stage4_data(cfg)
                stage4_verify(cfg)
        pause(cfg)
        refresh(cfg)
    if nxt <= 4:
        if confirm("stage 4: install LuCI + cellular/SMS apps + dark theme?", True, cfg):
            stage5_install_luci(cfg)
            stage5_deploy(cfg)
            stage5_sms_install(cfg)
            stage5_archive(cfg)
            stage5_cache(cfg)
        pause(cfg)
    ok("wizard finished - the WORK ORDER panel shows the new state")


# ---------------------------------------------------------------------------
# help + main menu
# ---------------------------------------------------------------------------
def flow_panel() -> None:
    """End-to-end usage flow; prints only, never contacts the ODU."""
    banner(big=False)
    panel("USAGE FLOW", "ZyxelFlow " + VERSION + " - end to end", [
        style("pSIM = internet. eSIM = legacy/management only.", "amber", bold=True),
        "Airtel discontinued eSIM data. No profile is ever erased.",
        "",
        style("1  BEFORE YOU START", "green", bold=True),
        "   ODU powered, pSIM inserted, label serial at hand.",
        "   PC on the ODU LAN: 192.168.0.2/24, gateway 192.168.0.1.",
        "   Wi-Fi may stay connected for normal internet.",
        "   Python 3.10+ and plink.exe or ssh.exe (OpenSSH).",
        "   Keep zyxelflow.json private; never commit it.",
        "",
        style("2  FIRST RUN (once per ODU)", "green", bold=True),
        "   python ZyxelFlow.py",
        "   asks: serial (= stock web password), ODU IP, label,",
        "   root password to set (blank = same as serial).",
        "   The profile is saved by serial; later runs remember it.",
        "   More units: N in the menu, or --serial AZYODC...",
        "",
        style("3  ONE LOGIN PER RUN", "green", bold=True),
        "   Opening W/F/1-7/S asks once:",
        "   - port 22 open: current SSH password + new root (optional)",
        "   - port 22 shut: web UI password + root password to set",
        "   The tool probes admin/root, remembers what worked, then",
        "   sets root+admin shadow hashes (MD5). If SSH lands in the",
        "   vendor CLI (cmdsh) it tries to escape to a root shell; if that",
        "   fails, stage 1 option 7 opens a root shell through the stock",
        "   vendor telnet :23 cmdsh console and repairs /etc/passwd+shadow.",
        "   Nothing is hard-coded.",
    ])
    panel("USAGE FLOW", "the work order - what each step does", [
        style("4  W = GUIDED WORK ORDER", "cyan", bold=True),
        "   Resumes where the live state says you are.",
        two_col("1", "Connect & SSH", "web -> RemMagTELNET -> root pw -> RemMagSSH -> boot", "green"),
        two_col("2", "Carrier unlock", "ESMLCK, bands, RAT, APN", "yellow"),
        two_col("3", "Gateway scripts", "23 files + data path", "teal"),
        two_col("4", "LuCI & theme", "5G NR controls + SMS + archive", "blue"),
        two_col("5", "Diagnostics", "status, WAN, logs, PC test", "slate"),
        two_col("6", "Maintenance", "rebuild, redeploy, reboot", "red"),
        "",
        style("   What each stage does", "blue", bold=True),
        "   1  enables SSH in the vendor UI, sets the root password,",
        "      persists SSH/shadow across reboots, tests the login.",
        "   2  reads IMEI + AT+ESMLCK?, applies the unit's own code,",
        "      band mask, RAT, slot-aware APN, clears the cell lock.",
        "   3  deploys net_up, vendor_up, sim_switch/auto/urc/watch,",
        "      464XLAT, vendor UI, safe ACS block, vault and",
        "      boot hooks (23 files).",
        "   4  installs the LuCI 5G card + Overview 5G NR controls (RAT",
        "      15/19, APN, presets, ping, eSIM status, gated reboot), theme,",
        "      CLAT/IPv6 rows, SMS (engine + Messages/Contacts/Settings views)",
        "      and rebuilds /data/custom_backup.tgz.",
        "   5  read-only checks: status, signal, WAN/CLAT, lock,",
        "      logs, PC-side triage, legacy eSIM probe, remote shell.",
        "   6  archive rebuild, full redeploy, stop watchdogs, reboot;",
        "      factory reset exists but is never needed for this flow.",
    ])
    panel("USAGE FLOW", "deploy, switch, verify", [
        style("5  F = FULL DEPLOY (one click, 7 steps)", "amber", bold=True),
        "   1 SSH + root + persistence",
        "   2 ESMLCK unlock (saved/derived, per IMEI), band mask,",
        "     RAT 19, slot-aware APN (/data/sim_mode, AT+ESIMMAP?, IMSI)",
        "   3 23 gateway scripts (incl. safe ACS block) + boot hooks",
        "   4 pSIM: net_up -> IPv4/CLAT, DNS, DHCP, NAT/forwarding",
        "     eSIM: vendor_up -> management only (no internet)",
        "   5 LuCI 5G card + Overview NR controls, theme, cache",
        "   6 SMS: native RIL, voice controls and AT query guard",
        "   7 persistence archive + PC-side ping/DNS/HTTP check + summary",
        "   Only SSH failure stops it; the rest reports and continues.",
        "",
        style("6  S = SIM SWITCH", "yellow", bold=True),
        "   psim  -> internet path (Jio/BSNL APN; this unit: bsnlnet)",
        "   esim  -> legacy vendor/management slot, no data expected",
        "   Auto-switch: pSIM inserted -> pSIM; removed -> eSIM.",
        "   A manual action writes /data/sim_auto_hold; the hold clears",
        "   on the next insert/remove. Auto toggle: S -> 3.",
        "   Stay on pSIM unless you are actively testing eSIM.",
        "",
        style("7  VERIFY AFTER ANY CHANGE", "cyan", bold=True),
        "   Stage 5: status card, WAN/CLAT, lock state, logs.",
        "   PC: ping 192.168.0.1, DNS lookup, HTTP 204, open the UI.",
        "   About page: 4G/5G access tech + correct SIM slot.",
        "   Reboot once: 1restore brings back /data/custom_backup.tgz.",
        "   If Wi-Fi outranks Ethernet, test with --interface 192.168.0.2.",
        "",
        style("8  IF SOMETHING LOOKS WRONG", "red", bold=True),
        "   No SSH ......... stage 1, check port 22 and the PC subnet",
        "   Unlock fails ... stage 2 / nck audit; never guess codes",
        "   No internet .... stage 6 WAN/CLAT, slot, APN, pSIM presence",
        "   eSIM no data ... expected: the carrier discontinued it",
        "   Stale UI ....... stage 5 redeploy, wait ~30 s, Ctrl+F5",
        "   Protected work . vault PIN; keep zyxelflow.json private",
        "",
        style("SAFETY", "red", bold=True),
        "   No firmware flash, no mtd writes, no profile/ICCID erase,",
        "   no factory reset. ACS/TR-069/USP stay disabled. --dry-run",
        "   prints the exact remote script before anything is written.",
    ])


def help_panel(cfg: Cfg) -> None:
    banner(big=False)
    panel("HELP / ABOUT", "ZyxelFlow " + VERSION, [
        two_col("W", "run the work-order wizard", "resumes where you are", "green"),
        two_col("F", "FULL DEPLOY - one click", "7 steps, no questions", "amber"),
        two_col("1-6", "open one stage", "", "brand"),
        two_col("A", "change IP / serial / passwords", "saved config", "cyan"),
        two_col("C", "ESMLCK code for this unit",
                mask_code(cfg.code) if cfg.code else "(auto/ask)", "violet"),
        two_col("i", "NCK storage audit", "stage 2 -> 5  or  ZyxelFlow.py nck", "dim"),
        two_col("H", "this help", "", "magenta"),
        two_col("--flow", "end-to-end usage flow", "ZyxelFlow.py --flow", "dim"),
        "",
        style("Work order", "blue", bold=True)
        + "   1 SSH  2 unlock  3 gateway  4 LuCI  5 diag  6 maintenance",
        "",
        style("Passwords", "teal", bold=True),
        "  Stock Zyxel/Airtel ODU: the web UI password is the SERIAL NUMBER",
        "  printed on the label (AZYODC...). After that the tool asks which",
        "  root password to SET on the unit (blank = same as the web UI one)",
        "  and sets root+admin shadow hashes (MD5 via chpasswd, openssl fallback).",
        "  Nothing is hard-coded.",
        "",
        style("Password prompts", "teal", bold=True),
        "  stock firmware: SSH user ADMIN, password = web UI password (serial).",
        "  the login shell may be the vendor CLI (cmdsh): the tool detects it and",
        "  tries to escape to a root shell automatically. If the SSH cmdsh scope",
        "  cannot escape, stage 1 -> 7 logs in to the stock vendor telnet :23",
        "  cmdsh console, opens a root shell with the verified quoted-newline",
        "  injection, and repairs /etc/passwd + shadow (also tests telnet :2323).",
        "  it probes admin + root, remembers the pair that works, and only then",
        "  sets the root password you want to SET (root + admin shadow hashes).",
        "  the first stage/wizard action of every run asks once:",
        "  - port 22 open : the SSH password that works NOW + optional new root",
        "                   password (they can be different)",
        "  - new unit     : the web UI password (= serial number) and the root",
        "                   password to set on the device",
        "",
        style("Multiple devices", "teal", bold=True),
        "  every run is saved under the device SERIAL, so unit #2 gets its own",
        "  host, passwords, ESMLCK code, APN and SSH hostkey.",
        "    [N] New Zyxel  - asks serial, IP, label, web/root password,",
        "                     ESMLCK code + APN, saves it, then offers the",
        "                     wizard right away (nothing pre-filled from #1).",
        "    [D] Devices    - switch / edit / delete a saved unit.",
        "  From the shell:",
        "    python ZyxelFlow.py --list-devices",
        "    python ZyxelFlow.py --device AZYODCXXXXXXXXXXX 4",
        "    python ZyxelFlow.py --serial AZYODCXXXXXXXXXXX w   (new profile)",
        "",
        style("ESMLCK (network lock)", "teal", bold=True),
        "  stage 2 reads IMEI + AT+ESMLCK? itself. state 2 = unlocked and",
        "  state 4 = permanently disabled, so the unit is already free when",
        "  every group reads 2 or 4. Otherwise paste the 8-digit code; the",
        "  derived guesses are only tried if you ask for them (off by default,",
        "  a wrong code can burn retries). A working code is remembered per",
        "  IMEI in zyxelflow.json and in /data/esmlck.code. Stage 2 -> 5 or",
        "  'ZyxelFlow.py nck' audits every readable storage location and shows",
        "  where the code came from (the modem never exposes the NCK itself).",
        "",
        style("OpenWrt side", "teal", bold=True),
        "  eSIM: legacy/management path only. Airtel eSIM data service is",
        "  discontinued; vendor_up.sh can restore ccc_be -> cm -> ccmniX but",
        "  no internet is expected (LAN stays management-only; gretap1 out of br0).",
        "  pSIM: net_up.sh does APN -> data call -> IPv4 first (CLAT only when",
        "  IPv6-only) -> NAT/forwarding + DNS/DHCP for Ethernet LAN clients and",
        "  a downstream router behind the ODU (the working internet path).",
        "  sim_watch.sh re-runs the right path every 20 s, so the SIM coming",
        "  back gives internet automatically.",
        "  SIM hot-plug: sim_urc.sh follows the modem +ESIMS URC (physical",
        "  insert/remove) and publishes /tmp/psim_present; sim_auto.sh then",
        "  switches eSIM <-> pSIM with hysteresis and a manual hold.",
        "  pSIM quarantines cm/scd/GRE agents reversibly in /data/sim_quarantine;",
        "  eSIM restores the originals byte-for-byte. No profile is ever erased.",
        "  Stage 6 option 8 runs the legacy gretap1 DHCP probe (diagnostic only).",
        "",
        "  Status -> Overview (Cellular 5G NR): slot switch, RAT 15",
        "  (5G SA only) vs RAT 19 (4G/5G auto, saved in /data/custom_rat),",
        "  carrier presets, custom APN, reconnect, ping/HTTP test, reboot",
        "  (typed REBOOT) and eSIM identity/profiles. Real eSIM add/enable/",
        "  remove only works if lpac exists on the unit and Slot 2 is active;",
        "  otherwise it is honest management-only (never faked/erased).",
        "",
        style("LuCI cellular app", "teal", bold=True),
        "  Status -> Overview shows one interactive 'Cellular 5G NR' card",
        "  directly under Memory (RSRP bar, CLAT IPv4, IPv6 /64, DNS) with",
        "  the only two SIM actions: 'Revert back to use eSIM' and 'Apply",
        "  settings to use pSIM'. The separate Primary Cell block was removed.",
        "  Cellular -> Status keeps the Jio-style IPv4/IPv6 network tables.",
        "  Cellular -> SMS: one page, left nav switches Messages (conversation",
        "  view + compose/reply), Contact Book and Settings. Served by",
        "  odu_sms.lua over native RIL; prefs/contacts in /etc/odu_sms.",
        "",
        style("Files", "amber", bold=True),
        "  config : " + CONFIG_PATH,
        "  payload: " + PAYLOAD_DIR + "  (optional override, else embedded)",
        "",
        style("Safety", "red", bold=True),
        "  no firmware flash, no mtd writes; reboot / reset always ask;",
        "  stock cm/ztr69/hachi stay alive (ACS/TR-069 blocked at",
        "  firewall + DNS sinkhole, never chmod 000/killed);",
        "  --dry-run prints the exact remote script.",
        "",
        style("Author", "teal", bold=True),
        "  " + credit_line(),
        "  repo / issues : " + REPO_URL,
        "  made for the Jio-locked Zyxel NR7002 / AOD4101ZY ODUs - share it,",
        "  test it on your unit and send the logs if a build differs.",
    ])


def set_host(cfg: Cfg) -> None:
    cfg.host = ask("ODU IP address", cfg.host)
    serial = ask("device serial (default password)", cfg.serial)
    if serial:
        cfg.serial = serial
    note = ask("label for this unit (optional)", cfg.note)
    if note:
        cfg.note = note
    old_web, old_root = cfg.web_pass, cfg.root_pass
    pw = ask_secret("web UI password (blank = keep current%s)"
                    % ("" if cfg.web_pass else ", default = serial"))
    if pw:
        if old_web and pw != old_web:
            cfg._old_web_pass = old_web
        cfg.web_pass = pw
    rp = ask_secret("Root password to set on the ODU (blank = keep)")
    if rp:
        if old_root and rp != old_root:
            cfg._old_root_pass = old_root
        cfg.root_pass = rp
    apn = ask("APN for this unit ('auto' = detect from SIM)",
              cfg.apn if cfg.apn_explicit else "auto")
    if apn and apn.strip().lower() != "auto":
        cfg.apn = apn
        cfg.apn_explicit = True
    else:
        cfg.apn_explicit = False
    save_config(cfg)
    ok("saved profile %s" % device_label(cfg))


def ask_credentials(cfg: Cfg) -> None:
    """Ask once per run, before the first device action.

    Port 22 open -> stock firmware logs in as admin with the web password
    (serial). Ask that, then optionally the NEW root password to set.
    Port 22 shut -> new unit: web UI password (= serial) + root password.
    """
    if cfg.cred_ready:
        return
    banner(big=False)
    port = cfg.port or 22
    if port_up(cfg.host, port, 1.2):
        step_header("DEVICE LOGIN", "SSH is already open",
                    "stock Zyxel: user admin + web UI password (serial)")
        info("current user : %s" % (cfg.login_user or "admin"))
        if cfg.login_pass or cfg.web_pass:
            info("saved secret : %s" % mask_pw(cfg.login_pass or cfg.web_pass))
        old_login_user, old_login_pass = cfg.login_user, cfg.login_pass
        old_root = cfg.root_pass
        user = ask("SSH user", cfg.login_user or "admin")
        if user:
            cfg.login_user = user
        pw = ask_secret("SSH password to log in NOW (blank = saved / web / serial)")
        new_user = cfg.login_user or "admin"
        if old_login_pass and ((pw and pw != old_login_pass)
                               or new_user != (old_login_user or "admin")):
            # Keep the previous working login as a fallback candidate so a
            # typo in the new password does not strand the probe.
            cfg._old_login_pass = old_login_pass
            cfg._old_login_user = old_login_user or "admin"
        if pw:
            cfg.login_pass = pw
        print()
        info("The root password you set later can be different - the tool")
        info("logs in with the SSH password above, then sets root+admin shadow hashes")
        rp = ask_secret("Root password to SET after login (blank = keep current)")
        if rp:
            if old_root and rp != old_root:
                cfg._old_root_pass = old_root
            cfg.root_pass = rp
        cfg._pass_asked = True
        cfg.cred_ready = True
        cfg._login_fail_at = 0.0
        save_config(cfg)
        return
    step_header("DEVICE LOGIN", "new device - web password + root password to set",
                device_label(cfg))
    if not cfg.serial:
        serial = ask("Device serial number (label: AZYODC...)")
        if serial:
            cfg.serial = serial
    serial_before = cfg.serial
    old_web, old_root = cfg.web_pass, cfg.root_pass
    wp = ask_secret("Web UI password (blank = keep saved, else the serial)")
    if wp:
        if cfg.serial == serial_before and old_web and wp != old_web:
            cfg._old_web_pass = old_web
        cfg.web_pass = wp
    elif not cfg.web_pass:
        cfg.web_pass = cfg.serial
    print()
    info("web UI password : %s" % mask_pw(cfg.web_pass))
    rp = ask_secret("Root password to SET on this ODU (blank = web password)")
    if rp and cfg.serial == serial_before and old_root and rp != old_root:
        cfg._old_root_pass = old_root
    cfg.root_pass = rp or cfg.web_pass or cfg.serial
    cfg._pass_asked = True
    info("root password   : %s" % mask_pw(cfg.root_pass))
    save_config(cfg)
    cfg.cred_ready = True
    cfg._login_fail_at = 0.0


def print_devices() -> None:
    store = load_store()
    if not store["devices"]:
        info("no devices saved yet - run the tool once without --device")
        return
    rows = []
    for i, key in enumerate(sorted(store["devices"]), 1):
        dev = store["devices"][key]
        cur = key == store.get("active")
        rows.append("%s %d. %-20s %-15s %-18s %s"
                    % ("*" if cur else " ", i, key,
                       dev.get("host") or DEFAULT_HOST,
                       (dev.get("note") or "-")[:18],
                       mask_pw(dev.get("root_pass", ""))))
    panel("DEVICES", "%d profile(s) · %s" % (len(rows), CONFIG_PATH), rows)


def new_device(cfg: Cfg, announce: bool = True) -> bool:
    """Ask every required detail for a new ODU and save it as a profile."""
    banner(big=False)
    step_header("NEW ZYXEL", "naya ODU - saari required details ek jagah",
                "serial = identity, baaki sab isi profile me save hota hai")
    store = load_store()
    serial = ask("Device serial number (label: AZYODC...)")
    if not serial:
        warn("serial ke bina profile save nahi hoti")
        return False
    existing = resolve_device(store, serial)
    if existing:
        dev = store["devices"][existing]
        warn("yeh serial pehle se saved hai: %s · %s"
             % (dev.get("host") or DEFAULT_HOST, dev.get("note") or "-"))
        if not confirm("usi profile ko khol lein?", True, cfg):
            return False
        apply_device(cfg, existing)
        cfg.ask_root = True
        cfg._pass_asked = False
        ok("ab %s par kaam ho raha hai" % device_label(cfg))
        return True
    if len(store["devices"]) >= 1:
        info("already saved: %d unit(s) - purani profile safe rahegi"
             % len(store["devices"]))
    cfg.device_id = ""
    cfg.serial = serial
    cfg.hostkey = ""
    cfg.code = ""
    # Never inherit the previous ODU's slot, SSH login, key or custom port:
    # every profile must start from the stock defaults.
    cfg.sim_mode = ""
    cfg.sim_ui = ""
    cfg.login_user = ""
    cfg.login_pass = ""
    cfg.ssh_ready = False
    cfg.key = ""
    cfg.port = 22
    cfg.apn = "jionet"
    cfg.apn_explicit = False
    cfg.host = ask("ODU IP address", DEFAULT_HOST)
    cfg.note = ask("Label for this unit (ghar / shop / client-A)", "")
    wp = ask_secret("Web UI password (blank = the serial number)")
    cfg.web_pass = wp or cfg.serial
    rp = ask_secret("Root password to SET on this ODU (blank = web UI password)")
    cfg.root_pass = rp or cfg.web_pass
    cfg.code = re.sub(r"\D", "", ask(
        "ESMLCK code (8 digits, blank = tool device se khud padhega)",
        cfg.code))[:12]
    _apn = ask("APN ('auto' = detect from SIM: Jio/VI/BSNL/Airtel)", "auto")
    if _apn and _apn.strip().lower() != "auto":
        cfg.apn = _apn
        cfg.apn_explicit = True
    else:
        cfg.apn_explicit = False
    cfg._pass_asked = True
    cfg.ask_root = True
    panel("NEW ZYXEL  confirm", None, [
        kv("serial", cfg.serial, "white"),
        kv("host", cfg.host, "white"),
        kv("label", cfg.note or "-", "violet"),
        kv("web password", mask_pw(cfg.web_pass), "slate"),
        kv("root password", mask_pw(cfg.root_pass), "slate"),
        kv("ESMLCK code", mask_code(cfg.code) if cfg.code else "auto (device se)",
           "teal"),
        kv("APN", cfg.apn if cfg.apn_explicit else "auto (SIM se)", "teal"),
    ])
    if not confirm("save this profile?", True, cfg):
        return False
    save_config(cfg)
    ok("profile saved - %s" % device_label(cfg))
    info("%d device(s) stored in %s"
         % (len(load_store()["devices"]), CONFIG_PATH))
    cfg.cred_ready = True
    if announce and confirm("abhi setup shuru karein? (stages 1-5)", True, cfg):
        wizard(cfg)
    return True


def device_menu(cfg: Cfg) -> None:
    while True:
        store = load_store()
        keys = sorted(store["devices"])
        rows = []
        for i, key in enumerate(keys, 1):
            dev = store["devices"][key]
            cur = key == (cfg.device_id or store.get("active"))
            left = style(("▶ " if cur else "  ") + "[%d]" % i,
                         "green" if cur else "slate", bold=cur)
            rows.append(fit(left + " " + key,
                            "%s · %s" % (dev.get("host") or DEFAULT_HOST,
                                         (dev.get("note") or "-"))))
        if not rows:
            rows = [style("nothing saved yet - press N to add this ODU", "dim")]
        rows += ["", style("N add device   E edit current   D delete   0 back", "dim")]
        step_header("DEVICES", "one profile per ODU (serial = identity)",
                    "switching loads that unit's host, passwords + hostkey")
        panel("saved devices", "%d profile(s)" % len(keys), rows)
        ch = ask_raw("select").lower()
        if ch in ("", "0", "b", "back", "q"):
            return
        if ch.isdigit():
            i = int(ch) - 1
            if 0 <= i < len(keys) and apply_device(cfg, keys[i]):
                cfg.ask_root = True
                cfg._pass_asked = False
                ok("now working on %s" % device_label(cfg))
                return
            bad("no device %s" % ch)
            continue
        if ch == "n":
            new_device(cfg, announce=False)
            continue
        if ch == "e":
            set_host(cfg)
            continue
        if ch == "d":
            token = ask("serial or number to delete")
            name = resolve_device(store, token)
            if not name:
                bad("no such device")
                continue
            if not confirm("delete profile %s?" % name, False, cfg):
                continue
            store["devices"].pop(name, None)
            if store.get("active") == name:
                store["active"] = next(iter(store["devices"]), "")
            write_store(store)
            ok("deleted %s" % name)
            continue
        bad("no such option: " + ch)


def full_deploy(cfg: Cfg) -> None:
    """One click: SSH -> unlock -> gateway -> data -> LuCI -> SMS -> archive."""
    ask_credentials(cfg)
    ask_sim_ui(cfg, "full deploy")
    banner(big=False)
    step_header("FULL DEPLOY", "one click - 7 steps in order",
                "stops only if SSH cannot be enabled; everything else reports")
    panel("plan", None, [
        kv("device", device_label(cfg), "white"),
        kv("web password", mask_pw(cfg.web_pass), "slate"),
        kv("root password", mask_pw(cfg.root_pass), "slate"),
        kv("SIM slot", cfg.sim_mode or "auto-detect after SSH", "teal"),
        kv("eSIM", "legacy/management-only (Airtel data discontinued)", "amber"),
        kv("APN", "airtelfwamdu.com (eSIM legacy)" if cfg.sim_mode == "esim"
           else ((cfg.apn if cfg.apn_explicit else "auto (SIM se: Jio/VI/BSNL/Airtel)")
                 if cfg.sim_mode == "psim"
                 else "auto-detect, eSIM keeps the vendor APN"), "teal"),
        kv("LuCI SIM controls",
           "shown (our ODU)" if sim_ui_flag(cfg) else "hidden (client UI)",
           "teal"),
        kv("unlock code",
           mask_code(cfg.code) if cfg.code else "saved / derived from the unit",
           "teal"),
        "",
        "  SSH + root password -> ESMLCK -> bands/RAT/APN -> cell lock",
        "  -> gateway + CLAT -> LuCI :80 + SMS + vendor HTTPS :443",
        "  -> persistence archive -> PC-side verification",
    ])
    info("checking which way into the unit is open ...")
    access_matrix(cfg)
    if not cfg.sim_mode and port_up(cfg.host, cfg.port or 22, 1.0):
        detect_sim_mode(cfg)
    if cfg.sim_mode == "esim":
        warn("device is on eSIM: Airtel eSIM data service is discontinued. "
             "Full deploy can restore management/vendor access only; "
             "pSIM is required for internet.")
    if not confirm("run the full deploy now?", True, cfg):
        return
    results: list[tuple[str, bool]] = []

    def mark(name: str, good: bool) -> bool:
        results.append((name, bool(good)))
        return bool(good)

    def finish(stopped: bool = False) -> None:
        save_config(cfg)
        rows = [style(("V " if good else "! ") + name,
                      "green" if good else "red") for name, good in results]
        good = sum(1 for _, ok_ in results if ok_)
        rows += ["",
                 style("  device: %s" % device_label(cfg), "dim"),
                 style("  LuCI:   http://%s/  (Ctrl+F5 after the cache clear)"
                       % cfg.host, "dim"),
                 style("  SMS:    http://%s/cgi-bin/luci/admin/cellular/sms  (LuCI login)"
                       % cfg.host, "dim"),
                 style("  vendor: https://%s/  (self-signed certificate)"
                       % cfg.host, "dim")]
        panel("FULL DEPLOY  " + ("stopped" if stopped else "done"),
              "%d/%d steps ok" % (good, len(results)), rows)

    try:
        print()
        step_header("FULL DEPLOY", "1/7  SSH access + root password")
        if not stage1_enable_ssh(cfg):
            mark("SSH access", False)
            bad("SSH is not answering - full deploy stopped")
            print_ssh_probe_failure(cfg, "SSH access failed")
            info("check the web UI password / the LAN cable, then run it again")
            info("if SSH port is open but passwords fail: stage 1 -> 7 "
                 "(telnet :%d / vendor :%d)"
                 % (TELNET_PORT, VENDOR_TELNET_PORT))
            finish(stopped=True)
            return
        if not ensure_login(cfg, label="full deploy", force=True,
                            attempts=2, quiet=False):
            mark("SSH access", False)
            bad("port 22 is open but no known password logged in")
            print_ssh_probe_failure(cfg, "SSH access failed")
            info("stock login is admin + the web UI password (serial)")
            info("type the current SSH password in the login prompt, or ")
            info("set it in [A] (IP/serial/passwords) and run F again")
            info("stage 1 -> 7 resets root/admin via telnet :%d or vendor :%d"
                 % (TELNET_PORT, VENDOR_TELNET_PORT))
            finish(stopped=True)
            return
        ssh = SSH(cfg)
        mark("SSH access", True)
        ssh_bootstrap(ssh)
        if not set_root_password(cfg, ssh):
            warn("root password step failed - continuing with the existing login")
        if not ensure_login(cfg, label="full deploy after password",
                            force=True, attempts=2, quiet=False):
            mark("root password re-login", False)
            bad("SSH login is not working after the root password step - full deploy stopped")
            info("run stage 1 option 4 / [A] with the current SSH password, then F again")
            finish(stopped=True)
            return
        if not persist_ssh(cfg, ssh):
            warn("SSH persistence step failed - continuing with the deploy")
        ssh = SSH(cfg)
        if not cfg.dry:
            ssh.run(STOP_SCRIPTS +
                    "rm -rf /tmp/net_up.lock 2>/dev/null || true\nexit 0\n",
                    timeout=30)

        print()
        step_header("FULL DEPLOY", "2/7  carrier unlock, bands, APN")
        st = state(cfg, force=True) or {}
        table = parse_esmlck(st.get("esmlck", ""))
        if cfg.dry:
            info("[dry-run] would read AT+ESMLCK? and apply the saved/derived code")
            mark("ESMLCK unlock", True)
        elif table.get("unlocked"):
            ok("ESMLCK already unlocked - no code needed")
            mark("ESMLCK unlock", True)
        elif table.get("groups"):
            imei, imsi = st.get("imei", ""), st.get("imsi", "")
            if not cfg.code and not (cfg.codes.get(imei) or cfg.codes.get(imsi)):
                warn("no code saved for %s - trying up to 3 derived ones"
                     % (imei or "this unit"))
                cfg._candidates = esmlck_candidates(imei, imsi)
            mark("ESMLCK unlock", unlock_esmlck(cfg, ssh, st))
            cfg._candidates = []
        else:
            warn("AT+ESMLCK? did not answer - skipping the code step")
            mark("ESMLCK unlock", False)
        radio_ok = stage2_radio(cfg, auto=True, refresh_state=False)
        cell_ok = stage2_cell_lock(cfg, auto=True, refresh_state=False)
        mark("bands + RAT + APN", radio_ok and cell_ok)

        print()
        step_header("FULL DEPLOY", "3/7  gateway scripts")
        deploy_ok = stage4_deploy(cfg)
        mark("gateway files", deploy_ok)
        apply_ok = stage4_apply(cfg, auto=True, refresh_state=False)
        mark("unlock + LED + watchdog", apply_ok)

        print()
        step_header("FULL DEPLOY", "4/7  data call + 464XLAT")
        data_ok = stage4_data(cfg, refresh_state=False)
        mark("data / CLAT / DNS", data_ok)

        print()
        step_header("FULL DEPLOY", "5/7  LuCI 5G app + dark theme")
        luci_base_ok = stage5_install_luci(cfg)
        luci_app_ok = stage5_deploy(cfg, ask_choice=False)
        cache_ok = stage5_cache(cfg)
        mark("LuCI + theme", luci_base_ok and luci_app_ok and cache_ok)
        refresh(cfg)

        print()
        step_header("FULL DEPLOY", "6/7  SMS, calls and AT guard")
        sms_ok = stage5_sms_install(cfg)
        mark("SMS", sms_ok)

        print()
        step_header("FULL DEPLOY", "7/7  persistence archive + verification")
        arch_ok = stage5_archive(cfg, refresh_state=False)
        mark("persistence archive", arch_ok)
        if cfg.dry:
            info("[dry-run] would ping / DNS / HTTP from the PC")
            verify_ok = True
        else:
            verify_ok = stage4_verify(cfg)
        mark("PC-side check", verify_ok)
        refresh(cfg)
        finish()
    except (RuntimeError, OSError, urllib.error.URLError, subprocess.SubprocessError) as exc:
        bad("full deploy hit an error: %s" % exc)
        finish(stopped=True)


def access_matrix(cfg: Cfg) -> None:
    """Show which ways into the unit are open right now."""
    probe = (("ssh", cfg.port or 22), ("vendor-telnet", VENDOR_TELNET_PORT),
             ("web", 80))
    bits = []
    for name, port in probe:
        up = port_up(cfg.host, port, 0.7)
        bits.append(style("%s:%s" % (name, "open" if up else "-"),
                          "green" if up else "dim"))
    print("  " + style("access ", "dim") + style("  ·  ", "dim").join(bits))
    print()


def ensure_data_path(cfg: Cfg) -> None:
    """Idempotent data-path guard, run once per tool launch, before any option.

    A vendor factory reset, an airplane toggle, or a slot flip can leave the
    modem parked in CFUN 4 (RF off) with no WAN, and nothing re-arms it until a
    SIM swap.  On every run, once SSH creds are ready, clear a stale net_up
    lock, force CFUN=1 if the radio is parked, and launch net_up.sh (which also
    binds CFUN=1 and waits for registration) when there is no ccmni default
    route.  A no-op - one AT read plus one route check - when data is already
    up, so it is safe before every menu option, including diagnostics/LuCI.
    """
    if getattr(cfg, "_data_checked", False):
        return
    cfg._data_checked = True
    if cfg.dry or not cfg.probe or not cfg.cred_ready:
        return
    try:
        ssh = SSH(cfg)
        if not ssh.check(timeout=12):
            return
        script = r"""
# Clear a stale bring-up lock (a dropped SSH session or the OOM killer leaves
# it behind, which would make net_up.sh and the watchdog skip recovery).
if [ -d /tmp/net_up.lock ]; then
    p=$(cat /tmp/net_up.lock/pid 2>/dev/null)
    { [ -z "$p" ] || ! kill -0 "$p" 2>/dev/null; } && rm -rf /tmp/net_up.lock
fi
UP=0
ip route show default 2>/dev/null | grep -q 'dev ccmni' && UP=1
CF=$(mipc_wan_cli --at_cmd 'AT+CFUN?' 2>/dev/null | sed -n 's/.*CFUN:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
if [ "$UP" = "1" ] && [ "$CF" = "1" ]; then
    echo ZF_DATA=up
    exit 0
fi
# Radio parked off (CFUN 4/0) -> bind it on so registration can happen.
if [ "$CF" != "1" ]; then
    mipc_wan_cli --at_cmd 'AT+CFUN=1' >/dev/null 2>&1 || true
fi
# Only pSIM has the manual net_up path; adopt it when slot 1 is already active
# (ESIMMAP=1) so net_up.sh does not fall back to the stock vendor path.
M=$(tr -d ' \r\n' < /data/sim_mode 2>/dev/null)
if [ "$M" != "psim" ]; then
    EM=$(mipc_wan_cli --at_cmd 'AT+ESIMMAP?' 2>/dev/null | sed -n 's/.*ESIMMAP:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)
    [ "$EM" = "1" ] && { printf 'psim\n' > /data/sim_mode; M=psim; }
fi
if [ "$M" = "psim" ] && [ ! -d /tmp/net_up.lock ] && [ -x /data/net_up.sh ]; then
    /data/net_up.sh >/tmp/net_up.out 2>&1 &
    echo "ZF_DATA=bringup cfun=${CF:-?}"
else
    echo "ZF_DATA=skip mode=${M:-none} cfun=${CF:-?}"
fi
exit 0
"""
        rc, out = ssh.run(script, timeout=40)
        t = out or ""
        if "ZF_DATA=bringup" in t:
            info("data path was down - forced CFUN=1 and started net_up (background)")
        elif "ZF_DATA=skip" in t and "mode=psim" not in t:
            # eSIM / unknown slot: the vendor path owns data, nothing to do.
            pass
    except Exception:
        # Never let the always-on guard block the menu or a stage.
        return


def main_menu(cfg: Cfg) -> None:
    while True:
        banner()
        status_line(cfg)
        render_work_order(cfg)
        panel("MENU", "pick a stage, or W to continue the work order", [
            two_col("W", "Continue the work order (wizard)", "", "green"),
            two_col("F", "FULL DEPLOY - one click (7 steps)", "\"unlock + internet\"", "amber"),
            two_col("S", "SIM slot: eSIM or pSIM", "switch, no profile loss", "yellow"),
            two_col("N", "New Zyxel (add a device)", "serial / IP / passwords", "blue"),
            two_col("1", "Connect & SSH", "web UI -> root", "green"),
            two_col("2", "Carrier unlock", "ESMLCK / bands", "yellow"),
            two_col("3", "Gateway scripts", "data / CLAT / DNS", "teal"),
            two_col("4", "LuCI & theme", "5G NR controls + SMS", "blue"),
            two_col("5", "Diagnostics", "status / signal / logs", "slate"),
            two_col("6", "Maintenance", "backup / reboot / reset", "red"),
            rule(),
            two_col("A", "Device IP / serial / passwords", cfg.host, "cyan"),
            two_col("D", "Devices / profiles", "%d saved" % len(load_store()["devices"]), "green"),
            two_col("C", "ESMLCK code", mask_code(cfg.code) if cfg.code else "auto",
                    "violet"),
            two_col("H", "Help / about", "", "magenta"),
            two_col("Q", "Quit", "", "red"),
        ])
        ch = ask_raw("select")
        if not ch:
            continue
        if ch in ("q", "0", "quit", "exit"):
            print("  " + style("bye.", "dim"))
            return
        if ch in ("w", "wizard", "g", "guided", "f", "full", "deploy",
                  "s", "sim", "1", "2", "3", "4", "5", "6"):
            ask_credentials(cfg)
            ensure_data_path(cfg)
        if ch in ("f", "full", "deploy"):
            full_deploy(cfg)
            pause(cfg)
        elif ch in ("w", "wizard", "g", "guided"):
            wizard(cfg)
            pause(cfg)
        elif ch in ("s", "sim"):
            stage_sim(cfg)
        elif ch in ("n", "new"):
            new_device(cfg)
            pause(cfg)
        elif ch == "1":
            stage1(cfg)
        elif ch == "2":
            stage2(cfg)
        elif ch == "3":
            stage4(cfg)
        elif ch == "4":
            stage5(cfg)
        elif ch == "5":
            stage6(cfg)
        elif ch == "6":
            stage7(cfg)
        elif ch in ("a", "host", "ip"):
            set_host(cfg)
            pause(cfg)
        elif ch in ("d", "devices", "device"):
            device_menu(cfg)
            pause(cfg)
        elif ch in ("c", "code"):
            cur = cfg.code
            val = re.sub(r"\D", "", ask(
                "ESMLCK code (8 digits, blank = %s)"
                % ("keep saved" if cur else "auto/ask")))[:12]
            if val:
                cfg.code = val
                save_config(cfg)
                ok("code saved (hidden)")
            elif cur:
                info("saved unlock code kept (hidden)")
            pause(cfg)
        elif ch in ("h", "help", "?"):
            help_panel(cfg)
            pause(cfg)
        else:
            bad("no such option: " + ch)


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ZyxelFlow.py",
        description="Colourful guided flow for the Zyxel NR7002 / AOD4101ZY ODU "
                    "(SSH, carrier unlock, pSIM LAN internet, LuCI).",
        epilog="No target opens the menu; 1-6 opens a stage; s opens the SIM "
               "switch; esim/psim switches directly (pSIM = internet; Airtel "
               "eSIM is legacy/management-only, data discontinued); nck audits "
               "the code source; w runs the wizard; f runs the one-click full "
               "deploy; --flow prints the end-to-end usage flow.")
    ap.add_argument("target", nargs="?", default="",
                    help="menu (default), f (full deploy), w, s (SIM), "
                         "esim, psim, or a stage 1-6")
    ap.add_argument("--host", default=None, help="ODU address")
    ap.add_argument("--serial", default=None, help="device serial (default password)")
    ap.add_argument("--web-pass", default=None, help="vendor web UI password")
    ap.add_argument("--root-pass", default=None, help="root password to set / use")
    ap.add_argument("--code", default=None, help="ESMLCK 8-digit unlock code")
    ap.add_argument("--apn", default=None, help="pSIM APN; 'auto' (default) "
                    "detects the carrier from the SIM (Jio/VI/BSNL/Airtel)")
    ap.add_argument("--key", default=None, help="SSH private key (OpenSSH only)")
    ap.add_argument("--port", type=int, default=0, help="SSH port (default 22)")
    ap.add_argument("--ssh-tool", default="auto", choices=["auto", "plink", "ssh"])
    ap.add_argument("--user", default=None, help="SSH user (default root)")
    ap.add_argument("--device", metavar="SERIAL|IP|N", default=None,
                    help="work on a saved profile (serial, IP, label or list number)")
    ap.add_argument("--list-devices", action="store_true",
                    help="show the saved device profiles and exit")
    ap.add_argument("--about", action="store_true",
                    help="show the author / repo and exit")
    ap.add_argument("--flow", action="store_true",
                    help="print the end-to-end usage flow and exit")
    ap.add_argument("--set-host", metavar="IP", default=None,
                    help="save the ODU address and exit")
    ap.add_argument("--yes", "-y", action="store_true", help="skip normal prompts")
    ap.add_argument("--dry-run", action="store_true", help="print, do not run")
    ap.add_argument("--no-probe", action="store_true", help="do not read live state")
    ap.add_argument("--color", default="auto", choices=["auto", "always", "never"])
    ap.add_argument("--ascii", action="store_true", help="ASCII-only UI")
    ap.add_argument("--version", action="version", version="ZyxelFlow " + VERSION)
    return ap


def main() -> int:
    args = build_parser().parse_args()
    init_console(args.color, args.ascii)
    if args.about:
        banner()
        panel("ABOUT", "ZyxelFlow " + VERSION, [
            kv("tool by", AUTHOR_GH + " (GitHub)", "cyan"),
            kv("discord", AUTHOR_DC, "violet"),
            kv("repo", REPO_URL, "teal"),
            "",
            "  Zyxel NR7002 / AOD4101ZY (MT6890) ODU: SSH access, ESMLCK",
            "  carrier unlock, pSIM LAN internet (464XLAT / CLAT), LuCI 5G",
            "  card, SMS, calls and AT guard and multi-device",
            "  profiles - one Python file, no extras.",
            "",
            "  Safe ACS/TR-069 block: firewall + DNS sinkhole; stock cm,",
            "  ztr69 and hachi stay executable and alive. SSH is the only",
            "  remote shell - no telnet or ADB backdoor is left running.",
            "",
            "  Airtel eSIM data service is discontinued: eSIM remains a",
            "  reversible/management-only slot (profiles are never erased).",
            "",
            style("  made for the Jio-locked units; no firmware flashing.", "dim"),
        ])
        return 0
    if args.flow:
        flow_panel()
        return 0
    store = load_store()
    name = ""
    if args.device:
        name = resolve_device(store, args.device)
    if not name:
        name = store.get("active", "")
    dev = store["devices"].get(name) or {}
    profile_existed = bool(dev)
    if args.list_devices:
        print_devices()
        return 0
    if args.device and not dev:
        bad("no saved profile matches '%s'" % args.device)
        print_devices()
        return 2
    # --serial with a different number means a NEW unit, not a rename
    new_unit = bool(args.serial and name
                    and args.serial != (dev.get("serial") or name)
                    and not args.device)
    if new_unit:
        name = ""
        dev = {}
    cfg = Cfg(
        host=args.host or dev.get("host") or DEFAULT_HOST,
        web_pass=args.web_pass or dev.get("web_pass", ""),
        root_pass=args.root_pass or dev.get("root_pass", ""),
        serial=args.serial or dev.get("serial", ""),
        code=args.code or dev.get("code", ""),
        key=args.key or dev.get("key", ""),
        ssh_tool=args.ssh_tool if args.ssh_tool != "auto" else dev.get("ssh_tool", "auto"),
        port=args.port or int(dev.get("port") or 0),
        yes=args.yes,
        dry=args.dry_run,
        color=args.color,
        ascii_mode=args.ascii,
        probe=not args.no_probe,
        user=args.user or dev.get("user") or DEFAULT_USER,
        ask_root=not bool(args.root_pass),
    )
    cfg.hostkey = dev.get("hostkey", "")
    cfg.codes = dict(store.get("codes") or {})
    cfg.note = dev.get("note", "")
    cfg.apn = args.apn or dev.get("apn") or "jionet"
    # Explicit only when the user passed --apn (not 'auto') or a saved profile
    # pinned one; otherwise the device auto-detects the carrier from the IMSI.
    if args.apn is not None:
        cfg.apn_explicit = args.apn.strip().lower() not in ("", "auto")
    else:
        cfg.apn_explicit = bool(dev.get("apn_explicit"))
    cfg.sim_mode = dev.get("sim_mode", "")
    cfg.sim_ui = "off"  # SIM controls always hidden in this build
    cfg.ssh_ready = bool(dev.get("ssh_ready"))
    cfg.login_user = dev.get("login_user", "")
    cfg.login_pass = dev.get("login_pass", "")
    cfg.device_id = name
    cfg.existing_profile = profile_existed
    if args.root_pass:
        cfg.cred_ready = True
    if new_unit:
        cfg.web_pass = args.web_pass or cfg.serial
        cfg.hostkey = ""
        cfg.note = ""

    if (args.root_pass or args.web_pass or args.serial or args.code
            or args.apn):
        save_config(cfg)

    if args.set_host:
        cfg.host = args.set_host
        save_config(cfg)
        print("saved host " + cfg.host + " for " + device_label(cfg))
        return 0

    if not find_plink() and not find_exe(["ssh.exe", "ssh"]) and not args.dry_run:
        bad("neither plink.exe nor ssh.exe was found")
        info("install PuTTY (plink) or enable the Windows OpenSSH client")
        return 2

    if ((not cfg.serial and not cfg.web_pass)
            or (cfg.ask_root and not cfg.root_pass)) \
            and not cfg.dry and not args.target:
        first_run_setup(cfg)

    target = (args.target or "").strip().lower()
    try:
        if target in ("f", "full", "deploy", "w", "wizard", "g", "guided",
                      "s", "sim", "esim", "psim", "nck", "code",
                      "1", "2", "3", "4", "5", "6"):
            ask_credentials(cfg)
            ensure_data_path(cfg)
        if target in ("f", "full", "deploy"):
            full_deploy(cfg)
        elif target in ("w", "wizard", "g", "guided"):
            wizard(cfg)
        elif target in ("s", "sim"):
            stage_sim(cfg)
        elif target in ("nck", "code"):
            banner()
            nck_audit(cfg)
        elif target in ("esim", "psim"):
            banner()
            step_header("SIM", "Switch SIM slot", target.upper())
            sim_apply(cfg, target, auto=True)
        elif target in ("1", "2", "3", "4", "5", "6"):
            {"1": stage1, "2": stage2, "3": stage4,
             "4": stage5, "5": stage6, "6": stage7}[target](cfg)
        elif target in ("h", "help", "?"):
            help_panel(cfg)
        else:
            main_menu(cfg)
    except Back:
        print()
        info("left the menu")
    except KeyboardInterrupt:
        print()
        info("interrupted")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
