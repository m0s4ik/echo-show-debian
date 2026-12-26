#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""The setup from a phone (docs/wifi-setup.md), tried from the phone's side, with three simulated radios: the first is
the device's; the second is the router of a home and the third a phone, each in a network of its own, so that all that
goes between them goes over the air. The driver of the board is not in this: it needs its chip. Nor is GitHub: this
machine is given one of its own, with made-up releases of the application.

tests/qemu.sh sends it, after the files in /tmp/wifi:
  in-guest-setup.py first     an image without any network, and nobody who can log in: the setup is open by itself. The
                              network and the login it makes stay
  in-guest-setup.py second    the same after a restart: opened by hand, and by itself when the network stays away. The
                              machine is then good for no other check
"""
import hashlib
import http.client
import http.server
import io
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEVICE = "10.42.0.1"
PAGE = f"http://{DEVICE}/"
ROUTER = "198.51.100.1"
HOME, NEW_HOME = "A home; its router", "Another home"           # the first WPA2, the other WPA3 only
HOME_PASSWORD = "correct horse battery"
USER, PASSWORD = "alex", "only for this test"
NAME, ZONE = "echoshow-c0ffee", "Pacific/Chatham"               # a zone that no image has by itself
OLD_ZONE = "Asia/Calcutta"                                      # a name that Chrome still gives to the page
FILES = Path("/tmp/wifi")
STATE = Path("/run/thinksmart-setup/state.json")
UNFINISHED = Path("/var/lib/thinksmart-setup/unfinished")      # nobody can log in yet
IDENTITY = Path("/root/.identity")                              # of tests/in-guest.sh
AP_HELPER = Path("/usr/local/sbin/echoshow-wifi-ap")
APP, GITHUB = "home-companion", "api.github.com"
APP_VERSION = Path("/opt/home-companion/VERSION")               # there once it is installed
failed = False


class Failed(Exception):
    pass


def run(*command, check=True, **options):
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60, check=False,
                          **options)
    if check and done.returncode:
        raise Failed(f"{' '.join(command)}: {done.returncode}\n{done.stdout.strip()}")
    return done.stdout.strip()


def check(what, test, *args):
    """One line of the result. A test that fails says why with an exception; what it returns goes next to its name."""
    global failed
    try:
        said, why = test(*args), ""
    except (Failed, OSError, ValueError, KeyError, subprocess.SubprocessError, http.client.HTTPException) as error:
        said, why = "", str(error) or type(error).__name__
    print(f"FAIL  setup: {what}\n" + "\n".join("      " + line for line in why.splitlines()[:30]) if why else
          f"ok    setup: {what}" + (f" ({said})" if said else ""), flush=True)
    failed |= bool(why)


def expect(wanted, got, what):
    if wanted != got:
        raise Failed(f"{what}: {got!r}, not {wanted!r}")


def wait(what, seconds, test):
    end = time.monotonic() + seconds
    while not (value := test()):
        if time.monotonic() > end:
            raise Failed(f"not in {seconds} s: {what}")
        time.sleep(0.2)
    return value


# --- the device -------------------------------------------------------------------------------------------------------

def state(key="state"):
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))[key]
    except FileNotFoundError:
        return "closed" if key == "state" else ""


def is_open():
    """The setup network is there, and nobody has entered the code yet."""
    start = time.monotonic()
    wait("the setup network", 90, lambda: state() == "waiting")
    return f"{time.monotonic() - start:.0f} s"


def is_closed():
    """Nothing of the setup is left."""
    def lines(*command):
        return run(*command).splitlines()
    wait("the end of the setup", 30, lambda: run("systemctl", "show", "-P", "SubState", "thinksmart-setup") in
         ("dead", "auto-restart"))
    left = [port for port in lines("ss", "-Hlntu") if re.search(rf" ({re.escape(DEVICE)}:|\S+:(67|80) )", port)]
    left += [table for table in lines("nft", "list", "tables") if table != "table inet filter"]
    left += [rule for rule in lines("nft", "list", "chain", "inet", "filter", "setup") if "ap0" in rule]
    left += [name for name in lines("nmcli", "-g", "NAME", "connection") if name.startswith("thinksmart-setup")]
    left += [str(path) for path in (Path("/sys/class/net/ap0"), STATE.parent) if path.exists()]
    if left:
        raise Failed("left behind:\n" + "\n".join(left))


def address(interface="wlan0"):
    """The address the router has given to the device, and the one the interface makes for itself (inet6)."""
    shown = json.loads(run("ip", "-j", "address", "show", interface))[0]["addr_info"]
    return {kind: next((a["local"] for a in shown if a["family"] == kind), "") for kind in ("inet", "inet6")}


def wifi(connected):
    wait(f"wlan0 {'on' if connected else 'without'} its network", 60, lambda: connected == run(
        "nmcli", "-g", "GENERAL.STATE", "device", "show", "wlan0").startswith("100 "))


# For a network that is shared NetworkManager wants helpers of the firewall, which are part of a device's kernel and are
# not in that of the test; and wpa_supplicant looks at ap0 once more when it is already gone.
HARMLESS = re.compile(r"Module nf_nat_\w+ not found|Could not read interface ap0 flags")


def nothing_wrong():
    """What the programs of the setup have written, and what they have made the others write."""
    expect("", run("systemctl", "--failed", "--no-legend", "--plain"), "units that have failed")
    journal = "journalctl", "-q", "-b", "-o", "cat", "-u", "thinksmart-*"
    wrong = run(*journal, "-u", "echoshow-*", "-u", "NetworkManager", "-u", "wpa_supplicant", "-p", "err").splitlines()
    wrong += [line for line in run(*journal).splitlines() if re.search(r"Traceback|Error|--help", line)]
    if wrong := [line for line in wrong if not HARMLESS.search(line)]:
        raise Failed("in the journal:\n" + "\n".join(wrong))
    written = run("journalctl", "-q", "-b", "-o", "json")
    expect([], [word for word in (HOME_PASSWORD, PASSWORD) if word in written], "passwords in the journal")


# --- the air ----------------------------------------------------------------------------------------------------------

def radios():
    if AP_HELPER.exists():
        # All of it but the command that only the driver of the chip knows: here iw makes the interface.
        program, start = AP_HELPER.read_text(encoding="utf-8").split('if __name__ == "__main__":')
        stand_in = FILES / AP_HELPER.name
        stand_in.write_text(program + '''def set_mode(on, mode):
    other = f"{int(address(CLIENT)[:2], 16) ^ 4:02x}{address(CLIENT)[2:]}"
    make = [CLIENT, "interface", "add", AP, "type", "__ap", "addr", other]
    subprocess.run(["iw", "dev", *(make if on else [AP, "del"])], check=True)


if __name__ == "__main__":''' + start, encoding="utf-8")
        stand_in.chmod(0o755)
        run("mount", "--bind", str(stand_in), str(AP_HELPER))
    Path("/run/NetworkManager/conf.d").mkdir(exist_ok=True)
    Path("/run/NetworkManager/conf.d/test.conf").write_text(
        "[device-test]\nmatch-device=interface-name:wlan1;interface-name:wlan2\nmanaged=0\n", encoding="ascii")
    run("nmcli", "general", "reload", "conf")
    run("insmod", str(FILES / "mac80211_hwsim.ko"), "radios=3", "channels=2")       # two channels at once, as the chip
    for space, interface in ("router", "wlan1"), ("phone", "wlan2"):
        phy = Path(f"/sys/class/net/{interface}/phy80211/name").read_text(encoding="ascii").strip()
        run("ip", "netns", "add", space)
        run("iw", "phy", phy, "set", "netns", "name", space)
        run("ip", "-n", space, "link", "set", interface, "up")
    run("ip", "-n", "router", "address", "add", f"{ROUTER}/24", "dev", "wlan1")


def threads_in(space, number=8):
    """Threads that see the network of the router or of the phone."""
    def enter():
        with open(f"/run/netns/{space}", encoding="ascii") as f:
            os.setns(f.fileno(), os.CLONE_NEWNET)
    return ThreadPoolExecutor(number, initializer=enter)


def start_in(space, *command):
    return subprocess.Popen(["ip", "netns", "exec", space, *command], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)


def run_in(space, *command):
    return run("ip", "netns", "exec", space, *command)


class Router:
    """A home: a network with a password, on another channel than the setup's, and addresses for who joins."""

    def __init__(self):
        run("dpkg-deb", "-x", str(FILES / "hostapd.deb"), str(FILES / "ap"))
        start_in("router", "dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null", "--port=0", "--interface=wlan1",
                 "--bind-interfaces", "--no-ping", f"--dhcp-leasefile={FILES}/leases",
                 f"--dhcp-range={ROUTER}0,{ROUTER}9,1h")
        self.threads = threads_in("router")
        self.radio = None
        self.on(HOME)

    def on(self, name, password=HOME_PASSWORD):
        keys = ("wpa_key_mgmt=WPA-PSK", f"wpa_passphrase={password}") if name == HOME else \
            ("wpa_key_mgmt=SAE", "ieee80211w=2", f"sae_password={password}")
        (FILES / "router.conf").write_text("\n".join((
            "interface=wlan1", "driver=nl80211", f"ssid={name}", "hw_mode=g", "channel=11", "ieee80211n=1",
            "wmm_enabled=1", "wpa=2", "rsn_pairwise=CCMP", *keys, "")), encoding="utf-8")
        self.radio = start_in("router", str(FILES / "ap/usr/sbin/hostapd"), str(FILES / "router.conf"))

    def off(self):
        self.radio.terminate()
        self.radio.wait()


