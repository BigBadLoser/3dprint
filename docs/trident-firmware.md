# Trident: firmware with Katapult and CAN

Layout:

```
Pi ──USB── Octopus Pro                 (Z, bed, etc.)
Pi ──USB── PITB (USB-to-CAN bridge) ──CAN 1 Mbit/s── EBB SB2209/2240 (toolhead)
```

Katapult goes on the **EBB** (on the toolhead, so flashing it without
touching it matters most) and optionally on the **PITB**. The Octopus keeps
its stock BTT bootloader (SD-card or USB flashing).

Exact menu wording can differ slightly between Katapult/Kalico versions; the
values are what matters.

## Prep on the Pi

```bash
sudo apt install -y dfu-util
cd ~ && git clone https://github.com/Arksine/katapult
```

CAN interface: brought up by a udev rule, not systemd-networkd. Enabling
systemd-networkd for `can0` froze this Pi 3 B+ hard right after boot (no
HDMI, no SSH); with networkd masked it boots fine. `/etc/udev/rules.d/80-can.rules`:

```
SUBSYSTEM=="net", ACTION=="add", KERNEL=="can0", ATTR{tx_queue_len}="128", RUN+="/sbin/ip link set can0 up type can bitrate 1000000"
```

`can0` appears once the PITB runs the bridge firmware.

## 1. PITB (RP2040): USB-to-CAN bridge

Optional Katapult first (lets you reflash later without the BOOT button):

```bash
cd ~/katapult && make menuconfig
```
- Micro-controller: Raspberry Pi RP2040
- Flash chip: W25Q080 with CLKDIV 2
- Application start offset: 16KiB
- Communication interface: USB
- Support bootloader entry on rapid double click of reset: yes

`make`, then hold BOOT while plugging the PITB in and run
`make flash FLASH_DEVICE=2e8a:0003`.

Klipper (Kalico) for the PITB:

```bash
cd ~/klipper && make menuconfig
```
- Micro-controller: Raspberry Pi RP2040
- Bootloader offset: 16KiB bootloader (No bootloader if you skipped Katapult)
- Communication interface: USB to CAN bus bridge
- CAN bus interface: RX gpio14, TX gpio13 (FYSETC README: CAN TX GPIO13, RX GPIO14)
- CAN bus speed: 1000000

`make clean && make`, then:
- with Katapult: `python3 ~/katapult/scripts/flashtool.py -d /dev/serial/by-id/usb-katapult_rp2040_*`
- without: hold BOOT, plug in, `make flash FLASH_DEVICE=2e8a:0003`

Check: `ip -details link show can0` shows the interface UP at 1000000.

CAN termination: the PITB is now one end of the bus. No 120 Ω resistor was
found on the PITB schematic: fit one across CAN-H/CAN-L at J22 (or the unused
J2 CAN pins) and turn on the EBB's 120R jumper. CAN-H to CAN-L with power off:
~60 Ω.

## 2. EBB SB2209/2240 CAN (STM32G0B1): Katapult over DFU, Klipper over CAN

BTT's sample config: "STM32G0B1 with 8 MHz crystal ... CAN bus (on PB0/PB1)".

Katapult:

```bash
cd ~/katapult && make menuconfig
```
- Micro-controller: STM32, processor STM32G0B1
- Build Katapult deployment application: Do not build
- Clock reference: 8 MHz crystal
- Communication interface: CAN bus (on PB0/PB1)
- Application start offset: 8KiB
- CAN bus speed: 1000000
- Support bootloader entry on rapid double click of reset: yes

`make`. Connect the EBB to the Pi by USB-C, enter DFU (hold BOOT, tap RESET),
check `lsusb` shows `0483:df11`, then:

```bash
sudo dfu-util -a 0 -d 0483:df11 --dfuse-address 0x08000000:force:mass-erase:leave -D ~/katapult/out/katapult.bin
```

Unplug USB, connect the toolhead CAN cable. Find it on the bus:

```bash
python3 ~/katapult/scripts/flashtool.py -i can0 -q
```
(lists the EBB as an application "Katapult" UUID)

Klipper (Kalico) for the EBB:

