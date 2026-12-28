# Echo Show 5, 2nd generation (`cronos`): a port under way

> **State**: on 28 December 2026 Debian started on a real device, one, installed by hand from TWRP next to LineageOS: Wi-Fi,
> ssh, the setup from a phone, screen, touch, buttons, speaker and microphones work. The start of LineageOS again was tried
> after the rescue shell, and not after Debian yet. `tools/install.py` does not know this board, on purpose. What to do and in
> which order: [issue 1](https://github.com/m0s4ik/echo-show-debian/issues/1).

## Seen on a device

One device, `pvt_4_1`, `board_id` `01E0001410020020`, amonet-cronos v2.0.2 (kaeru 2.0.0-g7b11500). First `boot-rescue.img`,
then Debian in `/data/echo-show-debian`, both from the containers of this repository but the first rescue image, which was
built with GCC 9.5.

| Part | Seen |
|---|---|
| Start | the bootloader takes the image, at the addresses of `checkers`, and picks the tree `pvt_4_1`; no failed unit |
| Watchdog, USB serial port | work |
| Wi-Fi | joined from the setup page; the firmware came from the `system` of LineageOS. Now and then the driver logs `nicEventDebugMsg: Invalid event length: 69 < 85` |
| Screen | the right way up, right colours; panel `st7701s_wsvga_dsi_vdo_cronos_st_kd_boe` |
| Touch | Goodix, 480 by 960, all four corners |
| Volume buttons | codes 115 and 114 |
| Mute button | the kernel cuts by itself after a short press, with the red light; the next press gives it back. `echoshow-audio` tells both, and finds it muted after a restart |
| Speaker | TAS5805M on `hw:0,23`, without setting any control; `speaker` and `microphones` of `/etc/asound.conf` too |
| Restart | `sudo reboot`: back on the Wi-Fi by itself, 11 seconds between the two logs. The first one stopped in fastboot, see below |
| Microphones | `hw:0,22`, program 208: both hear a tone of the speaker. A recording goes on through the mute: nothing but zeros meanwhile, then the voice at the level of before, after a click in the first second. In channels 3 and 4 what plays, at the level it was played |
| Temperature sensors | the four calculated ones fail with -22, as on `checkers` |

Not tried: Bluetooth, the light sensor, the heat of the case, days without a restart, and any other revision of the board.

**The partitions** have the names of [boot.md](boot.md#partitions); `boot` is `mmcblk0p9` here, `userdata` `mmcblk0p16`.

**The first restart can stop in fastboot**, once: `fastboot continue`, and the next ones are as they should be. Probably it is what
`adb reboot bootloader` leaves: a word in `MISC` and a bit in the clock's chip, of which kaeru 2.0.0-g7b11500 takes away only
the first when it finds both. `fastboot getvar boot-reason` would say `RTC`; nobody has looked yet.

**The unlock**: amonet 1.x answers `CRONOS` and `unlock_status: true` too. It is the old one when `fastboot getvar
kaeru-version` is empty, TWRP is 3.2.3 and `boot` begins with a "microloader". Its `boot` layout is another one: update
to amonet 2 first, as its authors say. LineageOS 18.1 of December 2025 went on starting after that, and a copy of `boot`
made before the update is no way back any more: make a new one.

## What was found in the sources

- **Boot image**: page and addresses as on `checkers`. LineageOS 18.1 has them in one file for both boards.
- **Eleven device trees**, and they differ in the chip of the speaker, whatever its name in `cronos.dtsi`:

  | Trees | Speaker |
  |---|---|
  | `proto`, `hvt`, `evt`, `dvt`, `pvt` | RT5616E |
  | `dvt_3_1`, `dvt_3_3`, `pvt_4_1` | TAS5805M |
  | `dvt_3_2`, `pvt_4_2` | RT5616 |
  | `pvt_4_3` | MAX98396 |

- **The program of the microphones' chip**: v193 for the `board_id` `01E0000000020020` and `01E0000100020020`, v208 for all
  the others. Each board has its own list now (`kernel/config/cronos.config`).
- **Mute button**: `gpio-privacy`. After a short press the kernel drives the latch by itself; the state is the switch
  `SW_MUTE_DEVICE` of the input `gpio-privacy-state`.

## Patches

| Patch | Here | Why |
|---|---|---|
| `mt8163-0001`, `mt8163-0002` | yes | the SPI and the microphones' driver, the same on both boards |
| `checkers-0001` to `0003` | no | the latch `amazon-gating`, which is not built here |
| `checkers-0004` | no | the headphone jack, off in all trees but `proto` |
| `checkers/0001` | its own, `cronos/0001` | the same property in `cronos.dtsi` |
| `checkers/0002` | not yet | the amplifier behind the RT5616: only if a `pvt_4_2` or `dvt_3_2` turns up |
| `checkers/0003` | yes, a link | the microphones' driver again |
| `checkers/0004`, `0005` | no | `amazon-gating` again. Not needed: a recording goes on through the mute by itself |

## Before any sound

**Never touch `Ext_Speaker_Amp_Switch`**: with the MAX98396 it is the reset of the amplifier, and the speaker stays silent
until a restart (TECHO5, `docs/hardware.md`). The TAS5805M has its reset on the same pin. The MAX98396 starts in a "safe
mode" that TECHO5 clears (`Speaker Safe Mode A`): nothing here does it yet, for want of a `pvt_4_3`.

`echoshow-audio` knows both latches. Here it only follows this one: it sets the microphones up, again after each mute, tells the
programs with the same switch as on `checkers`, and keeps the mute over a power cut. `MUTE_BUTTON` means nothing: the kernel
always cuts ([tests/test_latch.py](../tests/test_latch.py)).

`poweroff`, WPA3, the rest of [hardware.md](hardware.md): not looked at for this board.
