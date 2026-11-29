# PLAN06 net-by-net placement wirelength diagnosis

## Outcome

Diagnosis complete. The measured 2,994,228.375 µm increase in chip-wide half-perimeter wirelength (HPWL) is spread across thousands of nets. UART0 TX grew most among individual nets. The 70 mapped bits of the main-to-AON bridge request output form the largest named vector. Nets incident on the two reset groups previously implicated in divergence together account for 0.205% of signed growth. Global placement remains blocked at iteration 593.

## What changed

The [observer](../../../../tools/physical/plan06_gpl_net_trace_gdb.py) samples the native global placer's live net bounding boxes at both iterations, immediately after its integer HPWL reduction. Each row includes the underlying OpenDB net ID, name and solver pin count. The [replay driver](../../../../tools/physical/plan06_hpwl_replay.py) uses the same D122 seed, placement command and convergence guard. The [catalog](../../../../tools/physical/plan06_net_catalog.py) reads the production mapping and OpenDB terminals to identify drivers, loads and placement regions. The [ranking](../../../../tools/physical/plan06_hpwl_attribution.py) joins by ID and checks the net name at both samples.

## Checks run

Production design and placement setup from `cbc5b9e`, pinned OpenROAD `dcf36133`. Commands run in the physical devshell from `/work`.

```sh
p=build/plan06
openroad -exit -python tools/physical/test_plan06_gpl_net_trace.py --output "$p/d123-net-sampler-review02"
openroad -exit -python tools/physical/plan06_net_catalog.py --output "$p/d123-net-catalog02"
python3 tools/physical/plan06_hpwl_replay.py --output "$p/d123-placement01" \
  --qualification "$p/d123-net-sampler-review02/result.json" \
  --qualification-sha256 1b5217f1420b56534c78b6392be31a7399371d67d98b6d87e20d399ed293bba6
python3 tools/physical/plan06_hpwl_attribution.py --run "$p/d123-placement01" \
  --catalog "$p/d123-net-catalog02" --output "$p/d123-attribution02"
```

Reduced-fixture measurement took 1.729 s. At both requested iterations the solver's net boxes summed exactly to its integer total. All 239 net IDs, names and pin counts matched an independent ODB read. The placed fixture ODB was byte-identical to the archived fixture result. Swapping a name, moving one box boundary and changing the expected total by one database unit each failed validation.

The saved D122 log contains whole-chip totals repeated for each active region. Its only ODB is the seed. The single D123 replay reproduced the entire native log byte for byte (SHA-256 `ece1b1f65525894a29f0ca3c6cb349adc8556b0656057b4f33f279ecc18ff7f4`). The driver compared 1,501,532 solver rows and the original divergence operands. Both live snapshots cover all 136,113 OpenDB signal nets. OpenROAD excludes the power and ground nets from HPWL. Independent readback matched IDs, names and pin counts, recomputed both box dimensions and sorted the signed changes. The ranked CSV SHA-256 is `9b0544c8c65c9c9cd6257d179ad2f3921f586b4fd46ed87b94f32019ffe3e584`. Local receipts and ranked tables are under `build/plan06/d123-attribution02/` and `build/plan06/d123-independent01/`.

Measured command times were 8.431 s for the ODB catalog and 3.976 s for the final ranking. The replay ran 20:01:26–20:15:45 PST on November 28 (14 min 19 s by wall-clock timestamps, 821.201 s by the native monotonic timer). After the single production replay, the offline ranking was repeated to correct a local variable name and export the vector table. All rankings use the same two snapshots.

## Numbers

D122's saved integer samples were 29,654,405,937 and 35,642,862,687 database units (DBU). At the measured scale of 2,000 DBU/µm, the difference is 2,994,228.375 µm. The earlier seed comparison of 73 signal nets incident on region 75 measures a different pair of states and does not enter this calculation.

