# PLAN06 Round 3 simulator qualification

## Outcome

The OSS CVC build is reproducible. It fails qualification for routed-chip simulation because the production GF180 mux timing model does not elaborate.

## What changed

Decision D121 authorizes pinning and qualifying OSS CVC. The [source and toolchain lock](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/cvc.lock.json) identifies Tachyon's historical 700c source package at mirror commit `242ba683db986c1864d99be934505b572955924f` and its electronic-design license. The executable reports version 7.00b. The [builder](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/cvc.py) fetches and verifies the archive and license and builds the original sources with the pinned Linux toolchain. The [qualification fixture](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_cvc_qualify.py) authenticates the executable and uses the production PDK models. The project stores the build recipe. The external source and executable stay under `build/`. [Tachyon licensing FAQ](https://www.tachyon-da.com/licensing-faq/)

## Checks run

Measured with the following commands in the pinned native environment, using the GF180 revision `792ef670` and the PLAN06 design at `7adc768`. The qualification directory holds the per-case SDF, complete simulator logs and a JSON receipt.

```sh
python3 tools/physical/cvc.py --archive build/plan06/cvc-700c.tar.gz --output build/plan06/cvc-build01
python3 tools/physical/plan06_cvc_qualify.py --simulator build/plan06/cvc-build01/bin/cvc64 --output build/plan06/cvc-capability04
```

The build passed. The qualification command exited 1. Each corner produced the same result.

| Fixture | SS | FF | Observation |
| --- | --- | --- | --- |
| GF180 mux, exporter-style select SDF at 4 and 11 ns | Blocked | Blocked | CVC error 1012 on the two edge-sensitive `ifnone` paths before simulation starts |
| GF180 mux, edge-qualified 4 ns, 11 ns and asymmetric select delays, and conditional data-path mutation | Blocked | Blocked | Same elaboration error |
| Isolated buffer chain and flop, annotated versus default delays | Pass | Pass | Separate driver, load-side input, output and Q transitions matched predictions for the annotated case |
| Flop setup window changed from 2 to 10 ns at a fixed 5 ns data-to-clock separation | Pass | Pass | Only the 10 ns case reported the setup violation, toggled the notifier and drove Q to X |
| Invalid SDF instance | Pass | Pass | The harness caught SDF error 1378, although the simulator exited zero |

The wire observation is at the functional input *inside* the receiving GF180 buffer. A hierarchical probe of the outer input sees the driver transition before the model's input delay. Sampling the notifier immediately before and after the checking edge exposes its actual state. Independent review verified the measured timestamps, four isolated controls at each corner, six mux elaboration failures per corner and executable identity.

## Numbers

Two independent-directory builds measured 22.531 s and 22.032 s. Both produced executable SHA-256 `9b077014b55d83961925b24a552e524b2b63f677a0e6883f66548edc489cb7c3`. The 20 simulator invocations took a measured 0.125 s in total, excluding fixture preparation. The qualification JSON SHA-256 is `15507057cb09b61f21cc4cafd6ab763b51e50d7d5ef6ecb12633c3c4acfac7ae`.

Cell-delay predictions use the corresponding corner's Liberty interpolation at an assumed 0.10 ns input slew and 0.010 pF load. SDF wire delays are synthetic control values. At SS the measured driver, delayed input and output transitions were 400.661, 403.861 and 404.522 ns for an injected 3.200 ns wire delay. At FF the measured times were 400.219, 401.319 and 401.538 ns for an injected 1.100 ns wire delay. The unchanged-flop-stimulus control recorded the setup violation at 500.000 ns.

## Deviations from the brief

This is the simulator capability gate. Routed package simulation, corner annotation coverage and the three resetless initialization seeds require the routed chip artifacts and a qualified simulator.

## Open issues

On the exact PDK model, the mux fails during Verilog elaboration at the `posedge S` and `negedge S` select paths, before CVC consults their SDF values. The pinned simulator rejects this declaration in its front end. [Tachyon 700c source](https://github.com/cambridgehackers/open-src-cvc/blob/242ba683db986c1864d99be934505b572955924f/src/v_fx3.c#L8017-L8023)

A separate build-directory diagnostic removed only the two select `ifnone` keywords from a private mux model copy. This let the select transitions follow the injected 4 and 11 ns, but the conditional data-path mutation still failed at both corners. That model copy is ineligible for qualification. Future candidates must reproduce the select **and** data-path controls, keep the sequential and interconnect checks, and establish coverage of the actual exported chip SDF.
