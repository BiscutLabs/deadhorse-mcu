# T44 USB regional reset assertion

## Source binding

The regional map changes the sink side of two release stages. A source trace on the mapped chip gives the following active-low reset predicates. The names correspond to actual USB register Q pins in the certified USB map. The checker verifies those aliases and traces the complete chip connectivity to the receivers. The instance prefix in the table is `i_chip_core.soc.digital.subsystem.usb.`.

| Receivers | Release predicate | Mapped producers |
| --- | --- | --- |
| Engine direct | engine release | `_7505_` and its regional copies |
| PHY/SIE mixed | engine release AND NOT SIE bus reset | engine release and `_7496_` |
| IN and OUT release synchronizers | engine release AND configured AND NOT bus reset AND NOT session flush AND NOT direction-specific toggle reset | `_7539_`, `_7496_`, `_7537_`, IN `_7134_` or OUT `_6492_` |
| Application direct | application release | `_7656_` and its regional copies |
| Application crossing resets | application release AND USB up; the TX, RX and snapshot crossings also require their respective registered reset to be inactive | USB up `_7655_`; TX `_7381_`, RX `_7619_`, snapshot `_7637_` |
| Regional FF RN inputs | engine or application parent synchronizer output | engine `_7205_`, application `_7609_` |

## Existing guarantees

* ResetRelease clears both stages asynchronously. After a captured assertion, release requires two qualifying rising edges. ResetDistribution clears both stages from its parent, and its second stage can rise only after the first is sampled high. A stopped domain cannot advance release. These digital guarantees give an edge count after capture. They do not supply a minimum pulse duration at an uncharacterized external pin or an analog detection guarantee. See `hw/lib/src/main/scala/deadhorse/lib/Cdc.scala` and `ResetDistribution.scala`.
* The normal EP0 configured, flush and toggle register values are tied to group S of the matched T19 certificate. The reset-aware groups and assertion priority remain applicable. The SIE PHY updates bus_reset_q on the protocol enable and **clears it asynchronously on engine reset**, including with the clock stopped. Its SE0 detection interval is a qualification of received signaling, not a minimum high time for the reset output across engine reset. See `hw/vendor/usb/rtl/phy_rx.v:165`, `hw/ip/usb/src/main/scala/deadhorse/usb/UsbControl.scala` and `build/t44/usb-map03/certificate/result.json`.
* TX, RX and snapshot reset flags are registered on the USB sample clock with asynchronous preset. Without an intervening reset, a pulse produced and removed on successive clocks lasts one sample period in the ideal digital model. Similarly, non-reset predicate updates separated by four protocol sample edges may yield a longer digital interval. At the real Q pin, clock insertion, clock-to-Q and competing async sources affect the delivered interval. Neither figure is used as a guaranteed pad- or gate-input width. See `UsbEngine.scala:97` and `Usb.scala:45`.
* No existing quantitative pulse-width or relative-arrival guarantee for arbitrary reset, POR/brownout or VBUS changes was found. The plan specifically leaves actual minimum reset pulse width and analog qualification open. The POR behavioral model assumes 1000 qualified reference edges at an assumed 1 MHz, giving an estimated 1 ms release delay. T34 lists replacement of this value by a characterized minimum and maximum as outstanding. The analog output has no timing model here. Neither the POR model value nor the GPIO board pulse guarantee supplies a width for the external reset or VBUS pad. A claim covering capture of any external reset pulse would require a source specification or upstream physical characterization. This task adds neither. See `docs/spec/usb-physical-validation.md`, `docs/spec/usb-boundary-qualification-proposal.md` `docs/spec/t41-cancellation-boundaries.md`, `docs/spec/soc.md:308` and `analog/characterization.md:64`.

## Measurements

```sh
python hw/top/reference/measurements/t44_usb_region_pulse.py \
  --output build/t44/usb-regional-pulse-sources
```

Measured against regional mapped chip `99ad7b4b…`, the command traces 619 source-to-pin routes, 473 unique receiver pins and 31 producer Q pins. The pinned Liberty low-pulse requirements, taking the maximum of the scalar and all four conditional checks, are 1.017 ns (RN) and 1.122 ns (SETN) at SS and 0.294 ns (RN) and 0.332 ns (SETN) at FF for the mapped unit-drive receivers. The post-CTS run selects the actual master at each receiver and uses its own limits.

Once the fresh regional ODB has an authenticated raw reset screen, run this in the pinned physical environment for **both** corners and both static AON modes. Supply the screen directory for the corresponding corner, and a fresh destination per mode.

```sh
openroad -python -exit hw/top/reference/measurements/t44_usb_region_pulse.py \
  --screen "$screen" --mode "$mode" --output "$out"
openroad -exit -threads 8 "$out/transfer.tcl" > "$out/transfer.log" 2>&1
python hw/top/reference/measurements/t44_usb_region_transfer.py "$out"
```

The extractor walks actual ODB connections, checks regional ownership through inserted buffers, and traverses rising and falling timing arcs of each net and gate. It extracts local slew, total pin-plus-wire loading and Liberty receiver requirements. Each producer route gives a required pulse width **at its source Q**, equal to receiver minimum low time plus latest assertion delay minus earliest release delay. Side inputs must leave the path sensitized for this individual transfer. These thresholds do not establish that all producers deliver the required pulse in all circumstances.

An engine reset can hold a sink asserted directly while asynchronously withdrawing a cause that previously held it asserted. The principal case is SIE bus reset. Session flush and each direction's toggle reset have the same behavior. The script compares both branches starting at the **same** release-parent Q, including the actual leaf RN-to-Q and victim RN-to-Q arcs. Among the 114 measured mapped handoff comparisons, 106 involve SIE bus reset, four involve session flush and four involve toggle reset. A negative post-CTS overlap margin requires investigation even if every ordinary recovery/removal number passes. Movement of independent causes with no specified relative arrival remains unqualified by this measurement.

Full electrical acceptance uses the separate exhaustive cone/electrical audit. The FF load and transition report here supplements it. No new timing exception, test stimulus assumption or CLK-to-D multicycle class is applied.
