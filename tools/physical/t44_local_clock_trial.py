"""Single ODB-only T44 skew trial on the measured falling-edge handoff candidate."""
import argparse
import hashlib
import json
from pathlib import Path
import time

import odb


ROOT = Path('/work/build/t44')
BASE = ROOT / 'handoff-flow01/runs/cts03/04-openroad-cts'
ODB_SHA = 'e51eb0d0044a18bdfb4145df3fefb5bc66007a72976c1781e44c287393a236f0'
PREFIX = 'i_chip_core.soc.'
LIB = 'gf180mcu_fd_sc_mcu7t5v0__'
BIST_ROOT = PREFIX + 'clocks.executor.gate.cell_0.cell_0/Q'
TCK_ROOT = r'inputs\[3\].pad/Y'
BIST_TAP = 'clkbuf_4_8_0_' + PREFIX + 'status_mainLevel_regs'
TCK_TAP = 'clkbuf_2_3__f_' + PREFIX + 'pins_inactive_jtagTck'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def clock_chain(net):
    """Terminate at the first non-clock-buffer pin. Never cross the gate."""
    chain = []
    while True:
        drivers = [t for t in net.getITerms() if str(t.getIoType()) == 'OUTPUT']
        if len(drivers) != 1 or net.getBTerms():
            raise ValueError('Ambiguous clock driver: ' + net.getName())
        driver, = drivers
        inst = driver.getInst()
        pin = driver.getMTerm().getName()
        identity = inst.getName() + '/' + pin
        if identity in chain:
            raise ValueError('Clock loop: ' + identity)
        chain.append(identity)
        if inst.getMaster().getName() not in {LIB + 'clkbuf_8', LIB + 'clkbuf_16'}:
            return chain
        assert pin == 'Z'
        net = inst.findITerm('I').getNet()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    start = time.monotonic()
    out = args.output.resolve()
    out.relative_to(ROOT)
    state = BASE / 'state_out.json'
    original = Path(json.loads(state.read_text())['odb'])
    assert digest(original) == ODB_SHA
    db = odb.dbDatabase.create()
    odb.read_db(db, str(original))
    block = db.getChip().getBlock()
    changes = []
    validated = []
    for name, cell, pin, target, root in (
        ('_218983_', 'dffrnq_1', 'CLK', BIST_TAP, BIST_ROOT),
        ('_218986_', 'dffrnq_2', 'CLK', BIST_TAP, BIST_ROOT),
        ('_235100_', 'dffnrnq_4', 'CLKN', TCK_TAP, TCK_ROOT),
    ):
        inst = block.findInst(PREFIX + name)
        assert inst.getMaster().getName() == LIB + cell
        port = inst.findITerm(pin)
        old = port.getNet()
        tap = block.findInst(target).findITerm('Z').getNet()
        before = clock_chain(old)
        after = clock_chain(tap)
        assert before[-1] == after[-1] == root and old.getName() != tap.getName()
        if root == BIST_ROOT:
            assert after[0] in before
        else:
            launch = block.findInst(PREFIX + '_235072_')
            assert after[0] in clock_chain(launch.findITerm('CLKN').getNet())
        changes.append(dict(sink=inst.getName()+'/'+pin, before=old.getName(),
                            after=tap.getName(), old_clock=before, new_clock=after))
        validated.append((port, tap))
    out.mkdir(exist_ok=False)
    for port, tap in validated:
        port.disconnect()
        port.connect(tap)
        assert port.getNet().getName() == tap.getName()
    candidate = out / 'chip_top.odb'
    odb.write_db(db, str(candidate))
    assert digest(original) == ODB_SHA
    # Standalone measurement state. Do not advertise stale baseline NL/DEF.
    (out / 'state_out.json').write_text(json.dumps(dict(odb=str(candidate)), indent=2)+'\n')
    result = dict(baseline=ODB_SHA, candidate=digest(candidate), state=digest(state),
                  generator=digest(Path(__file__)), connections=changes,
                  seconds=time.monotonic()-start)
    (out / 'trial.json').write_text(json.dumps(result, indent=2)+'\n')
    print(result['candidate'])


if __name__ == '__main__':
    main()
