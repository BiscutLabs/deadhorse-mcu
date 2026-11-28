# POR release timing boundary

The timing origin is the rising edge of `i_chip_core.soc.por/supplyReset_n` at the macro boundary. The qualified supply monitor can release at any phase of each receiver's clock. The distribution model measures the path from this edge to the library recovery and removal checks of the reset synchronizers. Threshold detection, time from supply valid to release, actual pin drive and power-aware startup characterization remain analog qualification work.

## Boundary model

The [STA overlay](../../tools/physical/por_release_boundary.tcl) uses the following explicit assumptions.

| Quantity | Assumed screening bound and basis |
| --- | --- |
| Rising transition at the macro output | 0 ns early, 3 ns late. The early endpoint represents an ideal fast edge and the late endpoint is the design transition limit. The STA run annotates and reads back both slew values. These endpoints have no measured macro drive guarantee. |
| External load on this output | At most 0.100 pF. This provisional envelope exceeds the 0.059218 pF estimated by OpenROAD on the saved T45 SS CTS placement. The screening tool checks the actual pin-plus-wire load in each run. A routed extraction outside the envelope requires a revised model or characterization. |
| Phase relative to each receiving domain | Unknown, including either side of its active edge. For each receiving clock independently use a single-event STA launch with the receiver's period and early/late source latencies of minus/plus one full receiver period. This deliberately overbounds the adjacent-edge phases. The event frequency has no physical meaning. |

The observer installs the event only after reading the ODB, design clocks and parasitics and deletes it after the receiving-domain query. The event never enters CTS, repair, the design clock inventory, or the production SDC. Each path must start at the physical POR output, end at the independently inventoried asynchronous pin and use the Liberty recovery or removal role. Bypass low sensitizes every such pair. With bypass high the same checks must report no paths. The normal run keeps raw class-B checks, without exceptions. Raw phase-envelope slack on these synchronizers is a diagnostic; class-C slacks begin at the synchronized release flops and remain independent timing obligations.

## Reproduction

Use the pinned physical environment with the T45 ODB and the corresponding corner/clock SDC. For example:

```sh
python tools/physical/por_release_screen.py \
  --state build/t45/compact-short-root03/state.json \
  --environment build/t44/regional-flow02/runs/compact-cts01/04-openroad-cts/_env.tcl \
  --constraints build/t45/primary-short-ss02/constraints/rc.sdc \
  --inventory build/t44/compact-diagnostics01/measured-join/release-contributions.tsv \
  --corner max_ss_125C_3v00 --output build/plan06/por-primary-ss-rc
```

Each receipt identifies the ODB, base SDC, corner libraries, inventory, STA script, boundary overlay, UTC interval, macro load, endpoint checks and worst raw slacks. The placed database uses estimated wire RC. This driver rejects routed states. Round 2 needs a separate routed wrapper that authenticates the RCX ODB, corner and SPEF and measures annotation coverage before applying the same overlay.

## Strap paths

The package multifunction pin for BOOT_MODE remains live after reset. The following is the structural inventory at base `1ef008b`, measured with `python tools/physical/strap_boundary.py --map build/t45/physical-map01 --output build/plan06/strap01`. The traversal follows all combinational inputs irrespective of control values and stops at the first sequential pin or macro. The clock-pin counts describe combinational reachability; each row is a physical pin count, not a claim that the board toggles a strap during operation. The receipt includes intermediate nets for tracing every reported path.

| Pad | First endpoints in the production map | Existing contract |
| --- | --- | --- |
| CLK_SRC_SEL, north `analog_PAD[1]` | Mux select directly, then 1,199 clock inputs | D114 power-session choice. Mode SDC selects primary or backup. |
| POR_BYPASS, `input_PAD[2]` | 32 RN and ten D pins | D84 direct reset-source choice for a powered session; ordinary POR and bypass need separate sensitivity checks. |
| AON_CLK_SEL, `input_PAD[1]` | 5,191 clock inputs and eight D pins | Raw select bootstraps the clock that samples its held value. The AON mux is analyzed separately in each selection. |
| BOOT_MODE/GPIO1/MOSI, `bidir_PAD[2]` | One boot sampler D, four synchronizer D inputs, one asynchronous GPIO SETN | Strap stable through boot qualification. Runtime GPIO, AON event capture and MOSI share the site. |

D117 approves the mapped topology. Generate the overlays with `python tools/physical/strap_boundary.py --map build/t45/physical-map01 --output build/plan06/strap-modes01`. Each overlay accompanies the matching primary/backup and RC/external base SDC. Its dedicated cases select CLK_SRC_SEL, AON_CLK_SEL and POR_BYPASS. Its boot case applies only to the identified BootModeStrap sampler input. The four synchronizer inputs and asynchronous GPIO event input retain their runtime timing. Bind the sampler by mapped source and connectivity on the receiving physical checkpoint: a saved ECO database can retain pre-ECO instance names.

Run the differential check from the pinned physical environment:

```sh
python tools/physical/strap_mode_paths.py \
  --por-screen build/plan06/por03/primary-ss-rc --overlays build/plan06/strap-modes01 \
  --eco build/t45/compact-short-root03 --regional-map build/t44/usb-regional-map03 \
  --output build/plan06/strap-sta01/primary-ss-rc
```

For each of the main and AON input-delay clocks, the checker compares the reported setup, hold, recovery and removal slacks against those with GPIO1 unrestricted. Each mode must preserve all runtime observations and suppress only the boot sampler paths. A deliberate whole-pad clamp must remove the live paths. Each receipt records the applied mode SDCs and the actual placed sampler identity.
