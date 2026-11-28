"""Bounded physical copies of already-present reset-distribution state.

This does not insert latency or grant a timing exception. The caller must bind
the selected cells to the proved production ResetDistribution instances before
using it. Every connection is recovered exactly by collapsing copies back to
their original state (never to that state's parent reset).
"""
import copy
from collections import defaultdict

CELL = 'gf180mcu_fd_sc_mcu7t5v0__dffrnq_1'


def fanout(module):
    result = defaultdict(list)
    for name, cell in module['cells'].items():
        for pin, direction in cell['port_directions'].items():
            if direction == 'input':
                for index, bit in enumerate(cell['connections'][pin]):
                    result[bit].append((name, pin, index))
    return result


def qualify(module, names):
    """Only positive-edge, zero-reset pipeline state; caller binds source."""
    if not names or len(names) != len(set(names)):
        raise ValueError('Missing or duplicate distribution identities')
    drivers = defaultdict(list)
    for name, cell in module['cells'].items():
        for pin, direction in cell['port_directions'].items():
            if direction == 'output':
                for bit in cell['connections'][pin]:
                    drivers[bit].append((name, pin))
    for name in names:
        cell = module['cells'].get(name, {})
        ports = cell.get('connections', {})
        if (cell.get('type') != CELL or set(ports) != {'D', 'Q', 'CLK', 'RN'}
                or any(len(bits) != 1 for bits in ports.values())
                or not all(isinstance(ports[p][0], int) for p in ('Q', 'CLK', 'RN'))
                or cell.get('parameters')
                or cell.get('port_directions') != {'D': 'input', 'Q': 'output', 'CLK': 'input', 'RN': 'input'}):
            raise ValueError('Unqualified distribution state: ' + name)
        selected_outputs={module['cells'][n]['connections']['Q'][0] for n in names}
        if ports['D']!=['1'] and ports['D'][0] not in selected_outputs:
            raise ValueError('Distribution D is not a certified preceding stage')
        if drivers[ports['Q'][0]] != [(name, 'Q')]:
            raise ValueError('Ambiguous distribution driver: ' + name)
        if any(ports['Q'][0] in p['bits'] for p in module['ports'].values()):
            raise ValueError('Distribution state has external port loads')
        if any(ports['Q'][0] in c['connections'][p] for c in module['cells'].values()
               for p,d in c['port_directions'].items() if d=='inout'):
            raise ValueError('Distribution state has inout loads')


def replicate(module, names, limit=64):
    if type(limit) is not int or not 32 <= limit <= 64:
        raise ValueError('Distribution group bound must be 32..64')
    qualify(module, names)
    result = copy.deepcopy(module)
    allbits = [b for cell in module['cells'].values() for bits in cell['connections'].values()
               for b in bits if isinstance(b, int)]
    allbits += [b for net in [*module['ports'].values(), *module['netnames'].values()]
                for b in net['bits'] if isinstance(b, int)]
    nextbit = max(allbits) + 1
    copies = []
    # Process leaves first. Copying them adds loads to their parents; processing
    # a parent afterwards partitions those loads without adding a release edge.
    pending = set(names)
    ordered = []
    while pending:
        outputs = {module['cells'][n]['connections']['Q'][0]: n for n in pending}
        parents = {outputs.get(module['cells'][n]['connections'][p][0])
                   for n in pending for p in ('RN','D')}
        leaves = sorted(pending - parents)
        if not leaves:
            raise ValueError('Distribution stage cycle')
        ordered.extend(leaves)
        pending.difference_update(leaves)
    for original in ordered:
        q = result['cells'][original]['connections']['Q'][0]
        targets = sorted(fanout(result)[q])
        for offset in range(limit, len(targets), limit):
            group = targets[offset:offset + limit]
            name = 'reset_leaf_copy_' + str(len(copies))
            alias = name + '_q'
            if any(n in result['cells'] or n in result['netnames'] for n in (name,alias)):
                raise ValueError('Reset copy name collision')
            bit = nextbit; nextbit += 1
            cell = copy.deepcopy(result['cells'][original])
            cell['connections']['Q'] = [bit]
            cell['attributes'] = dict(cell.get('attributes', {}), reset_copy_of=original)
            result['cells'][name] = cell
            result['netnames'][alias] = dict(hide_name=0, bits=[bit], attributes={})
            for sink, pin, index in group:
                result['cells'][sink]['connections'][pin][index] = bit
            copies.append(dict(name=name, original=original, q=bit, targets=group))
    verify(module, result, names, copies, limit)
    return result, copies


