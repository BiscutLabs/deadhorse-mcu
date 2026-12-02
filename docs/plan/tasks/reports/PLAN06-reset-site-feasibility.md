# PLAN06 reset fence feasibility

## Outcome

The D122 input database has enough legal row sites for every non-USB reset-group member inside its existing fence. The calculation produces candidate coordinates. PLAN06 remains blocked at global placement.

## What changed

The [read-only site checker](https://github.com/BiscutLabs/deadhorse-mcu/blob/a10241ac7cde21446756c9f51ac758d8d8f0281c/tools/physical/plan06_reset_sites.py) reads the authenticated D122 ODB and reset manifest. It reserves each unrelated placed instance, fixed obstacle, blockage and the existing padding around the 40 prior locks. For each group it assigns the leaf first, then its sinks, to the nearest available padded sites to their saved locations. It checks membership, row site, orientation, supply and well connections, and the original leaf-to-sink distance limit. All candidate coordinates are written to JSON under `build/`.

## Checks run

Measured from checkout `1b7bcdc` with the pinned OpenROAD `dcf36133` Python interface, using the same D122 input as D124–D126:

```sh
openroad -no_init -python -exit tools/physical/plan06_reset_sites.py --output build/plan06/reset-site-feasibility02
# 364 groups; 11940 members; 1062283 unoccupied sites after padding
```

The candidate site list SHA-256 is `cabbcb8f4f2f750053e3a2c1ba2b9f316341e61bb97953a152a9bd40b3421258`. No input database was written and no placer or router was invoked.

Independent readback against the original ODB found zero violations. It checked all cell sites and padding against unrelated placed instances, original fences, placement rows and the 40 previous locks. It also checked that each transformed M1 power/ground rail intersects the matching PDN rail after the proposed orientation change. The readback command was `openroad -no_init -exit -python scratch/d126_site_independent.py`; the receipt is `build/plan06/reset-site-independent01/result.json`.

## Numbers

The table gives measured counts and geometric estimates derived from actual full row sites (0.56 × 3.92 µm). Available area is the number of currently unobstructed sites left inside the original fences **after** reserving the candidate cells and two sites of padding on each side. It measures potential additional room for placement of other cells. Die area and mapped cell area stay fixed.

| Candidate | Groups | Cells | Available row area | Worst cell displacement | Longest candidate leaf-to-sink distance |
| --- | ---: | ---: | ---: | ---: | ---: |
| All non-USB groups | 364 | 11,940 | 2.331924 mm² | 81.799 µm | 145.040 µm |
| Pilot ranked by available area | 38 | 1,254 | 0.253133 mm² | 70.007 µm | 137.200 µm |
| Recommended pilot ranked by reset-buffer distance | 40 | 1,318 | 0.255761 mm² | 62.393 µm | 137.200 µm |

All 11,576 leaf-to-sink distances fit their group's existing Manhattan limit. The smallest margin across the full candidate is 53.76 µm. The pilot includes the three still-fenced groups that previously triggered divergence (69, 286 and 324) and group 200, which stopped congestion-driven inflation. Together those four would free only 0.025954 mm². For sizing, 0.25 mm² was chosen as an experimental target. Selecting the highest-yield remaining groups reaches 0.246501 mm² with 37 groups and 0.253133 mm² with 38. The receipt contains the exact group and cell list.

An independent bitmap counted 1,581,649 sites in these fences clear of fixed obstacles, including existing lock padding. Reserving 454,276 padded sites would leave a gross 2.474809 mm² for ordinary cells. The smaller 2.331924 mm² figure above also deducts sites occupied by unrelated movable instances in the saved checkpoint. Neither figure implies a reduction in chip area.

For the area-ranked pilot, a second read-only check projected each signal pin onto its proposed site and row orientation, holding every unrelated pin at its saved location. The resulting distances and HPWL are geometric estimates. Across 1,216 direct reset-buffer output to sink-pin paths, summed Manhattan distance falls from 121,289 to 120,567 µm and the worst rises from 323.884 to 339.079 µm. One individual branch in group 55 grows by 38.803 µm. Across the 2,659 incident signal nets, summed HPWL rises by 0.504%. The source and per-net records are under `build/plan06/reset-site-pilot-risk01/`; the command was `openroad -no_init -python -exit build/plan06/reset-site-pilot-risk01/measure.py`.

The recommended pilot keeps the same four historically implicated groups. It adds the 30 other groups whose longest projected final-buffer-to-reset-pin distance holds or improves, followed by the six with the smallest increases (at most 0.496 µm per group maximum for those six). In the four historical groups the individual group maxima grow by 11.823–15.740 µm. Across the full pilot's 1,278 branches, the longest drops from 242.336 to 240.621 µm, though an individual branch in group 345 grows from 33.743 to 75.731 µm. Estimated HPWL across the pilot's incident signal nets grows by 0.929%. These distances start at the actual last buffer; moving or routing that buffer can change them. Each pilot's before/after figures use its own set of cells.

The recommended group IDs are 69, 200, 286, 324, 54, 275, 105, 174, 181, 318, 22, 291, 62, 12, 171, 289, 11, 195, 117, 301, 17, 161, 15, 239, 322, 345, 66, 311, 356, 198, 149, 125, 178, 357, 128, 206, 203, 183, 278 and 315. The per-pin command is `openroad -no_init -python -exit build/plan06/reset-site-pilot-risk02-minmax/measure.py` after the group ranking input from `build/plan06/reset-site-pilot-risk02/qualify.py`. The pilot receipt SHA-256 is `0e219ea6935d16d4339bf8b4b9780087f920ea1c276a53fa99dce805c64df5f1`.

## Deviations from the brief

This follow-up assessed a candidate change to physical constraints after the D126 trial. The checked rows are in the non-USB manifest. The dedicated USB placement group and prior locked cells were excluded from the candidates.

## Open issues

The row-site estimate does not establish routing, recovery/removal timing, detailed placement legality for the whole chip, or solver convergence. Locking the cells would also prevent subsequent placement from moving them to improve functional timing.

**Trial approved and run under D127.** See the [placement result](PLAN06-reset-pilot.md). The approved procedure follows. Derive a checkpoint from D122 with only those 1,318 placements locked and their 40 exclusive fences removed. Before starting the placer, verify the full DEF difference, site/rail readback, original group distance limits, and all previously fixed cells. Run one incremental placement with D126's solver settings. Check wirelength at the descending 0.71 crossing, normal 0.10 completion for the top and every remaining region, and all geometric output audits including the retired groups. Retain group 345's projected branch growth for the later reset timing check.