All values below were measured with the ranking command above or calculated from its integer samples. Iterations are zero-based. Percentages use the signed chip increase unless explicitly labelled gross. Across the chip, 90,057 nets lengthened by a total of 3,975,051.5685 µm, 45,268 shortened by 980,823.1935 µm, and 788 had zero change. The ten largest increases explain 0.654% of the signed increase. It takes 3,624 nets to supply half the gross increase. Vertical bounding-box span accounts for 74.50% of the signed change and horizontal span for 25.50%.

| Net, with common `i_chip_core.soc.` prefix omitted | Pins | HPWL at 498 (µm) | HPWL at 593 (µm) | Change (µm) |
| --- | ---: | ---: | ---: | ---: |
| `corePins_uartTx_0` | 3 | 415.1495 | 2,801.8790 | +2,386.7295 |
| `_56109_` | 11 | 1,377.4625 | 3,384.8495 | +2,007.3870 |
| `_86466_` | 4 | 517.9645 | 2,503.8490 | +1,985.8845 |
| `digital.subsystem.toAon.requests.reader.binary[0]` | 3 | 151.5675 | 2,123.5030 | +1,971.9355 |
| `_56116_` | 11 | 235.3200 | 2,163.7020 | +1,928.3820 |
| `digital.subsystem.boot._state_released` | 3 | 708.4430 | 2,634.6370 | +1,926.1940 |
| `_56110_` | 4 | 834.4190 | 2,733.6040 | +1,899.1850 |
| `digital.subsystem._powerFabric_target_3_req` | 4 | 828.0335 | 2,672.3405 | +1,844.3070 |
| `_67943_` | 2 | 200.5175 | 2,019.5055 | +1,818.9880 |
| `digital.subsystem.toAon._requests_out[57]` | 3 | 742.6815 | 2,546.6235 | +1,803.9420 |

The top net is driven by the UART TX flop `_234863_/Q`. Its downstream logic reaches the UART and bidirectional pad 9. The ten-load buffer `_56109_` connects the fabric and the main-to-AON bridge source logic. The three-load NAND output `_86466_` traces back to lite-pending and CDC synchronizer signals. The ten-load buffer `_56116_` also traces into CDC read logic. The [bounded connectivity trace](../../../../tools/physical/plan06_net_cones.py) records physical drivers, loads and reached source-labelled cells. Some paths extend past the trace limit of three intervening anonymous gates. Flattening leaves the RTL owner unresolved for nets accounting for 65.23% of signed growth.

| Largest named vectors, grouped by physical net name before its final bit index | Mapped bits | Signed change (µm) | Share |
| --- | ---: | ---: | ---: |
| `toAon._requests_out` | 70 | +96,274.651 | 3.22% |
| `u_ibex_core.floatExecution.io_registers` | 1,024 | +41,284.4525 | 1.38% |
| `_mf_target_0_bits_wdata` | 32 | +39,135.872 | 1.31% |
| `_route_ordinary_bits_addr` | 30 | +34,581.9285 | 1.15% |
| `_route_ordinary_bits_wdata` | 32 | +34,313.6395 | 1.15% |

The 143 unique nets touching the fixed cells of region 75 or the cells of region 324 added 6,146.6295 µm. Two nets touch both groups and are counted once. None of the 20 largest increases touches either group. Across all placement fences, nets with every endpoint outside a fence contributed 61.57%, nets crossing a fence boundary contributed 36.81%, and nets entirely inside one fence contributed 1.62%. Nets with two through nine pins contributed 84.57%. Nets driving asynchronous reset/set pins contributed 1.09%, including the functional GPIO set inputs. Nets driving clock pins contributed 0.07%.

## Deviations from the brief

D123 authorizes one additional diagnostic replay of global placement. No settings or RTL were changed.

## Open issues

Region 324 triggered the optimizer's regional overflow guard. The measurements identify which bounding boxes grew, but the two snapshots cannot establish which placement force caused that movement. Routing, timing and downstream signoff remain open. USB physical work remains deferred.
