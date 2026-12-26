# The screen

As long as no application uses it, the screen belongs to `echoshow-screen.service`. An application takes it by opening
`/dev/fb0` for writing, and the service has it back when nobody has that file open any more. Only the setup from a phone
covers an application, for as long as it is open. Tried on the device, and at every build with a simulated framebuffer
([tests/in-guest-screen.py](../tests/in-guest-screen.py)).

## What it shows

**The setup from a phone**, while it is open: the Wi-Fi network to join, by name and as a QR code, the address of its
page, and the **six digits** the page asks for, which are shown nowhere else. Then how far it has got, and at the end
the `ssh` command. The letters are as large as it all fits; while a setup goes on they only get smaller, or they would
change with every line of what is being installed ([tests/test_screen.py](../tests/test_screen.py)).

**The status**, the rest of the time: the host name, the Wi-Fi network or the cable, the address, how to log in, the
version of the image. It follows the network by itself. When something is missing it says what to do: how long until the
setup opens by itself, or the command that opens it.

Letters that the font does not have, Chinese for one, are shown as `?`.

## The light

The screen is bright when the service starts, and stays so until five minutes have passed without a touch or a change of
what it shows. Then the status goes dark, and the setup goes down to a faint light, because somebody may still have to
read its code. A touch anywhere makes the screen bright again.

A screen that is dark or faint does not light up because something has changed: at night a router that is switched off
would light the room, and the setup that opens for it would do it again. Only a touch does, or somebody who goes on with
the setup on its page.

| `/etc/default/echoshow-screen` | | |
|---|---|---|
| `BRIGHTNESS` | 110 | the backlight, 0 to 255 |
| `OFF_AFTER_MINUTES` | 5 | 0 = always bright |
| `DIM_BRIGHTNESS` | 10 | the faint light of the setup |

After a change: `systemctl restart echoshow-screen`.

## For an application

- **Keep `/dev/fb0` open**, or mapped in memory, as long as the screen is yours. From half a second after you open it
  nothing else is drawn, and all that is left of the service in memory is a shell that waits for you to finish.
  `journalctl -u echoshow-screen` says which program has the screen.
- **The backlight is yours too**, and may be at 0 when you come: set it. The service does not touch it until you have
  gone.
- The panel is upright: draw 960×480, turn it clockwise by 90 degrees, and write it to the page that is in sight when you
  open the framebuffer (`yoffset`), four bytes for each point: blue, green, red, and one that is not used. Read which
  page it is once, at the start: later the one in sight may be the setup's, which is also why you should not close the
  framebuffer and open it again. Never blank it ([hardware.md](hardware.md)).
- The touches, input `goodix-ts`, are all yours, except while the setup covers you.
- **The setup may open while you have the screen, and covers you**: with no network for ten minutes, the code on the
  screen is the only way in. You need to do nothing. The setup is drawn on another page of the framebuffer, which is
  then the one in sight, while you go on drawing on yours; it has the light and the touches for itself. When it closes
  your page is in sight again, with the last light you asked for.
- That works for an application that keeps the framebuffer open and never changes page (`FBIOPAN_DISPLAY`). Any other has
  to show the setup itself: all there is to show is in `/run/thinksmart-setup/state.json`, which exists as long as the
  setup runs; its fields are in the
  [page of the sister project](https://github.com/m0s4ik/thinksmart-view-debian/blob/v0.6-rc1/docs/wifi-setup.md#state-file-for-applications).

To have no service on the screen at all: `systemctl disable --now echoshow-screen`. Then nobody sees the code of the
setup, and the setup cannot be used, unless an application shows it. And the application has to call `FBIOPAN_DISPLAY`
once after every start of the device, or its red and blue are exchanged ([hardware.md](hardware.md#screen-and-touch)).

## Changing what it draws

`echoshow-screen render --list` names some thirty examples with invented data, long names and errors among them;
`echoshow-screen render --state NAME` draws one into `NAME.png`. No device is needed: on any Debian the packages are
`python3-pil`, `fonts-dejavu-mono` and `qrencode`.
