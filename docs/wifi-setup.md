# Setup from a phone

A device without a Wi-Fi network opens one of its own, with a page that asks for the network to join, for somebody who
can log in, and for a name and a time zone; and offers Alfred, the application. So one image is good for everybody, and
holds nothing of a person.

<table>
<tr>
<td><img src="images/setup-waiting.png" alt="The screen at the first start: join the Wi-Fi of the setup, open the page or scan the code, enter the code"></td>
<td><img src="images/setup-wifi.png" alt="The page was opened: the list of what is left, the Wi-Fi first"></td>
</tr>
<tr>
<td><img src="images/setup-finish-installing.png" alt="Network, login, name and time zone are done; the application is being installed"></td>
<td><img src="images/setup-ready.png" alt="Ready: how to log in with ssh"></td>
</tr>
</table>

> **State**: tried from beginning to end in QEMU, with simulated radios for the device, a router and a phone
> ([tests/in-guest-setup.py](../tests/in-guest-setup.py)). On the device: the network it opens, the code on the screen,
> opening by itself when the Wi-Fi goes away and closing when it is back. With v0.1-rc2 also from a real phone, at the
> first start: network, login, name and time zone, and home-companion 0.6.0-rc3 installed from the page, in some four
> minutes, and started. What v0.1 corrects was not on the device before the release: the screen said "Nobody is on
> the setup network" with the phone on it, its letters changed size, and the installation stood still at one percentage.
>
> **Known**: when the application has been installed the setup network goes away for two or three seconds, and comes back.

## When it opens and closes

- **At the start**, when no Wi-Fi network is saved: an image made without `WIFI_SSID`. Also when an earlier setup was
  cut short before anybody could log in.
- **By itself, after ten minutes without any network**, when there is a saved one: another router, another house. It
  closes when that network is back, if nobody has entered the code; if not, after fifteen minutes, and ten minutes
  later it opens again, as long as the network is away. Wi-Fi switched off with `nmcli radio wifi off` is left off, and
  the USB cable of a computer is not a network.
- **By hand**: `sudo systemctl start thinksmart-setup`. The device stays on its network meanwhile.

It closes a minute after the last step, with `sudo systemctl stop thinksmart-setup`, or after fifteen minutes in which
nothing is done, if a network is saved and somebody can log in. If not it stays open: nobody could reach the device.

## What you do

1. With the phone, join the open network `echoshow-setup-xxxxxx`. Most phones then open the page by themselves; it is
   <http://10.42.0.1/>.
2. Enter the six digits on the device's screen ([screen.md](screen.md)). Who is already logged in finds them with
   `sudo thinksmart-setup status`.
3. Choose your network and type its password. It is tried at once, and saved when it works.
4. Choose a user name, and how that user logs in: a password, the SSH keys of a GitHub account, or a key pasted there.
   When somebody can log in already, this can be left as it is.