def verify(original, candidate, names, copies, limit=64):
    if type(limit) is not int or not 32<=limit<=64:
        raise ValueError('Distribution group bound must be 32..64')
    qualify(original, names)
    if len({r['name'] for r in copies}) != len(copies):
        raise ValueError('Duplicate reset copy')
    if set(candidate['cells']) != set(original['cells']) | {r['name'] for r in copies}:
        raise ValueError('Unexpected added/removed cells')
    collapsed = copy.deepcopy(candidate)
    substitutions = {}
    original_bits={b for c in original['cells'].values() for bs in c['connections'].values() for b in bs}
    original_bits.update(b for n in [*original['ports'].values(),*original['netnames'].values()] for b in n['bits'])
    candidate_drivers=defaultdict(list)
    for name,cell in candidate['cells'].items():
        for pin,direction in cell['port_directions'].items():
            if direction=='output':
                for b in cell['connections'][pin]:candidate_drivers[b].append((name,pin))
    if any(len(ds)!=1 for ds in candidate_drivers.values()):
        raise ValueError('Multiple candidate drivers')
    for row in copies:
        if row['original'] not in names:
            raise ValueError('Copy of unqualified state')
        targets=list(map(tuple,row['targets']))
        if not targets or len(targets)!=len(set(targets)):
            raise ValueError('Missing or duplicated copy load partition')
        cell = candidate['cells'][row['name']]
        if cell.get('attributes',{}).get('reset_copy_of')!=row['original']:
            raise ValueError('Wrong copy metadata')
        if (type(row['q']) is not int or row['q'] in original_bits
                or cell['connections']['Q'] != [row['q']] or row['q'] in substitutions):
            raise ValueError('Wrong/ambiguous copy Q')
        substitutions[row['q']] = original['cells'][row['original']]['connections']['Q'][0]
    def collapse(bits):
        return [substitutions.get(b, b) for b in bits]
    loads = fanout(candidate)
    for row in copies:
        cell = copy.deepcopy(candidate['cells'][row['name']])
        cell['connections'] = {p: collapse(bs) for p, bs in cell['connections'].items()}
        cell['attributes'].pop('reset_copy_of', None)
        if cell != original['cells'][row['original']]:
            raise ValueError('Changed copy transition/clock/reset: ' + row['name'])
        # Parent replication may redirect a child's RN; after collapse the
        # complete original topology must still be recovered below.
        if set(map(tuple, row['targets'])) != set(loads[row['q']]):
            raise ValueError('Wrong copy load partition')
        del collapsed['cells'][row['name']]
        alias = collapsed['netnames'].pop(row['name']+'_q', None)
        if alias != dict(hide_name=0, bits=[row['q']], attributes={}):
            raise ValueError('Wrong copy alias')
    for cell in collapsed['cells'].values():
        cell['connections'] = {p: collapse(bs) for p, bs in cell['connections'].items()}
    # External ports and original aliases are never redirected to a new copy.
    if collapsed != original:
        raise ValueError('Original graph not recovered exactly')
    for name in [*names, *(r['name'] for r in copies)]:
        q = candidate['cells'][name]['connections']['Q'][0]
        if len(loads[q]) > limit:
            raise ValueError('Distribution fanout exceeds bound')
    return dict(status='pass', copies=len(copies), bound=limit,
                invariant='Identical D/CLK/RN and zero-reset cell; copies equal their original state after common reset, by induction over asynchronous assertion and clock edges.',
                scope='Digital equality and exact pin partition only; caller must authenticate source instances and Liberty, then check physical timing, pulse propagation and electrical loads.')