def reaches(there, port):
    try:
        with socket.create_connection((there, port), 2):
            return True
    except OSError:
        return False


# --- GitHub -----------------------------------------------------------------------------------------------------------

class GitHub:
    """A stable release of the application, too large for any device, and a newer candidate, which only says that it has
    been here. Asked as the real one is: by name, over TLS."""

    def __init__(self):
        self.asked, self.answers = [], {}
        releases = [self.release("v1.1-rc1", "2026-12-20", self.bundle("v1.1-rc1")),
                    self.release("v1.0", "2026-12-10", b"", 10 ** 12)]
        where = f"/repos/m0s4ik/{APP}/releases"
        self.answers[where + "?per_page=30"] = json.dumps(releases).encode()
        self.answers[where + "/latest"] = json.dumps(releases[1]).encode()
        key, certificate = FILES / "github.key", FILES / "github.pem"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={GITHUB}",
            "-addext", f"subjectAltName=DNS:{GITHUB}", "-addext", "keyUsage=critical,digitalSignature,keyCertSign",
            "-keyout", str(key), "-out", str(certificate))
        name = run("openssl", "x509", "-noout", "-hash", "-in", str(certificate))
        shutil.copy(certificate, f"/etc/ssl/certs/{name}.0")
        with open("/etc/hosts", "a", encoding="ascii") as hosts:
            hosts.write(f"127.0.0.1\t{GITHUB}\n")
        github = self

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                github.asked.append(self.path)
                body = github.answers.get(self.path)
                self.send_response(404 if body is None else 200)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 443), Answer)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(certificate, key)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()

    def release(self, version, day, bundle, size=0):
        """As the API tells it."""
        name = f"{APP}-{version[1:]}-arm64.tar.gz"
        files = {name: bundle, "SHA256SUMS": f"{hashlib.sha256(bundle).hexdigest()}  {name}\n".encode()}
        self.answers |= {f"/{version}/{file}": body for file, body in files.items()}
        return {"tag_name": version, "draft": False, "prerelease": "-rc" in version, "published_at": f"{day}T10:00:00Z",
                "assets": [{"name": file, "size": size or len(body), "browser_download_url":
                            f"https://{GITHUB}/{version}/{file}"} for file, body in files.items()]}

    @staticmethod
    def bundle(version):
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as tar:
            for name, text in ("VERSION", version), ("install.sh", f"""#!/bin/sh -e
[ "$1" = --yes ]
echo "==> Installing"
install -D -m 0644 VERSION {APP_VERSION}
"""):
                file = tarfile.TarInfo(f"{APP}-{version[1:]}-arm64/{name}")
                file.size, file.mode = len(text), 0o755
                tar.addfile(file, io.BytesIO(text.encode()))
        return packed.getvalue()


