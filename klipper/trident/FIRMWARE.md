# Trident MCU firmware builds (Kalico)

CAN bus: **500 kbit/s**. The PITB's RP2040 is the USB-CAN bridge (software CAN, can2040).
1 Mbit/s gave data-dependent failures with the SB2040, so the whole bus runs at 500 k.
Every node on the bus must be built with the same speed.

Build configs live on the Pi in `~/klipper/config.<board>`; build with
`make clean KCONFIG_CONFIG=config.<board> && make KCONFIG_CONFIG=config.<board> -j4`.

## Octopus Pro H723 (`[mcu]`)
USB, not on CAN.

## FYSETC PITB (`[mcu PITB]`, USB-CAN bridge), `~/klipper/config.pitb`
- RP2040, bootloader offset **16KiB** (Katapult, built for USB)
- Communication: **USB to CAN bus bridge**, CAN RX gpio **14**, TX gpio **13**, **500000**
- Update: stop Klipper, then
  `python3 ~/katapult/scripts/flash_can.py -i can0 -u <PITB uuid> -r`
  (reboots into Katapult, appears as `/dev/serial/by-id/usb-katapult_rp2040_...`), then
  `python3 ~/katapult/scripts/flash_can.py -d /dev/serial/by-id/usb-katapult_rp2040_XXXX-if00 -f out/klipper.bin`
- Recovery: hold BOOT while plugging in USB, flash a no-bootloader build with
  `sudo make flash KCONFIG_CONFIG=config.pitb FLASH_DEVICE=2e8a:0003`
- `config.pitb.1m-backup` is the old 1 Mbit build config.

## Mellow FLY-SB2040 V1 (toolhead), `~/klipper/config.sb2040`
- RP2040, **No bootloader** (no Katapult: it has no reset button)
- **Flash chip: GENERIC_03H with CLKDIV 8.** With W25Q080/CLKDIV 2 (Mellow's documented
  setting) it boots after flashing but not from a cold power-up, Katapult included.
  CLKDIV 4 was better but still failed some cold power-ups (Dec 2026); CLKDIV 8 boots
  every time. Symptom when it's wrong: connects right after flashing, not after the PSU
  has been off.
- Communication: CAN bus, RX gpio **4**, TX gpio **5** (silkscreen and schematic agree), **500000**
- GPIO pins to set at startup: none needed (gpio24 is only the status LED)
- Update: power off, hold BOOT while switching the PSU on (USB connected to the Pi), then
  `sudo make flash KCONFIG_CONFIG=config.sb2040 FLASH_DEVICE=2e8a:0003`
- Never hot-plug the CAN cable with 24 V on it.
- If Katapult is ever wanted: build it with the same flash chip setting and 500000, and
  flash Kalico over CAN immediately after installing it, before any power cycle.

## Pin notes, SB2040 V1 (from Mellow's V1 schematic)
- gpio24 = status LED, gpio25 = ENDSTOP_2 (Mellow's pin table and sample config disagree; the schematic wins)
- No MAX31865 on the V1. The hotend's PT1000 uses the plain thermistor input (gpio27); the pullup is
  built from 1 kΩ/1 kΩ/2.7 kΩ precision resistors selected by jumpers JP2/JP4 (config: `pullup_resistor: 1000`).
- **Hardware fix:** the V1's 5 V buck (TPS5430, U3) shipped with a 1N4007 (marked "A7") as its catch
  diode D2: the A7 whose stripe end connects to U3 pin 8 (PH) and the inductor. It runs hot and
  makes the 5 V/3.3 V/ADC reference noisy (heater "thermal runaway" errors, hot TMC2209).
  Replaced with a SOD-123 Schottky (B5819W, marked "SL", 1 A 40 V) taken from the dead PITB.
  Leave the other A7 (D1, on the 24 V input) alone.
