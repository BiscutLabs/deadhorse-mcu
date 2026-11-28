"""T44-only replacement for the repair call on the authenticated ROM-bit-17 placement."""
import hashlib
from pathlib import Path

import click
from librelane.__main__ import cli
from librelane.flows import Flow
from librelane.steps import Step, openroad


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@Step.factory.register()
class RomRepair(openroad.RepairDesignPostGPL):
    id = 'T44.RomRepair'

    def get_script_path(self):
        upstream = Path(super().get_script_path()).resolve()
        if digest(upstream) != 'c06d68c05ba1e62ae249447b85df1e8421cea2ae22e43785a4e7d096c8e1728f':
            raise ValueError('Pinned LibreLane repair script mismatch')
        hook = Path(__file__).with_suffix('.tcl').resolve()
        script = Path(self.step_dir) / 't44-repair.tcl'
        script.write_text(f'source {{{hook}}}\nsource {{{upstream}}}\n')
        return str(script)


@Flow.factory.register('T44RomRepair')
class T44RomRepair(Flow.factory.get('Chip').Substitute({'OpenROAD.RepairDesignPostGPL': RomRepair})):
    pass


if __name__ == '__main__':
    option = next(opt for opt in cli.params if opt.name == 'flow_name')
    option.type = click.Choice(Flow.factory.list(), case_sensitive=False)
    cli()