# --- the phone --------------------------------------------------------------------------------------------------------

DHCP = """#!/bin/sh
[ "$1" = bound ] || exit 0
ip address replace $ip/$mask dev $interface
ip route replace default via $router
echo "=$ip/$mask $router $dns"
"""


class Phone:
    def __init__(self):
        self.threads = threads_in("phone")
        self.cookie = ""

    def join(self):
        """Finds the setup network by its name, joins it and asks for an address."""
        mac = Path("/sys/class/net/wlan0/address").read_text(encoding="ascii").strip()
        name = "echoshow-setup-" + mac.replace(":", "")[-6:]
        expect(name, state("ssid"), "name of the setup network")
        seen = run_in("phone", "iw", "dev", "wlan2", "scan", "freq", "2412", "2437")        # the two channels it uses
        block = next((b for b in seen.split("\nBSS ") if f"\tSSID: {name}\n" in b), "")
        if not block or "Privacy" in block or "RSN" in block:
            raise Failed(f"no open network {name}:\n{seen}")
        run_in("phone", "iw", "dev", "wlan2", "connect", "-w", name)
        script = FILES / "dhcp"
        script.write_text(DHCP, encoding="ascii")
        script.chmod(0o755)
        got = run_in("phone", str(FILES / "busybox"), "udhcpc", "-f", "-n", "-q", "-i", "wlan2", "-s", str(script))
        if not re.search(rf"^=10\.42\.0\.\d+/24 {re.escape(DEVICE)} {re.escape(DEVICE)}$", got, re.M):
            raise Failed(got)
        return name

    def ask(self, method, path, body=None, **headers):
        """-> (status, headers, body), asked by the phone; a body goes as JSON."""
        def work():
            connection = http.client.HTTPConnection(DEVICE, 80, timeout=10)
            try:
                connection.request(method, path, None if body is None else json.dumps(body).encode(), {
                    "Cookie": self.cookie, "Content-Type": "application/json",
                    **{name.replace("_", "-"): value for name, value in headers.items()}})
                answer = connection.getresponse()
                return answer.status, answer.headers, answer.read().decode(errors="replace")
            finally:
                connection.close()
        return self.threads.submit(work).result()

    def get(self, path="/api/state"):
        return json.loads(self.ask("GET", path)[2])

    def post(self, action, /, **body):
        """What the page does with a button -> (status, what went wrong)."""
        status, _, text = self.ask("POST", "/api/" + action, body)
        return status, json.loads(text).get("error", "")


