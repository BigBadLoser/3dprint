# CPAP blower: 220 V board on 120 V mains (voltage doubler)

The blower is a "violent turbo" hair-dryer motor with its controller board,
**HQB Innovation 6812V1**. The board is built for 220 V. These notes cover
converting it to run from 120 V / 60 Hz.

## Board as found

| Ref | Part | Role |
|-----|------|------|
| D2 | GBU-style bridge, silk `- ~ ~ +` | mains rectifier |
| 2 × big electrolytics | 33 µF 400 V, **in parallel** | DC bus (≈310 V on 220 V) |
| U9 | Fortior FU6812 (TSSOP-28) | sensorless BLDC motor MCU |
| U7, U8, U10 | SOIC-8 half-bridge gate drivers (D16/D17/D18 bootstrap) | gate drive |
| 6 × 4N60A4K | DPAK 600 V 4 A MOSFETs | 3-phase inverter, U/V/W wires |
| R51, R52 | R200 (0.2 Ω) | current shunt |
| U2 | SDH8312 + L2 (100 µH) | offline buck, aux supply from the HV bus |
| Q1 (TO-220) + TD3052 + U11 | triac, opto-triac driver, zero-cross opto | heater drive (not used on a blower) |
| J5 `FID FIK GND 5V` | — | FU6812 programming header |
| `COOL` connector | — | cool-shot button input |

**The whole board is at mains potential, J5 and `COOL` included.**

## Why a doubler

On 120 V a bridge gives about 170 V on the bus, roughly half of what the
controller expects, so the motor runs slow or the MCU trips undervoltage. A
full-wave voltage doubler gives 2 × 170 ≈ 340 V, the same as a 240 V supply.
The rest of the board, the SDH8312 aux buck included, is designed for that.

## Circuit

```
 LINE ──[fuse]──── D2 ~(a)                 D2 + ──────┬──── +BUS (board + pad)
                                                       │
                                                     C_top  (+ up)
                                                       │
 NEUTRAL ───────── D2 ~(b) ───── bridge wire ─────────┤  midpoint
                                                       │
                                                     C_bot  (+ up)
                                                       │
                                   D2 - ──────────────┴──── -BUS (board - pad / GND)
```

With ~(b) tied to the midpoint, the two bridge diodes on ~(b) are always
reverse-biased and do nothing. The diodes on ~(a) charge C_top on one
half-cycle and C_bot on the other.

## Capacitor choice

- Each cap sees about 170 V (187 V at 132 V high line), so use a **250 V**
  rating. A 200 V rating is too tight.
- Series caps halve the capacitance, and each cap is recharged only once per
  cycle. Doubler ripple is about I/(f·C_each), where a bridge gives
  I/(2f·C_total). To match the stock 66 µF bridge at 50 Hz, each doubler cap
  needs at least 110 µF at 60 Hz.
- Reusing the 2 × 33 µF caps in series would give about 3.3× the stock
  ripple. Don't do that.
- **Use 2 × 220 µF 250 V, 105 °C, low-ESR** (around 18 × 35 mm), or
  2 × 150 µF 250 V at minimum. Check the ripple-current rating against the
  motor power.

## Wiring without cutting traces

The two stock footprints are both wired straight across +BUS/-BUS. The
modification:

1. Remove both 33 µF caps. Discharge them first; check with a meter.
2. C_top: put its **+** lead in the **+** hole of one footprint. Keep its
   − lead off the board.
3. C_bot: put its **−** lead in the **−** hole of the other footprint. Keep
   its + lead off the board.
4. Join C_top − and C_bot + and run a wire from that junction (the "bridge
   wire") to the D2 `~` pin that the neutral wire lands on. Insulate the
   joint with heat-shrink.
5. Leave the other two holes empty. Glue or strap the caps; they are larger
   than the stock ones.
6. Add an inline **2 A slow-blow fuse** on the line wire if the board has no
   fuse.

## Bring-up

- Use a dim-bulb tester or a variac for the first power-up. Bring the motor up
  from a low speed setting.
- Measure the bus across +/− pads (expect about 320–340 V) and the voltage
  across each cap (about 160–170 V each, roughly equal).
- Use a GFCI or an isolation transformer on the bench. Never connect a grounded
  scope probe to this board without isolation.

## Printer control (not done yet)

Do not wire J5, `COOL` or the button pads to the printer controller directly.
Any control signal has to go through an optocoupler, or through a relay or SSR
on the mains side.

## Open items

- Motor power rating, to check cap ripple current.
- Which D2 `~` pin is line and which is neutral, and whether the board has a
  fuse.
