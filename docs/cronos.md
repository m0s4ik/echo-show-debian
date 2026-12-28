# Echo Show 5, 2nd generation (`cronos`): a port under way

> **State**: on 28 December 2026 `boot-rescue.img` started on a real device, and gave its shell over USB. **Debian has not
> been tried there yet.** `tools/install.py` does not know this board, on purpose. What to do and in which order:
> [issue 1](https://github.com/m0s4ik/echo-show-debian/issues/1).

## Seen on a device

One device, `pvt_4_1`, `board_id` `01E0001410020020`, amonet-cronos v2.0.2 (kaeru 2.0.0-g7b11500), only the rescue shell.
That image was built with GCC 9.5 of Ubuntu, and not in the container of `kernel/Dockerfile`.

- The bootloader takes the image, at the addresses of `checkers`, and picks the tree `pvt_4_1`.
- Kernel 4.9.337-cronos, the watchdog on with 30 seconds, the serial port over USB.
- The chip of the microphones takes its program: revision 208. The amplifier is a TAS5805M, and the sound card finds it.
- The four calculated temperature sensors fail with -22, as on `checkers`.
- The partitions have the names of [boot.md](boot.md#partitions); `boot` is `mmcblk0p9` here.
- Not looked at: Wi-Fi, screen, touch, sound, buttons.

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
| `checkers/0004`, `0005` | no | `amazon-gating` again. What the microphones do after the mute is to be tried |

## Before any sound

**Never touch `Ext_Speaker_Amp_Switch`**: with the MAX98396 it is the reset of the amplifier, and the speaker stays silent
until a restart (TECHO5, `docs/hardware.md`). `echoshow-audio` is still the one of `checkers`: here it finds no button
called `gating`, sets what controls it finds and ends.

`poweroff`, WPA3, the rest of [hardware.md](hardware.md): not looked at for this board.