def names(phone):
    """Every name is the device, so that a phone which looks for a way out finds the page and opens it by itself.
    Nothing else is answered: the router would know more of the home, and of the Internet."""
    def text_of_a_name():
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(5)
            s.sendto(bytes((0, 1, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0)) + b"\7captive\7example\0" + bytes((0, 16, 0, 1)),
                     (DEVICE, 53))
            return s.recv(512)[3] & 15
    expect(5, phone.threads.submit(text_of_a_name).result(), "a text (5: refused)")
    for name in "captive.example", "www.debian.org":
        found = run_in("phone", str(FILES / "busybox"), "nslookup", "-type=a", name, DEVICE)
        if f"Address: {DEVICE}\n" not in found + "\n":
            raise Failed(found)


def the_page(phone):
    for path, host in ("/", "captive.example"), ("/generate_204", "captive.example"), ("/generate_204", DEVICE):
        status, headers, _ = phone.ask("GET", path, Host=host)
        expect((302, PAGE), (status, headers["Location"]), host + path)
    status, _, page = phone.ask("GET", "/")
    expect(200, status, PAGE)
    if "<title>echoshow-setup</title>" not in page or "thinksmart" in page.lower():
        raise Failed("the page has the name of another device")


LOGIN = {"username": USER, "how": "password", "password": PASSWORD}
ACTIONS = {"scan": {}, "wifi": {"ssid": HOME, "psk": HOME_PASSWORD}, "keep": {}, "github": {"name": USER},
           "login": LOGIN, "back": {}, "finish": {}, "retry": {}, "skip": {}}


def nothing_without_the_code(phone):
    """For who has no cookie, and for who has made one up."""
    for phone.cookie in "", "tss=" + "0" * 32:
        told = phone.get()
        expect({"state": state(), "authenticated": False, "ssid": state("ssid")}, told, "what the page tells")
        expect([], phone.get("/api/timezones"), "/api/timezones")
        for action, body in ACTIONS.items():
            expect(403, phone.post(action, **body)[0], action)
    # and nothing for a page of somebody else, open on the same phone
    expect(403, phone.ask("POST", "/api/scan", {}, Host="captive.example")[0], "under another name")
    expect(415, phone.ask("POST", "/api/scan", {}, Content_Type="text/plain")[0], "not JSON")


def wrong_code():
    return f"{(int(state('code')) + 1) % 10 ** 6:06d}"


def the_code(phone):
    expect((403, "Wrong code."), phone.post("code", code=wrong_code()), "a wrong code")
    status, headers, _ = phone.ask("POST", "/api/code", {"code": state("code")})
    expect(200, status, "the code of state.json")
    phone.cookie = headers["Set-Cookie"].split(";")[0]
    told = phone.get()
    expect((True, "wifi"), (told["authenticated"], told["step"]), "after the code")
    mine = phone.cookie
    nothing_without_the_code(phone)                         # it is open for that phone only
    phone.cookie = mine


def five_wrong_codes(phone):
    """From somebody else: another code, and none is taken for half a minute. The phone that is in stays in."""
    first, mine, phone.cookie = state("code"), phone.cookie, ""
    for _ in range(5):
        expect(403, phone.post("code", code=wrong_code())[0], "a wrong code")
    if state("code") == first:
        raise Failed("it is still the same")
    status, why = phone.post("code", code=state("code"))
    phone.cookie = mine
    if status != 403 or not why.startswith("Too many wrong codes."):
        raise Failed(f"the new one, at once: {status} {why}")
    expect(True, phone.get()["authenticated"], "the phone that is in")


