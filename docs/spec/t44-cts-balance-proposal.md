# T44: proposed clock-tree balancing experiment

Status: independently reviewed; user approved one CTS-only experiment on
2026-11-27; completed without improvement. No RTL or limit change was made.
The physical database is byte-identical and fresh screens retain class-C
removal of -2.131896 ns SS / -0.908084 ns FF. T44 is stopped again.

Execution finding: the pinned OpenROAD command emits CTS-0132, reporting
`-balance_levels` obsolete. The [implementation at the exact pinned commit](https://github.com/The-OpenROAD-Project/OpenROAD/blob/dcf36133a369abc8f3c5e5738cd4d82e4903c0e0/src/cts/src/TritonCTS.tcl#L443-L445)
only warns for this flag; it sets no option. The proposal's reliance on the
general documentation below was insufficient. This is not an effective
balancing change in this tool version. The single replay and its comparison
are retained; no other knob was substituted under this approval.

The frozen candidate is c4d8c39 plus the sources authenticated by
`build/t44/distributed-map06` and `pin-manifest05`. Fresh T38-method CTS
measures 5.011905024 mm2 logic, below the 5.113576 mm2 ceiling, but class-C
removal still fails. Commands and receipts are in the [T44 report](../plan/tasks/reports/T44.md).

The independently source-bound failing path is
`i_chip_core.soc._234404_/Q` (`released.coldMain`, ungated divided-main)
to `i_chip_core.soc.reset_leaf_copy_41/RN` (replica of the second stage of
`digital.subsystem.debugMainUp_coldMainConsumerRelease`, gated main).
Measured removal slack is -2.131896 ns SS and -0.908084 ns FF in both AON
strap modes. This is a real class-C check, not an asynchronous-source
synchronizer exception.

At SS the launch clock arrives at 16.225424 ns and capture clock at
22.222799 ns. Reset arrives at 20.413870 ns; required arrival is
22.222799 + 0.250000 uncertainty - 0.996606 CRPR + 1.069573 removal
= 22.545766 ns (22.545767 ns in the STA report, due to rounding of displayed terms). The resulting
negative slack is explained by this clock-branch mismatch. Moving coldMain
behind the gate that depends on it is not proposed.

Approved scope: one CTS-only replay from the immutable pre-CTS placement
state, with only `CTS_BALANCE_LEVELS=true` changed. The original rationale
relied on the [general documentation](https://openroad.readthedocs.io/en/latest/main/openroad/cts/README.html)
describing depth balancing across gates/inverters. That rationale is withdrawn
for this pin: LibreLane passes the option, but OpenROAD only warns. Default latency
balancing already inserted two AON and 56 main clock buffers in the current
run; balancing was not entirely absent.

Keep all RTL, cohorts, protected core/FPU resets, clock periods, uncertainties,
derates, electrical limits and area limits unchanged. Do not insert reset
data-path delay/hold cells. Retain the current failing database and reports.
Compare original-graph/pin correspondence, both AON modes at SS/FF, class-C
recovery/removal, reset electrical checks and area. Complete classification
and source-contribution obligations remain mandatory; a positive partial
screen cannot qualify the whole reset design. If class C still fails, stop
and report before another experiment. Final verification and fast CI remain
required before acceptance or publication of the RTL candidate.
