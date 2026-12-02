# PLAN06 reduced placement experiment

## Outcome

Region `p06_reset_75` converged in all four reduced experiments. None reproduced the chip's `GPL-0323` warning or `GPL-0307` stop. The full-chip failure remains unattributed.

## What changed

The [extractor](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_region_clip.py) reads the authenticated preliminary-placement ODB from the [third traversal](PLAN06-third-traversal.md). It preserves cells wholly inside a window around the target fence, including their masters, initial positions, orientations, connected signal pins and in-window group memberships. It clips rows, tracks and neighboring fences at the window edge. Site and rail phases come from the source. The target fence, reset leaf and all its sinks lie inside both windows.

The rest of the chip is approximated. For each cut net, pins beyond the window are represented by directional extrema projected onto distinct perimeter track/layer sites. Nets outside the window do not participate in its wirelength objective. Power distribution and production STA are outside the fixture. To test sensitivity to cropping, each window was placed with two treatments of adjacent fence fragments containing no retained member. One omitted those fragments, the other reserved their footprint as a placement blockage.

## Checks run

Measured with pinned OpenROAD `dcf36133a369abc8f3c5e5738cd4d82e4903c0e0`, on project base `750978c`. Reproduce each row below in an unused build directory:

```sh
openroad -no_init -exit -python tools/physical/plan06_region_clip.py \
  --halo-um "$halo" --empty-fences "$policy" --output "$case"
openroad -no_init -exit -python tools/physical/plan06_region_clip_audit.py \
  --case "$case" --output "$audit"
```

All placements used the chip's routability-driven command with density 0.35 and maximum coefficient 1.02. The reserved-footprint cases returned exit 1. Their logs and input databases remain available for inspection. The four audits passed. Each checked the source geometry and connectivity, region membership, unique virtual pin access, target completion message and absence of the chip failure signature. Removing the reset leaf from an in-memory copy failed the membership check in each case. Independent review also checked the extraction against the original database. The final extractor regenerated all four executed DEFs and identity maps byte-for-byte (`build/plan06/clip-final-binding01/result.json`).

Initial fixture bring-up exposed coincident virtual pins (`GRT-0080`). Assigning each retained cut terminal a unique track/layer site resolved the input error. That attempt ended before the target experiment.

## Numbers

Measured by the commands above. Halo values are requested distances, rounded down to whole sites and rows. Times include extraction and reduced placement. The target-iteration column comes from the named region completion message, also available when a subsequent solver error prevented an output ODB.

| Halo | Empty fence policy | Instances | Target completion iteration | Whole fixture outcome | Longest leaf-to-sink distance | Time | Receipt under `build/plan06/` |
| ---: | --- | ---: | ---: | --- | ---: | ---: | --- |
| 24 µm | omit | 244 | 1,112 | Placement completed | 87.392 µm | 1.79 s | `clip24-05` |
| 24 µm | reserve | 244 | 776 | `GPL-0305` invalid gradient | Unavailable | 1.56 s | `clip24-06` |
| 96 µm | omit | 1,197 | 2,991 | Placement completed | 113.099 µm | 3.22 s | `clip96-01` |
| 96 µm | reserve | 1,197 | 2,830 | `GPL-0305` invalid gradient | Unavailable | 7.83 s | `clip96-02` |

The [ODB audit](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_region_clip_audit.py) measured the original leaf plus 32 sinks on 73 incident signal nets in each fixture. The source distance limit is 198.800 µm. The smaller and larger windows use 367 and 1,334 virtual terminals respectively. The two invalid-gradient stops occurred after region 75 completed. The last still-active named regions printed were the clipped neighbors `p06_reset_323` and `p06_reset_288`, respectively.

The following measurements compare the same optimizer iterations. HPWL is the half-perimeter wirelength of the entire design being placed. Each percentage is estimated as `100 × (HPWL at 580 / HPWL at 470 − 1)` from the corresponding log. The divergence check uses the wirelength at a region's own minimum overflow, so this two-sample comparison describes the trajectories only.

| Case | Region 75 overflow, 470 → 580 | HPWL change |
| --- | --- | ---: |
| Archived third chip traversal | 0.1293 → 0.1676 | +22.36% |
| 24 µm, omit | 0.1776 → 0.1805 | +1.40% |
| 24 µm, reserve | 0.3422 → 0.3095 | +6.34% |
| 96 µm, omit | 0.1707 → 0.1617 | −0.61% |
| 96 µm, reserve | 0.1633 → 0.1629 | −0.11% |

## Deviations from the brief

This was a reduced diagnostic after D119. It consumed zero additional chip traversals. There were no production RTL, mapping, SDC, placement-fence or USB changes. Global-placement distance checks do not establish detailed-placement legality, timing or routability.

## Open issues

The evidence gives no basis for changing region 75's fence. The archived chip log sampled regional overflow every ten iterations and omitted the identity of the region that raised the warning. Before another production change, capture the region name, regional overflow/minimum and associated chip wirelength directly at the pinned solver's divergence check during a placement-only replay. Such a chip replay needs separate approval. CTS, routing, extracted timing, physical verification and routed package tests remain blocked as recorded in the third-traversal report.