def networks(phone):
    told = wait("the search", 60, lambda: (now := phone.get()["wifi"]) and not now["scanning"] and now)
    expect([HOME], [n["ssid"] for n in told["networks"]], "networks")


def join_home(phone, name, password):
    """-> what the page says in the end, and after how long; the page answers all the time."""
    expect((200, ""), phone.post("wifi", ssid=name, psk=password), "connect")
    start, longest, now = time.monotonic(), 0.0, {}
    while not now or now["wifi"]["state"] == "trying":
        if time.monotonic() - start > 100:
            raise Failed("no end")
        time.sleep(0.2)
        asked = time.monotonic()
        now = phone.get()
        longest = max(longest, time.monotonic() - asked)
    if longest > 5:
        raise Failed(f"no answer for {longest:.1f} s")
    return now, f"{time.monotonic() - start:.0f} s"


def wrong_password(phone):
    now, seconds = join_home(phone, HOME, HOME_PASSWORD + "?")
    if now["wifi"]["state"] != "error" or "password" not in now["wifi"]["error"]:
        raise Failed(str(now["wifi"]))
    return seconds


def right_password(phone, name=HOME):
    now, seconds = join_home(phone, name, HOME_PASSWORD)
    expect(("ok", "", "login", address()["inet"]),
           (now["wifi"]["state"], now["wifi"]["error"], now["step"], now["address"]), "after the password")
    saved = Path(f"/etc/NetworkManager/system-connections/{name}.nmconnection").stat()
    expect((0o600, 0), (stat.S_IMODE(saved.st_mode), saved.st_uid), "mode and owner of the profile")
    return seconds


def login_and_name(phone):
    """The last steps. What is chosen here has to be there after the restart too: in-guest.sh looks."""
    expect(400, phone.post("login", skip=True)[0], "going on without a login")
    expect((200, ""), phone.post("login", **LOGIN), "login")
    expect([(APP, True)], [(app["id"], app["ticked"]) for app in phone.get()["apps"]], "its box, at the installation")
    expect({ZONE, OLD_ZONE}, {ZONE, OLD_ZONE} & set(phone.get("/api/timezones")), "in the list of time zones")
    wait("in-guest.sh, which wants the first name", 60, IDENTITY.exists)
    expect((200, ""), phone.post("finish", hostname=NAME, timezone=ZONE, apps=[]), "finish")
    end = time.monotonic() + 60
    while UNFINISHED.exists():                              # without a pause: the rest of the steps writes the disk too
        if time.monotonic() > end:
            raise Failed("the note that nobody can log in stays")
    on_disk()                                               # the power can go now, and the setup would not open again
    told = wait("the last step", 60, lambda: (now := phone.get())["state"] in ("ready", "failed") and now)
    expect("ready", told["state"], str(told["checklist"]))
    saved = Path("/etc/hostname").read_text(encoding="ascii").strip()
    expect((NAME, NAME, f"/usr/share/zoneinfo/{ZONE}"),
           (socket.gethostname(), saved, os.path.realpath("/etc/localtime")), "name and time zone")
    who = run("sh", "-c", "cat /etc/machine-id /etc/hostname /etc/ssh/ssh_host_ed25519_key.pub | sha256sum")
    IDENTITY.write_text(who + "\n", encoding="ascii")


def on_disk():
    """Now somebody unplugs the device to put it in its place: a file that is still in memory would be empty then."""
    for path in (f"/etc/NetworkManager/system-connections/{HOME}.nmconnection", f"/etc/sudoers.d/010_{USER}-nopasswd",
                 "/etc/ssh/sshd_config.d/10-thinksmart-setup.conf"):
        if "delalloc" in (extents := run("filefrag", "-v", path)):
            raise Failed(extents)


