# Echo Show 5, 1st generation (`checkers`)

What is inside, how Linux sees it, and what bites. Most of it was found out by others, first of all by
[TECHO5](https://github.com/HuskerMinion/techo5) ([CREDITS.md](../CREDITS.md)); the rest we read in the kernel's source
and on a device running their system. The last column says what **this** system does with it today.

| Part | How Linux sees it | Here |
|---|---|---|
| MediaTek MT8163, 4 Cortex-A53, 1 GB of memory, 8 GB eMMC | 4.9.337, arm64 | works: ready 8 to 10 s after the kernel starts |
| Wi-Fi, MT7668 over SDIO | `wlan0`, module `mt76x8_wlan` | works at 2.4 and 5 GHz, also as the access point of the setup |
| USB, device side only | serial port `ttyGS0` and network `usb0` | works |
| Watchdog | `/dev/watchdog0`, 31 s at most | works: a system that hangs as a whole restarts by itself |
| Clock | `rtc0`; loses the date with the power | set from the network |
| Speaker, RT5616 and an amplifier | `hw:0,23`, ALSA name `speaker` | works |
| Two microphones, TLV320AIC3101 through an FPGA | `hw:0,22`, ALSA name `microphones` | work |
| Screen, 960×480 | `/dev/fb0`, 480×960, 32 bits | works: [the setup and the status](screen.md), or an application |
| Backlight | `/sys/class/leds/lcd-backlight/brightness`, 0 to 255 | works |
| Touch, Goodix | input `goodix-ts` | works |
| Buttons | input `gpio-keys` (volume), `gating` (mute) | work: [what the mute button does](#buttons) |
| Light sensor, JSA1214 | input `m_alsps_input` | to do |
| Bluetooth, same MT7668 | `/dev/stpbt`, module `mt76x8_bt` | built, not loaded |
| Camera | | not planned |

## Wi-Fi

- **The firmware is the device's own.** Five files and `wifi.cfg`, from its partition `system`, copied at the first start
  by `echoshow-firmware.service`. One line of `wifi.cfg` changes: with Wi-Fi Direct on, the frames of the Apple devices
  nearby have stopped the kernel. `gt9xx_fw.bin`, which may be next to them, is left there: with it the kernel writes the
  touch controller again.
- **Do not choose the access point** (`bssid=`): TECHO5 saw the join fail. Neither the driver nor its firmware moves from
  one access point to another by itself.
- **Now and then the chip does not answer at the start**, and there is no `wlan0`: 5 times in some 260 for TECHO5. Only a
  restart brings it back, so a minute after the start `echoshow-wifi-card.timer` looks, and restarts the device: twice in a
  row at most. Whoever is at work on it over USB in that minute sees it go.
- **While it looks for networks**, about three seconds, the driver loses half of what arrives. Where a network has
  several access points NetworkManager does that every five minutes; here it is once an hour, or every five minutes for
  the first hour when the signal is weak at the start (`/etc/NetworkManager/dispatcher.d/50-echoshow-scan`).
- **A handshake cut short**, by a weak signal or a router that is still starting, is a wrong password for NetworkManager,
  which then leaves that network alone. `echoshow-wifi-again.timer` tries the last one used again, every two minutes, as
  long as there is no network, and nobody has entered the code of the setup from a phone. So to keep the Wi-Fi off use
  `nmcli radio wifi off`: a `connection down` is undone.
- **wpa_supplicant 2.11** and the driver as published disagree in the handshake, and the network answers as to a wrong
  password. The driver here has the correction Michał Szczepaniak has proposed to amazon-oss, not tried by us on the chip
  yet; Debian's 2.10 does not trigger it. The one in the backports is kept out (`/etc/apt/preferences.d/echoshow`).
- **WPA3**: the driver says it can, and where a network offers both NetworkManager takes WPA3, with no way back to WPA2.
  Tried in QEMU with simulated radios, not on this chip yet. It needs the password itself: the 64 digits some systems
  store in its place are good for WPA2 only. When the network of `config.env` is WPA3 only it is joined late, by
  `echoshow-wifi-again.timer`, because the profile made from there asks for WPA2; so is one that hides its name, which
  wants `hidden=true` under `[wifi]`. The [setup from a phone](wifi-setup.md) saves both as they are.
- **The channels** of your country come from the kernel, which has the rules of wireless-regdb inside; `iw reg get` shows
  them. Without a country, those allowed everywhere.
- The address is the factory one, from `/proc/idme/mac_addr`.
- Do not unload `mt76x8_wlan` or `mt76x8_bt`: restart instead.

## USB

The port is a device, of the computer at the other end of the cable: a serial port with a login (`ROOT_PASSWORD`) and a
network card, for when there is no Wi-Fi.

- On the serial port press Enter first: what was written before the computer opened it is lost.
- The network has addresses of its own on both ends (link-local), no gateway and no DNS: it does not take the place of the
  computer's, and the device answers there too as `echoshow-xxxxxx.local`. A Mac gives itself such an address.
  NetworkManager on Linux asks for one, nobody gives it, and nothing answers. Tell it once, with the name that `ip link`
  shows for the card: it begins with `enx06`, and stays the same.

  ```sh
  nmcli connection add type ethernet con-name echoshow ifname enx06... ipv4.method link-local ipv6.method link-local
  ```
- On Linux the serial port is `/dev/ttyACM0`, for who is in the group `dialout`. ModemManager, where there is one, keeps it
  busy for the first half a minute.
- With a computer connected, a program on the device that sends multicast without choosing an interface sends it down the
  cable, not over Wi-Fi.

## Bluetooth

One chip with the Wi-Fi, and it must start after it, or Wi-Fi stops transmitting: `mt76x8_bt` is on the list of the
modules udev does not load. It gives a character device with raw HCI packets, not an adapter: a small program has to
join it to `/dev/vhci`. To do.

## Sound

One card. **Reading all of its controls in a row can stop the kernel**: no `alsamixer`, no `amixer contents`, no
`alsactl store`. Debian does it by itself at every start and at every shutdown: here its udev rule is replaced by an empty
one, and its services `alsa-restore` and `alsa-state` are masked. One control at a time is fine.

**Use the names** `speaker` and `microphones` (`/etc/asound.conf`), or nothing: they are the default. They take any
rate, format and number of channels. A sound server (PulseAudio, PipeWire) looks for the card by itself, and tries
`hw:0,0`: that is not the speaker, and the kernel refuses to open it, so the server starts without an output. It has to
be told the name `speaker`; not tried here.

**None of the devices can be mapped in memory** (`mmap`). With the drivers as published most of them can, and a program
that does it reads and writes the first page of the memory, whoever is using it: a sound server left to itself did, in
QEMU, over a piece of a library ([kernel.md](kernel.md)).

A program that takes the devices as they are finds them so:

- **Speaker**, `hw:0,23`: 48 kHz, 16 bits, stereo. Period and buffer are whole blocks of 64 bytes; a write can
  have any size.
- **Microphones**, `hw:0,22`: 16 kHz, 24 bits in 3 bytes, **4 channels**: the two microphones, then what the speaker is
  playing, which is what an echo canceller needs. Opening takes 150 ms. When the kernel comes more than 16 ms late it
  writes `FPGA_OVERRUN`, and 16 ms of sound are lost, or 32: almost every burst of work did it, until all four processors
  were kept on ([below](#heat-and-processors)).

Both chips start connected to nothing, and muted. `echoshow-audio.service` joins them to the processor, one control at a
time, before any program that says `After=echoshow-audio.service`. Its settings are in `/etc/default/echoshow-audio`: the
gain of the microphones, and **`SPEAKER=off`, with which nothing is ever heard, whatever plays**. The amplifier is not one
of its controls: the kernel turns it on while something plays and off after it. Do not touch `Ext_Speaker_Amp_Switch`, which
works backwards and leaves it on, humming.

To try the speaker without a sound: `SPEAKER=off`, play something, and record `hw:0,22`. It is in the third and fourth
channel, and in the first two there is only the room.

- Nothing in the headphone jack during the first tests: starting with a plug in used to stop the kernel, and the
  correction has not been tried here.

## Buttons

**The mute button is the power key** for the kernel: `logind.conf.d/echoshow.conf` keeps a press from switching the
device off. Behind it there is a latch that cuts the power of microphones and camera, and lights the red light. It is in
`/sys/devices/platform/amazon-gating`: `state` is 1 when cut, 2 for the second that it takes, and writing 1 to `enable`
cuts; only the button gives the power back, so nobody can do it from afar. It stays as it was across a restart.

By itself the kernel cuts only when the button has been held for half a second; any press gives the power back. Of a short
one it only tells, and `echoshow-audio.service` does the rest, as `MUTE_BUTTON` in `/etc/default/echoshow-audio` says:

- `power`, as it comes: the service cuts the power too. The red light is on, and nothing can listen.
- `program`: the power stays, there is no red light, and the program that listens is told. One that follows the switch
  stops listening, shows it, and at the next press is back at once. Any other goes on hearing.

**The switch** is an input device, `Echo Show microphones`, with `SW_MICROPHONE_INSERT`: 1 while the microphones are on, 0
when they are muted, in either way. The mute slider of the ThinkSmart View sends the same, and Home Companion follows it.
Muted stays muted after a restart, also when the device has been without electricity; a press in the first ten seconds,
before the service is there, does not change that. It says that it has a volume key too, and never sends it: Home Companion
looks for the switch only there.

**A program that records goes on by itself.** Without power the chip of the microphones forgets how it was set, and then
gives nothing, not even silence. When the power is back our kernel sets it up again, and tells the program that it has
missed something, as after any overrun (`EPIPE`, then `snd_pcm_prepare`): two tenths of a second later it hears again.
Without that [patch](../kernel/patches/checkers/0004-mt8163-amzn-the-microphones-are-back-when-their-power-is.patch) it
would wait until somebody restarted it. On `hw:0,22` itself, instead of the names of `/etc/asound.conf`, ALSA gives up
after ten seconds in which nothing has come: `EIO`.

## Screen and touch

What is on it, and how a program of yours takes it: [screen.md](screen.md).

The panel is upright, 480×960: the picture is turned by the program. A framebuffer of three pages, blue first; which one
is in sight is chosen with `FBIOPAN_DISPLAY`. **It has to be called once after every start**, if only for the page
already in sight: until then the kernel leaves the screen as the bootloader had it, with red and blue exchanged and the
second page over the first. `echoshow-screen` does it for every program.

Never blank it (`FB_BLANK_POWERDOWN`): the touch controller goes to sleep with it; the backlight at 0 is dark, and the
touch works. No text console: `CONFIG_VT` is off.

## Heat and processors

**Nothing slows the processor when it is hot, and nothing looks after the case.** There is only the chip, which restarts
the device at 120 °C. The limits that the vendor's driver has from 85 °C belong to a thermal zone, `mtktscpu`, that is
off (`mode` says `disabled`), and that would slow only the graphics if it were on. Amazon's own system dims the screen
when the case reaches 48 °C and restarts at 58, from two calculated sensors, `skin_virtual` and `case_virtual`
(`/sys/class/thermal`); here the device trees describe them in a way this kernel's driver refuses, and reading them
gives an error, in TECHO5 and LineageOS too. The branch we follow has corrected it since our commit (7467a9337322,
539d73e65d61 and 4ae263621709, to be taken together): with them the sensors can be read and the restart at 58 is there,
but nothing slows down before it. Of this system only the processor has been measured (below), not the case. To do,
before anything keeps it busy for hours: a program that reads the sensors, and lowers `scaling_max_freq` and the
backlight.

By itself the kernel keeps only one or two of the four processors on while there is little to do, and each time it takes
one back or puts it away everything stops, for up to 34 ms. With bursts of work the microphones were read late 22 times
in a minute and a half. `/etc/tmpfiles.d/echoshow-processors.conf` keeps all four on, and in the same test it never
happened. Measured on one device in a room, with the screen, the microphones and the assistant on: the processor stays
at 39 °C with little to do; five minutes of work on all four, at 1300 MHz, bring it to 56, and 20 seconds later it is at
43.

The load average never goes down to 0, even when nothing happens: some of the vendor's threads wait in a way that counts
as work. They do no harm; `top` says how busy the processors are. Three of them were also hung tasks for the kernel, and
used up in ten minutes the ten warnings it gives (`blocked for more than 120 seconds`). Now a line like that says that
something is blocked.

## No suspend

After a suspend the microphones give silence until the next restart, so it is off (`sleep.conf.d/echoshow.conf`).
