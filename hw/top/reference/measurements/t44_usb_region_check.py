"""Independently check USB regional reset copies against their unchanged mapped parent."""
from collections import Counter, defaultdict
from functools import lru_cache

from tools.timing.usb_async import boolean_function


ASYNC = {'RN', 'SETN', 'SN'}
BOUND = 32
PREFIX = 'gf180mcu_fd_sc_mcu7t5v0__'
GATES = {'buf', 'inv', 'nand2', 'nand3', 'nor2', 'and2'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def family(cell):
    return cell['type'].removeprefix(PREFIX).rsplit('_', 1)[0]


def scalar(cell, pin):
    bit, = cell['connections'][pin]
    return bit


def index(cells):
    drive, loads = {}, defaultdict(list)
    for name, cell in cells.items():
        for pin, bits in cell['connections'].items():
            for bit in bits:
                if cell['port_directions'][pin] == 'output':
                    require(bit not in drive, f'Duplicate driver {bit}')
                    drive[bit] = (name, pin)
                else:
                    loads[bit].append((name, pin))
    return drive, loads


def validate(parent, changed, rows, origins, pairs, funcs):
    """For every async sink, trace backward through physical gates to each actual release FF."""
    a, b = parent['cells'], changed['cells']
    require(parent.keys() == changed.keys() and all(parent[k] == changed[k] for k in parent if k != 'cells'),
            'Changed module properties, aliases or public interface')
    require(set(b) == set(a) | set(origins) and not (origins.keys() & a.keys()), 'Unaccounted cells')
    ff = {g['leaf']: g['source'] for g in rows}
    require(len(ff) == len(rows), 'Duplicate physical leaf')
    from_cells, _ = index(a)
    to_cells, loads = index(b)
    for name, origin in origins.items():
        clone, old = b[name], a[origin]
        require({k:v for k,v in clone.items() if k != 'connections'} ==
                {k:v for k,v in old.items() if k != 'connections'}, f'Clone changed master or attributes: {name}')
        if name in ff:
            require(origin == ff[name] and funcs.get(('__reset_ff__',old['type'])), 'Unqualified reset FF')
            require(set(clone['connections']) == {'Q','D','RN','CLK'} and
                    all(clone['connections'][p] == old['connections'][p] for p in ('D','RN','CLK')),
                    f'Foreign D, clock or async reset at {name}')
        else:
            require(family(old) in GATES, 'Unsupported clone')
    actual = defaultdict(set)

    @lru_cache(None)
    def ancestors(bit):
        if bit not in to_cells:
            return frozenset()
        name, pin = to_cells[bit]
        if name in ff:
            require(pin == 'Q', 'Unexpected release output')
            return frozenset([name])
        cell = b[name]
        if family(cell) not in GATES:
            return frozenset()
        return frozenset().union(*(ancestors(s) for p,bs in cell['connections'].items()
                                   if cell['port_directions'][p]=='input' for s in bs))

    for n, c in b.items():
        for p in c['connections'].keys() & ASYNC:
            owners = ancestors(scalar(c,p))
            require(len(owners) <= 1, f'Multiple regional owners: {n}/{p}')
            for leaf in owners:
                actual[leaf].add((n,p))
    require(all(len(v) <= BOUND for v in actual.values()), 'Hidden excess regional async fanout')
    declared = set()
    for g in rows:
        group = set(map(tuple,g['sinks']))
        require(actual[g['leaf']] == group and group and len(group)==len(g['sinks']), 'Incorrect emitted membership')
        require(not group & declared, 'Duplicate async sink')
        declared.update(group)
        for pair in pairs:
            require(not group.intersection(pair) or pair <= group, 'Separated reset synchronizer')
    # A moved signal may enter only matching async pins through the explicitly
    # cloned gates. In particular, no unused clone nor functional connection is hidden.
    for n in origins:
        cell = b[n]
        outpin, = [p for p,d in cell['port_directions'].items() if d=='output']
        users = loads[scalar(cell,outpin)]
        require(users and all(u in declared or u[0] in origins for u in users), f'Foreign copy load: {n}')

    def is_identity(cell, pin):
        expression = funcs[(cell['type'],pin)]
        return not boolean_function(expression, {'I':False}) and boolean_function(expression, {'I':True})

    @lru_cache(None)
    def equivalent(old, new):
        if old == new:
            return True
        if old not in from_cells or new not in to_cells:
            return False
        old_n, p = from_cells[old]
        old_c = a[old_n]
        if family(old_c)=='buf':
            return is_identity(old_c,p) and equivalent(scalar(old_c,'I'),new)
        n, q = to_cells[new]
        if origins.get(n) != old_n or p != q:
            return False
        if n in ff:
            return True  # Identical physical D/CLK/RN, master and initial assertion verified above.
        if (old_c['type'],p) not in funcs:
            return False
        return all(equivalent(scalar(old_c,i),scalar(b[n],i)) for i,d in old_c['port_directions'].items()
                   if d=='input')

    for n, old_c in a.items():
        c = b[n]
        require(old_c.keys()==c.keys() and all(old_c[k]==c[k] for k in c if k!='connections'),
                f'Original cell changed: {n}')
        for pin, bits in old_c['connections'].items():
            if bits != c['connections'][pin]:
                require((n,pin) in declared and pin in ASYNC and equivalent(scalar(old_c,pin),scalar(c,pin)),
                        f'Changed pin function: {n}/{pin}')
    return dict(endpoints=len(declared), leaves=len(ff), maximum=max(map(len,actual.values())),
                new_cells=dict(Counter(family(b[n]) for n in origins)), class_b_pairs=sum(bool(p & declared) for p in pairs))
