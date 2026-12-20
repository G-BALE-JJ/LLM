"""Nangate45 ECO for the FULLY_PIPELINED access frontend. Recheck the resulting netlist with STA."""
import re
import sys
from pathlib import Path

lib, source, paths, dest = map(Path, sys.argv[1:5])
threshold = float(sys.argv[5])
net = source.read_text()
areas = {name: float(area) for name, area in re.findall(
    r'\n  cell \((\w+)\) \{.*?\barea\s*:\s*([.0-9]+)', lib.read_text(), re.S)}
ports = set(re.findall(r'^  input (?:\[.*?\] )?(\w+);', net, re.M))
buffers = []

def delay_input(m):
    # Isolate port-to-D paths that otherwise have no cell delay at all.
    if m[1].split('[')[0] not in ports:
        return m[0]
    i = len(buffers)
    buffers.append(f'  wire hold_{i};\n  BUF_X1 hold_buf_{i} (.A({m[1]}), .Z(hold_{i}));')
    return f'.D(hold_{i})'

net = re.sub(r'\.D\((\w+(?:\[\d+\])?)\)', delay_input, net)
changes = {}
for path in paths.read_text().split('Startpoint:')[1:]:
    slack = float(re.search(r'([-0-9.]+)\s+slack \(', path)[1])
    if slack >= 0.045:
        continue
    for cap, slew, delay, inst, cell in re.findall(
            r'^ +([.0-9]+) +([.0-9]+) +([.0-9]+) +[.0-9]+ [v^] (\w+)/\w+ \((\w+_X\d+)\)', path, re.M):
        kind, strength = cell.rsplit('_X',1)
        nxt = f'{kind}_X{2*int(strength)}'
        if not kind.startswith('DFF') and nxt in areas and float(cap) >= threshold*int(strength):
            changes[inst] = nxt

def size(m):
    return f'  {changes.get(m[2],m[1])} {m[2]} ('

net = re.sub(r'^  (\w+_X\d+) (\w+) \(', size, net, flags=re.M)
net = net.replace('endmodule', '\n'.join(buffers)+'\nendmodule')
area = sum(areas[cell] for cell in re.findall(r'^  (\w+_X\d+) \w+ \(', net, re.M))
print(f'Inserted {len(buffers)} buffers and resized {len(changes)} drivers. Area {area:.3f} um2')
dest.write_text(net)
