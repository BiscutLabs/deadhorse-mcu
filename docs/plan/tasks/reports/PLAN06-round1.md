# PLAN06 Round 1

## Outcome

Round 1 passed on the frozen main working tree based on `e94e205`. The GPIO capture needs no RTL change. Round 2 reuses the T44 distributed mapping with the independently verified T45 clock and pad changes.

## What changed

[The GPIO containment checker](../../../../tools/physical/gpio_containment.py) traces all six mapped asynchronous capture flops. It checks the Liberty storage and feedback equations, the first sampling stage's only observer and its same-clock second stage. The only paths from the captured value lead to its own hold/clear feedback or the first synchronizer D input. A disable can still truncate the asynchronous set pulse. All electrical, removal and pulse-width checks remain active.

## Checks run

| Command on the reviewed sources | Measured result |
| --- | --- |
| `python tools/env/run.py run -- python tools/physical/gpio_containment.py --map build/t45/physical-map01 --output build/plan06/round1-gpio-final` | All six lanes passed. The checker rejected 12 injected faults, including a bypass, wrong stage clock and wrong hold/clear equation. Receipt wall time 6.582 s. |
| `hw/runMain deadhorse.top.EmitSoc build/plan06/round1-gate01-production-emission production 8` through the frozen-gate runner | All 242 production HDL files matched the source mapping byte-for-byte. Measured 14.320 s. |
| Fast design receipt and physical freeze | The [Round 0 gate](PLAN06-round0.md) passed all 32 steps. `build/plan06/round1-gate01.json` binds design inputs, emission, independently reviewed scripts and the Round 2 candidate. |

## Numbers

The read-only placement preflight, `plan06_round2_regions.py` on the saved T45 layout, found disjoint candidate rectangles on legal rows for 367 non-USB release leaves and 11,613 sinks. Its highest measured padded occupancy was 29.902% against the configured 35%. Largest rectangle side was 105.84 µm. Maximum displacement of a proposed group center from the historical sink median was 1,667.68 µm. Congestion and data timing are open until measured. The existing USB region retains 5,478 members.

## Deviations from the brief

No new whole-chip mapping was needed. One fresh emission checked that later verification-fixture edits preserved the production HDL. Input preparation read back and compared the mapped Verilog connectivity. The independently reviewed preparation combined T45's approved clock/pad projection with the T44 distributed release leaves.

## Open issues

Round 2 owns non-USB class-C BIST removal, reset electrical and routed timing measurements. Compact-layout reset-fault injections and extracted pulse qualification remain open. USB timing, placement and recovery, the performance floor, T37 scan scope, analog electrical qualification and other formal debt retain their recorded dispositions.
