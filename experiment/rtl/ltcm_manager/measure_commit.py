"""Extract final mapped cell counts and STA endpoints, and check traced stream handshakes."""
import argparse
from collections import Counter
import csv
from pathlib import Path
import re
import sys


def mapped(path):
    log = (path/'timing.log').read_text()
    net = (path/'mapped.v').read_text()
    cells = Counter(re.findall(r'^  (\w+_X\d+) \w+ \(', net, re.M))
    flops = sum(n for name, n in cells.items() if 'DFF' in name)

    def signal(inst):
        match = re.search(r'DFF_X\d+ '+re.escape(inst)+r' \([^;]*?\.Q\((.*?)\),', net)
        return match[1].replace('\\', '') if match else inst

    def value(regex):
        return float(re.search(regex, log, re.M)[1])

    setup, hold = log.split('Path Type: min')
    for endpoint in re.findall(r'^  (\w+)/D$', log, re.M):
        if not re.search(r"DFF_X\d+ "+endpoint+r" \([^;]*?\.D\(1'h[01]\)", net):
            raise ValueError(f'Unconstrained variable D input {endpoint}')
    if 'Error:' in log or not flops:
        raise ValueError(path)
    return dict(case=path.name, cells=sum(cells.values()), registers=flops, combinational=sum(cells.values())-flops,
                area_um2=re.search(r'Area ([\d.]+)', (path/'sizing_area.log').read_text())[1],
                setup_ns=value(r'^worst slack ([-.\d]+)'), hold_ns=re.search(r'([-.\d]+)\s+slack \(', hold)[1],
                tns_ns=value(r'^tns ([-.\d]+)'), arrival_ns=value(r'^\s+([.\d]+) +data arrival time'),
                start=signal(re.search(r'Startpoint: (\S+)', setup)[1]),
                end=signal(re.search(r'Endpoint: (\S+)', setup)[1]))


def waveform(path):
    # Inputs sampled before the rising edge, registered outputs after it.
    names = 'clk rst_n pin_valid pin_ready reserve_ready reserve_valid grant_valid put_response p_valid'.split()
    ids, state = {}, {}
    pins, reserves, writes, grants = [], [], [], []
    high = False
    with path.open() as f:
        for line in f:
            words = line.split()
            if not words:
                continue
            if words[0] == '$var' and words[4] in names:
                ids[words[3]] = words[4]
            elif line.startswith('#'):
                if high and state['rst_n']:
                    if state['put_response'] != prev:
                        writes.append(cycle)
                    if state['grant_valid'] and not grant:
                        grants.append(cycle)
                    if state['p_valid'] != ((valid << 1) & 31) | fire:
                        raise ValueError(f'valid chain at {cycle}')
                t = int(line[1:])
                high = t % 1000 == 500
                if high and state['rst_n']:
                    cycle = t // 1000
                    prev, valid, grant = state['put_response'], state['p_valid'], state['grant_valid']
                    fire = state['pin_valid'] & state['pin_ready']
                    if fire:
                        pins.append(cycle)
                    if state['reserve_valid'] and state['reserve_ready']:
                        reserves.append(cycle)
            elif line[0] in '01b':
                key = words[1] if line[0]=='b' else words[0][1:]
                if key in ids:
                    state[ids[key]] = int(words[0][1:], 2) if line[0]=='b' else int(line[0])
    if not pins or writes != [n+5 for n in pins]:
        raise ValueError('Unexpected issue-to-enqueue latency')
    return dict(case=path.parent.parent.name, accepted=len(pins), enqueued=len(writes),
                pin_latency=writes[0]-pins[0], min_pin_ii=min(b-a for a,b in zip(pins,pins[1:])),
                single_grant=grants[0]-reserves[0], single_ii=reserves[1]-reserves[0])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='+')
    parser.add_argument('--vcd', action='store_true')
    args = parser.parse_args()
    data = list(map(waveform if args.vcd else mapped, args.paths))
    writer = csv.DictWriter(sys.stdout, fieldnames=data[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(data)