def nothing_else(phone, router):
    """The phone and the home are both one step from the device, and it does not take the one to the other."""
    home = address()["inet"]
    run("ip", "-n", "router", "route", "replace", DEVICE, "via", home)
    # NetworkManager translates the addresses of a network that is shared, and before Linux 4.18 the answers find their
    # way back only if this chain is there too: without it the phone would get nowhere even with the way wide open.
    run("nft", "add table ip answers; add chain ip answers back { type nat hook prerouting priority -100; }")
    with router.threads.submit(socket.create_server, (ROUTER, 8080)).result():
        forwarding = Path("/proc/sys/net/ipv4/ip_forward").read_text(encoding="ascii").strip()
        expect(("1", True, True), (forwarding, reaches(ROUTER, 8080), reaches(home, 22)),
               "what is there to reach: forwarding, a server of the home, ssh")
        tries = {(who, there, port): who.threads.submit(reaches, there, port) for who, there, port in (
            (phone, DEVICE, 80), (phone, DEVICE, 22), (phone, home, 22), (phone, home, 80), (phone, ROUTER, 8080),
            (router, home, 80), (router, home, 22), (router, DEVICE, 80), (router, DEVICE, 53))}
        got = [(type(who).__name__, there, port) for (who, there, port), done in tries.items() if done.result()]
    run("nft", "delete", "table", "ip", "answers")
    expect([("Phone", DEVICE, 80)], got, "reached")


def logins(router):
    """With the password, over ssh, from the network of the home."""
    askpass, device = FILES / "askpass", address()["inet6"] + "%wlan1"
    askpass.write_text(f"#!/bin/sh\necho '{PASSWORD}'\n", encoding="ascii")
    askpass.chmod(0o755)

    def ssh(user):
        options = ("StrictHostKeyChecking=no", "UserKnownHostsFile=/dev/null", "LogLevel=ERROR",
                   "PubkeyAuthentication=no", "NumberOfPasswordPrompts=1")
        return run("ssh", *(f"-o{option}" for option in options), f"{user}@{device}", "sudo -n id -un", check=False,
                   env=dict(os.environ, SSH_ASKPASS=str(askpass), SSH_ASKPASS_REQUIRE="force"))

    before = Path("/etc/shadow").read_text(encoding="ascii").split(":")[1]          # root is the first line
    run("chpasswd", input=f"root:{PASSWORD}\n")
    try:
        user, root = router.threads.submit(ssh, USER), router.threads.submit(ssh, "root")
        expect("root", user.result(), f"sudo of {USER}")
        if "Permission denied" not in root.result():
            raise Failed(f"root, with its password: {root.result()}")
    finally:
        run("usermod", "-p", before, "root")


# --- after a restart --------------------------------------------------------------------------------------------------

def not_opened():
    expect(("exec-condition", ""), (run("systemctl", "show", "-P", "Result", "thinksmart-setup-boot"),
                                    run("systemctl", "show", "-P", "InvocationID", "thinksmart-setup")), "at the start")
    expect("active", run("systemctl", "is-active", "thinksmart-setup-watch.timer", check=False), "what opens it later")


def by_hand():
    """The device stays on its network, and the setup has an end. The addresses that a stranger has taken are free."""
    end = int(time.time()) + 3600
    Path("/var/lib/NetworkManager/dnsmasq-ap0.leases").write_text("".join(
        f"{end} 02:aa:00:00:00:{n:02x} 10.42.0.{n} * *\n" for n in range(10, 255)), encoding="ascii")
    before = address()["inet"]
    run("systemctl", "start", "thinksmart-setup")
    seconds = is_open()
    wifi(True)
    expect((before, HOME, before), (address()["inet"], state("network"), state("network_address")), "its network")
    left = state("closes_at") - time.time()
    if not 14 * 60 < left <= 15 * 60:
        raise Failed(f"it closes in {left:.0f} s")
    return seconds


def another_home(phone, router):
    """The network that is there can stay; but then not."""
    phone.join()
    the_code(phone)
    again_waits()
    for action in "keep", "back":
        expect((200, ""), phone.post(action), action)
    router.off()
    router.on(NEW_HOME)
    return right_password(phone, NEW_HOME)


def offered(phone):
    """What the page has to say about the application. The device is in use: its box does not start ticked."""
    expect((200, ""), phone.post("login", skip=True), "going on without a login")
    told = wait("the releases", 60, lambda: "prerelease" in (app := phone.get()["apps"][0]) and app)
    expect((APP, False, False), (told["id"], told["installed"], told["ticked"]), "the application")
    expect(("v1.0", "v1.1-rc1"), (told["version"], told["prerelease"]["version"]), "the stable one, the candidate")
    status, headers, _ = phone.ask("GET", f"/icons/{APP}")
    expect((200, "image/jpeg"), (status, headers["Content-Type"]), "its picture")
    expect((200, ""), phone.post("back"), "back")


