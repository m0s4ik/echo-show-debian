#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""Writes the NetworkManager profile of a Wi-Fi network:

  WIFI_SSID=... WIFI_PSK=... wifi-profile.py FILE

The name and the password come from the environment: on a command line every program could read them.
"""
import os
import re
import sys
import uuid

ssid, psk = os.environ["WIFI_SSID"], os.environ.get("WIFI_PSK", "")
if not 1 <= len(ssid.encode()) <= 32:
    sys.exit("WIFI_SSID: 1 to 32 bytes")
# Not the 64 digits some systems store in place of the password: they are good for WPA2 only, and where a network offers
# WPA3 too NetworkManager would try that one, for ever.
if psk and not (8 <= len(psk) <= 63 and psk.isascii() and psk.isprintable()):
    sys.exit("WIFI_PSK: the password of the network, 8 to 63 characters, letters without accents")

# A name that is not made of plain letters goes as the list of its bytes: NetworkManager reads both, and "12", ";" and a
# space at the start mean something else in a string.
if not re.fullmatch("[A-Za-z][A-Za-z0-9._-]*( [A-Za-z0-9._-]+)*", ssid):
    ssid = "".join(f"{byte};" for byte in ssid.encode())
psk = re.sub("^ ", r"\\s", psk.replace("\\", "\\\\"))       # as GKeyFile wants them

lines = ["[connection]", "id=wifi", f"uuid={uuid.uuid4()}", "type=wifi", "autoconnect=true", "",
         "[wifi]", "mode=infrastructure", f"ssid={ssid}", ""]
if psk:
    lines += ["[wifi-security]", "key-mgmt=wpa-psk", f"psk={psk}", ""]
lines += ["[ipv4]", "method=auto", "", "[ipv6]", "method=auto", ""]
with open(os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