5. Leave [Alfred](#the-application-it-offers) ticked, or untick it. Under "advanced" you can ask for a release candidate
   of it, and under "details" change the name of the device and the time zone. At the end the page shows the `ssh` line.

## What it changes

| | |
|---|---|
| Network | a file in `/etc/NetworkManager/system-connections/`, for root only. It replaces the one of a network with the same name; the others stay |
| User | an account with `sudo` that asks for no password: `/etc/sudoers.d/010_USER-nopasswd` |
| Its password | **ssh then takes passwords**, of every user but root: `/etc/ssh/sshd_config.d/10-thinksmart-setup.conf`. Delete it, then `sudo systemctl reload ssh`, to go back to keys only |
| Its keys | `~/.ssh/authorized_keys` |
| Name, time zone | `/etc/hostname`, `/etc/hosts`, `/etc/localtime` |
| The application, if ticked | what its installer does: for home-companion [its own page](https://github.com/m0s4ik/home-companion) says it |

After it has closed no port of it is open, and a timer looks once a minute whether the device still has a network.
NetworkManager leaves the forwarding of the kernel on until the next start; the firewall lets nothing through.

## What is open meanwhile, and to whom

- **The setup network has no password and the page no encryption.** Somebody near enough who listens in those minutes
  can read what the phone sends, the password of your Wi-Fi too, and send the same in its place, up to a user of their
  own: look at the name the page shows at the end. If that is too much, put the network in `image/config.env`,
  and `OFFLINE_MINUTES=0` in the [settings](#settings): with a saved network it opens too, after ten minutes without it.
- Who joins it reaches the page, and DHCP and DNS, where every name is the device. Not ssh, nor your network.
- Without the digits the page tells nothing and does nothing. After five wrong ones there are new ones, and for half a
  minute none is taken. So somebody near can keep you out; to get in takes luck, one chance in a hundred for a day of
  tries without a pause. If the device is to stay on for weeks without its network, set `OFFLINE_MINUTES=0`.
- From your network the page does not answer; ssh does, as always.
- The digits are in `/run/thinksmart-setup/state.json`, for the program that shows them. Every program on the device can
  read them there.

## Settings

In `/etc/default/thinksmart-setup`: `FALLBACK_MINUTES`, the fifteen above; `OFFLINE_MINUTES`, the ten, or 0 for never;
`APPS_TICKED`, below. So that it does not open at the start either: `sudo systemctl disable thinksmart-setup-boot`.

## Where it comes from

From [thinksmart-view-debian](https://github.com/m0s4ik/thinksmart-view-debian), our system for another device: the
build downloads it, with the description of the application, at the version in [upstream.lock](../upstream.lock), and
programs and services keep the names they have there.
[Its own page](https://github.com/m0s4ik/thinksmart-view-debian/blob/v0.6/docs/wifi-setup.md) says how it works
inside, and what `state.json` holds. Our changes are in [image/patches/setup](../image/patches/setup), each with its
reason: the names, the access point, which the driver of this chip makes with a command of its own, the USB port, and the
room on a small disk.

## The application it offers

The page offers **Alfred** ([home-companion](https://github.com/m0s4ik/home-companion)), a voice assistant and smart
display for Home Assistant, as it does on the ThinkSmart View. The box starts ticked; untick it for the system alone,
which needs no application. On a device that has a saved network and a login already, it does not start ticked. It is
installed in the last step, with its progress on the page and on the screen, and has the screen when the setup closes.

- **It is the latest stable release.** With the box under "advanced" it is the newest release candidate, a version still
  being tested, if that is newer than the stable release; if not, the stable one. The page says which version, and how
  large, when GitHub answers.
- **It must know this device.** home-companion does from 0.6.0, and its candidates from 0.6.0-rc3. While only a
  candidate of 0.6.0 is out, tick "also offer release candidates" under "advanced": the stable release before it, 0.5.0,
  is for the ThinkSmart View alone, and here its installer stops before it changes anything ("mesa-freedreno is not
  installed"). After a failure "change it" goes back to the boxes, and "finish without it" ends the setup. The page asks
  GitHub at that moment, so nothing in the image changes when 0.6.0 is out.
- **It wants room**: seven times its download, which is some 950 MB. The device looks before it downloads, and says
  how much is free if that is not enough.

If it fails the reason is on the page, with "retry", "finish without it" and "change it". Later, and without the page:

```sh
sudo thinksmart-app-install install home-companion                  # the latest stable release
sudo thinksmart-app-install install home-companion --prerelease     # a newer candidate, if there is one
```

What its installer has written is in `/var/log/thinksmart-app-install-home-companion.log`.

### Another one

An application is a file of root, `/etc/thinksmart-setup/apps.d/ID.json`, and more than one can be there:

```json
{
  "name": "Example",
  "description": "What it is, in one line.",
  "url": "https://example.org",
  "repo": "example/example-app",
  "asset": "example-app-*-arm64.tar.gz",
  "sums": "SHA256SUMS",
  "run": ["./install.sh", "--yes"],
  "installed": "/opt/example-app/VERSION"
}
```

The device takes the release of `repo` from GitHub, checks the file named like `asset` with the checksums in `sums`, from
the same release, unpacks it, which must give one folder, and runs `run` in there **as root**: offer only what you would
install yourself. `installed` is a file that is there when the application is. The boxes of the IDs in `APPS_TICKED`
start ticked; the one under "advanced" is for all of them. Delete a file, and the page does not offer that application.