def login_and_candidate(phone, github):
    """The login could stay too; but it is made again, as after a start in which the power went right in the middle: of
    it there is the account, without a home and without sudo. And the application, with the box under "advanced"."""
    home, key = Path(f"/home/{USER}"), FILES / "key"
    shutil.rmtree(home)
    Path(f"/etc/sudoers.d/010_{USER}-nopasswd").unlink()
    run("usermod", "-p", "!", USER)                         # as useradd leaves it: the password comes last
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key))
    key = key.with_suffix(".pub").read_text(encoding="ascii").strip()
    for action, body in ("login", {"username": USER, "how": "key", "ssh_key": key}), \
            ("finish", {"apps": [APP], "prerelease": True}):
        expect((200, ""), phone.post(action, **body), action)
    wait("the last step", 60, lambda: state() in ("ready", "failed"))
    expect("ready", state(), str(state("checklist")))
    expect("root", run("runuser", "-u", USER, "--", "sudo", "-n", "id", "-un"), f"sudo of {USER}")
    keys = home / ".ssh/authorized_keys"
    expect((USER, USER, key), (home.owner(), keys.owner(), keys.read_text(encoding="ascii").strip()), "home and key")
    expect("v1.1-rc1", APP_VERSION.read_text(encoding="ascii"), "installed")
    expect(f"{APP} 1.1-rc1", state("checklist")[-1]["text"], "on the screen")
    expect([], [path for path in github.asked if path.startswith("/v1.0/")], "asked for of the stable release")


def no_room(github):
    """By hand, the stable release: it says so before the download, and what is installed stays."""
    said = run("thinksmart-app-install", "install", APP, check=False)
    if "not enough space: " not in said or any(path.startswith("/v1.0/") for path in github.asked):
        raise Failed(said)
    expect("v1.1-rc1", APP_VERSION.read_text(encoding="ascii"), "installed")
    return said.splitlines()[-1].partition("space: ")[2]


def rules_loaded_again(phone):
    """As the installer of an application may do, or an update of the firewall's package, which stops it first: the
    setup's own rules are gone until it notices, the others never."""
    run("systemctl", "stop", "nftables")
    expect(True, "policy drop" in run("nft", "list", "chain", "inet", "filter", "input"), "the firewall, stopped")
    run("systemctl", "start", "nftables")
    if "dport" in run("nft", "list", "chain", "inet", "filter", "setup"):
        raise Failed("the setup has noticed already: too late to try")
    expect(False, phone.threads.submit(reaches, DEVICE, 22).result(), "ssh, from the phone")


def killed(router):
    router.off()                                            # already now: it takes NetworkManager 15 s to believe it
    run("systemctl", "kill", "-s", "KILL", "thinksmart-setup")
    is_closed()
    run("systemctl", "stop", "thinksmart-setup")            # or it starts again, ten seconds after


def network_away():
    """thinksmart-setup-watch counts its checks, one a minute: here one after the other."""
    run("systemctl", "stop", "thinksmart-setup-watch.timer")
    run("nmcli", "device", "set", "eth0", "managed", "no")  # the way in of the test is a network too; it still works
    wifi(False)
    for minute in range(11):
        expect("inactive", run("systemctl", "is-active", "thinksmart-setup", check=False), f"after {minute} minutes")
        run("systemctl", "reset-failed", "thinksmart-setup-watch", check=False)     # or five in a row are too many
        run("systemctl", "start", "thinksmart-setup-watch")
    run("systemctl", "start", "thinksmart-setup-watch.timer")
    said = run("journalctl", "-q", "-b", "-o", "cat", "-u", "thinksmart-setup-watch")
    expect("no network for 10 minutes with a saved Wi-Fi network: starting the Wi-Fi setup", said, "in the journal")
    is_open()


def long_requests(phone):
    """From a stranger, as many and as long as the page takes them. It may have to start again; the device goes on."""
    words = b"GET / HTTP/1.0\r\n" + (b"X: " + b"a" * 65000 + b"\r\n") * 98
    group = Path("/sys/fs/cgroup" + run("systemctl", "show", "-P", "ControlGroup", "thinksmart-setup"))

    def taken():
        try:
            return sum(int((group / name).read_text(encoding="ascii"))
                       for name in ("memory.current", "memory.swap.current"))
        except OSError:                                     # it is starting again
            return 0

    def ask(_):
        try:
            with socket.create_connection((DEVICE, 80), 5) as page:
                page.sendall(words)
                time.sleep(2)                               # all of them are there together
                page.sendall(b"\r\n")
                page.recv(1)
        except OSError:
            pass
    phone.join()
    most = 0
    with threads_in("phone", 32) as strangers:
        asked = [strangers.submit(ask, n) for n in range(128)]
        while not all(one.done() for one in asked):
            most = max(most, taken())
            time.sleep(0.05)
    if most > 170 << 20:
        raise Failed(f"the page has taken {most >> 20} MB")

    def back():
        for way_in in lambda: None, phone.join:             # the network is new only if the setup has started again
            try:
                is_open()
                way_in()
                return phone.ask("GET", "/")[0] == 200
            except (Failed, OSError, http.client.HTTPException):
                pass
        return False                                        # it takes ten seconds to start again
    wait("the page, for a phone", 60, back)
    return f"{most >> 20} MB"


