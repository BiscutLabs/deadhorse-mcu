"""Build sampling simulation fixtures from fresh production HDL, without proof archives."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent/'formal'))
from packet_decompose import ROOT, digest, execute, save
from sampling import attach
from sampling_witness import instrument, mutate


def read_model(directory, top, sources):
    if not sources:
        raise ValueError(f'Missing {top} sources')
    model = directory / 'model.json'
    script = directory / 'read.ys'
    script.write_text(f'read_slang --top {top} ' + ' '.join(map(str, sources)) +
                      f'\nprep -top {top} -flatten\nwrite_json {model}\n')
    execute(['yosys', '-Q', '-T', '-s', str(script)], directory / 'read.log').check_returncode()
    return json.loads(model.read_text())


def prepare(engine, output):
    engine.relative_to(ROOT / 'build')
    output.relative_to(ROOT / 'build')
    output.mkdir(parents=True, exist_ok=False)
    sources = sorted(engine.glob('*.sv')) + sorted(engine.glob('*.v'))
    model = read_model(output, 'UsbEngine', sources)
    roles = ('lookahead', 'outputs', 'spacing', 'covers')
    commands = [f'runMain deadhorse.usb.EmitUsbSampling {output/role}/hdl {role}' for role in roles]
    execute([sys.executable, 'tools/sbt.py', *commands], output / 'emit.log', 600).check_returncode()
    for role in roles:
        directory = output / role
        hdl = sorted((directory/'hdl').glob('*.sv'))
        sources.extend(hdl)
        model, _ = attach(model, read_model(directory, 'UsbSampling', hdl), role+'.')
    observed, predicates = instrument(model)
    fixtures = {}
    for scenario in ('positive', 'lookahead', 'outputs', 'spacing', 'outputs-phase', 'spacing-phase'):
        case = output / scenario
        case.mkdir(exist_ok=True)
        design = observed if scenario == 'positive' else mutate(observed, scenario)[0]
        save(case/'simulation-model.json', design)
        hdl = case / 'UsbSamplingEngine.v'
        script = case / 'export.ys'
        script.write_text(f'read_json {case}/simulation-model.json\nhierarchy -check -top UsbEngine\n'
                          f'techmap\nopt_clean\ncheck -assert\nrename UsbEngine UsbSamplingEngine\n'
                          f'write_verilog -noattr {hdl}\n')
        execute(['yosys', '-Q', '-T', '-s', str(script)], case / 'export.log').check_returncode()
        fixtures[str(hdl)] = digest(hdl)
    save(output/'result.json', dict(status='pass', scope='Simulation models only', predicates=predicates,
                                    sources={str(p):digest(p) for p in sources}, fixtures=fixtures))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    prepare(args.engine.resolve(), args.output.resolve())