```bash
cd ~/klipper && make menuconfig
```
- Micro-controller: STM32, processor STM32G0B1
- Bootloader offset: 8KiB bootloader
- Clock reference: 8 MHz crystal
- Communication interface: CAN bus (on PB0/PB1)
- CAN bus speed: 1000000

```bash
make clean && make
python3 ~/katapult/scripts/flashtool.py -i can0 -u <EBB_UUID> -f ~/klipper/out/klipper.bin
```

Future updates: same `make` with the EBB config, then the same flashtool
line; Klipper's firmware jumps into Katapult on request, no buttons.

## 3. Octopus Pro (STM32H723): Katapult over DFU once, then Klipper over USB

No SD card: put Katapult on the Octopus once through DFU (replaces BTT's
SD-card bootloader), then every Klipper update goes over USB.

Katapult:

```bash
cd ~/katapult && make clean && make menuconfig
```
- Micro-controller: STM32, processor STM32H723
- Build Katapult deployment application: Do not build
- Clock reference: 25 MHz crystal
- Communication interface: USB (on PA11/PA12)
- Application start offset: 128KiB offset
- Support bootloader entry on rapid double click of reset: yes

`make`. Octopus into DFU: power off, fit the BOOT0 jumper, power on (or
press reset), connect USB to the Pi. `lsusb` shows `0483:df11`. Then:

```bash
sudo dfu-util -a 0 -d 0483:df11 --dfuse-address 0x08000000:force:mass-erase:leave -D ~/katapult/out/katapult.bin
```

Remove BOOT0, reset. `ls /dev/serial/by-id/` shows `usb-katapult_stm32h723xx_...`.

Klipper (Kalico):

```bash
cd ~/klipper && make clean && make menuconfig
```
- Micro-controller: STM32, processor STM32H723
- Bootloader offset: 128KiB bootloader
- Clock reference: 25 MHz crystal
- Communication interface: USB (on PA11/PA12)

```bash
make
~/klippy-env/bin/python ~/katapult/scripts/flashtool.py -d /dev/serial/by-id/usb-katapult_stm32h723xx_* -f ~/klipper/out/klipper.bin
```

Afterwards the board is `usb-Klipper_stm32h723xx_...`. Future updates:
`make`, then the same flashtool line with `-d /dev/serial/by-id/usb-Klipper_stm32h723xx_*`
(Klipper hands over to Katapult by itself). To go back to SD-card flashing,
BTT's bootloader can be restored through DFU.

Each board needs its own menuconfig: always `make clean && make menuconfig`
before building for a different board.

## Host: Raspberry Pi 3 B+

USB 2.0 and Ethernet share one bus on the 3 B+. The Octopus, the PITB bridge
(which carries the toolhead's CAN traffic) and the nozzle camera all sit on
it, so keep the camera modest (MJPEG, 1280x720 or lower, 15 fps) to leave
room for the printer's traffic; "Timer too close" or lost-communication errors
while streaming are the sign it's too much.

Seen on this Pi: after a Klipper restart with the PITB bridge, the Octopus and
the Beacon all on USB, the Pi's USB controller logged `dwc_otg_hcd_urb_dequeue:
Timed out waiting for FSM NP transfer` and the Ethernet chip (lan78xx, itself a
USB device) died with `-ETIMEDOUT`. The Pi kept running (KlipperScreen fine) but
dropped off the network, which looked like a freeze. Run the Pi on Wi-Fi
(`raspi-config nonint do_wifi_country US`, then `nmtui`). A Pi 4 or 5 removes
the problem: proper USB 3 controller and Ethernet that isn't on USB.

Resolved by moving to a Pi 4 (same SD card). Undo the Pi 3 workarounds:
remove `dwc_otg.fiq_fsm_enable=0` from `cmdline.txt` and the webcam crop in
`~/printer_data/config/.theme/custom.css`.

## printer.cfg

```
[mcu]                 # Octopus
serial: /dev/serial/by-id/usb-Klipper_...

[mcu PITB]
canbus_uuid: <from canbus_query.py / flashtool -q>

[mcu EBB]
canbus_uuid: <...>
```

`~/klippy-env/bin/python ~/klipper/scripts/canbus_query.py can0` lists the
Klipper UUIDs (PITB and EBB) once both run Klipper.