def again_waits():
    """The phone is about to try a network: echoshow-wifi-again stays out of the way."""
    run("systemctl", "start", "echoshow-wifi-again")
    expect("exec-condition", run("systemctl", "show", "-P", "Result", "echoshow-wifi-again"), "echoshow-wifi-again")


def search():
    run("nmcli", "device", "wifi", "rescan", "ifname", "wlan0", check=False)        # or up to two minutes later


def refused(router):
    """The router is back, and the first handshake goes wrong: NetworkManager leaves that network alone from then on,
    and the setup closes only when the device is on it: echoshow-wifi-again, every two minutes, takes it there."""
    def refusals():
        search()
        return run("journalctl", "-q", "-b", "-o", "cat", "-u", "NetworkManager").count("asking for new key")
    before = refusals()
    router.on(HOME, "not the same password")
    wait("a handshake that goes wrong", 60, lambda: refusals() > before)
    router.off()
    router.on(HOME)

    def again():
        search()
        run("systemctl", "start", "echoshow-wifi-again")
        return run("nmcli", "-g", "GENERAL.STATE", "device", "show", "wlan0").startswith("100 ")
    wait("wlan0 on its network", 60, again)
    is_closed()


def back_already():
    """The network has come back while thinksmart-setup-watch was opening the setup."""
    run("systemctl", "reset-failed", "thinksmart-setup", check=False)       # or five starts in ten minutes are too many
    Path("/run/thinksmart-setup-opened").touch()
    run("systemctl", "start", "thinksmart-setup")
    is_open()
    is_closed()


def by_itself(router):
    """NetworkManager takes up a network by itself, although it is WPA3 only."""
    router.off()
    router.on(NEW_HOME)
    time.sleep(1)
    search()
    wait(f"wlan0 on {NEW_HOME}", 60, lambda: run(
        "nmcli", "-g", "GENERAL.STATE,GENERAL.CONNECTION", "device", "show", "wlan0") == f"100 (connected)\n{NEW_HOME}")


def main(boot):
    if boot == "second":
        check("closed at a start with a saved network", not_opened)
    else:
        run("usermod", "-p", "!", "root")                   # nobody can log in, also when the image has a password
    radios()
    router, phone = Router(), Phone()
    if boot == "first":
        check("open by itself, without any network", is_open)
        check("a phone finds its network, joins and gets an address", phone.join)
        check("every name is the device", names, phone)
        check("every address leads to the page, which has the name of this device", the_page, phone)
        check("without the code it tells nothing and does nothing", nothing_without_the_code, phone)
        check("the code opens it", the_code, phone)
        check("five wrong codes, and there is another one", five_wrong_codes, phone)
        check("the networks around, without its own", networks, phone)
        check("a wrong password, and the page is there meanwhile", wrong_password, phone)
        check("the right one, saved", right_password, phone)
        check("login, name, time zone", login_and_name, phone)
        check("all of it is on the disk when the page says ready", on_disk)
        check("the phone reaches the page and nothing else, the home not even that", nothing_else, phone, router)
        check("the user logs in with the password and has sudo, root does not log in", logins, router)
        run("systemctl", "stop", "thinksmart-setup")
        check("closed, nothing left", is_closed)
    else:
        check("the saved network is joined", wifi, True)
        github = GitHub()
        check("opened by hand, and the device stays on its network", by_hand)
        check("another network in its place, WPA3 only", another_home, phone, router)
        check("it offers the application, the stable release and a newer candidate", offered, phone)
        check("another login, and the candidate installed", login_and_candidate, phone, github)
        check("no room for the application, and no download", no_room, github)
        check("the firewall loaded again, and the phone reaches no more than before", rules_loaded_again, phone)
        check("killed, nothing left", killed, router)
        check("open by itself after ten minutes without the network", network_away)
        check("long requests of a stranger do not take the memory", long_requests, phone)
        check("closed by itself when the network is back, also after a handshake gone wrong", refused, router)
        check("and when it was back before the setup had opened", back_already)
        check("a network that is WPA3 only is joined by itself", by_itself, router)
    check("nothing failed, no error in the journal", nothing_wrong)


if __name__ == "__main__":
    main(sys.argv[1])
    sys.exit(failed)
