# T44 post-CTS checkpoint

The measured geometry starts from the recorded `handoff-flow01` placement. The repair launcher authenticates that placement and its views. The clock replay authenticates the resulting CTS state, makes the three reviewed BIST/JTAG clock connections and requires the measured ODB hash.

## Prepare the distributed digital map

Run these commands from the repository root in the pinned RTL environment with the T44 handoff mapping, distribution proof, cold-start receipt and assembly present. Supply fresh output directories.

```sh
python tools/physical/reset_distribute.py \
  --map build/t44/handoff01/map --proof build/t44/distribution-formal02/result.json \
  --cold-start build/t44/distribution-start03/result.json --limit 32 \
  --output build/t44/replay-distributed

python tools/physical/chip_prepare.py --map build/t44/replay-distributed \
  --assembly build/t43/chip-elaboration03/design.json \
  --fresh-emit build/t44/handoff01/emit --output build/t44/replay-chip
```

The derivative receipt binds each replicated register to its source and records its immediate loads. The physical endpoint inventory separately traces the intervening buffers.

## Replay the recorded placement

Use the pinned native wafer.space Nix shell at `/work`. The following command verifies the ROM repair inputs and displays the exact LibreLane invocation.

```sh
python hw/top/reference/measurements/t44_checkpoint_repair.py
```

For a clean reproduction of the **same archived placement**, the launcher's `--run` option starts the recorded repair through CTS and retains the original progress and memory guards. The existing CTS run and its reports must be preserved. With the recorded CTS checkpoint already available, run the clock replay directly.

```sh
python hw/top/reference/measurements/t44_checkpoint.py \
  --state build/t44/handoff-flow01/runs/cts03/04-openroad-cts/state_out.json \
  --output build/t44/checkpoint-replay
```

The replay requires the ODB identities and pin/root checks from the original trial. It verifies every record in the generated DEF and both Verilog netlists against the parent and the three authorized edits. The published LibreLane `state_out.json` carries the new ODB, DEF, ordinary netlist, powered netlist and authenticated parent SDC. Omitted views and the hashes of all outputs are listed in `result.json`. Later physical stages should take this state's path as their input. The source-specific reset timing screen is a separate consumer of the ODB.

A new placement requires separate qualification of its clocks, region membership, endpoint fanout and timing. The archived taps and numeric instance identities apply only to this checkpoint.
