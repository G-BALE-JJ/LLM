"""Generate a conceptual two-worker example. No simulation data required."""
from pathlib import Path

ink, gray, teal, orange = '#142e44', '#475e70', '#00786b', '#b74d19'
svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="480" viewBox="0 0 1160 480">',
       '<title>Two workers waiting to start shared work. A local improvement can delay the group.</title>',
       '<rect width="1160" height="480" fill="#fff"/>',
       '<g font-family="DejaVu Sans, sans-serif">']

def label(x, y, s, size=17, color=ink, weight=400, anchor='start'):
    svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{s}</text>')

def line(x, y, end, ey, stroke, dash='none', width=1.5):
    svg.append(f'<line x1="{x}" x2="{end}" y1="{y}" y2="{ey}" stroke="{stroke}" stroke-width="{width}" stroke-dasharray="{dash}"/>')

label(30, 40, 'When should a leader spill a local tile?', 27, ink, 700)
label(30, 74, 'Same decision in both cases. The leader becomes ready 4 cycles earlier. Extra DMA delays its peer by 2 cycles.', 17, gray)
line(580, 106, 580, 398, '#d9e2e9')
for x, title, peer in [(30, 'A    Peer has enough slack', 5), (600, 'B    Peer is already critical', 11)]:
    label(x, 130, title, 22, ink, 700)
    base, step = x+151, 25
    old, new = max(10, peer), max(6, peer+2)
    accent = teal if new < old else orange
    for i, (name, t) in enumerate([('Leader', 10), ('Peer', peer), ('Leader', 6), ('Peer', peer+2)]):
        y = 179 + 35*i + (28 if i>1 else 0)
        color = gray if i < 2 else accent
        if not i%2:
            label(x, y+23, 'Keep' if i==0 else 'Spill', 17, color, 700)
        label(base-14, y+6, name, 16, ink, 400, 'end')
        line(base, y, base+t*step, y, color, width=21)
        label(base+t*step-6, y+5, str(t), 14, '#ffffff', 700, 'end')
        if i%2:
            sync = base + max(t, 6 if i>1 else 10)*step
            line(sync, y-54, sync, y+18, ink, '4 3')
    line(base, 340, base+14*step, 340, gray)
    for j in range(0, 15, 2):
        line(base+j*step, 340, base+j*step, 346, gray)
        label(base+j*step, 365, str(j), 14, gray, 400, 'middle')
    label(x, 365, 'Time (cycles)', 15, gray)
    label(x, 400, f'Group ready at {old} → {new} cycles   ({new-old:+d} cycles)', 20, accent, 700)
line(30, 420, 1130, 420, '#cbd5de')
label(30, 453, 'Illustrative timings only. Dashed lines mark the last input-ready event. Other resources are assumed available.', 16, gray)
svg.append('</g></svg>')
Path(__file__).with_suffix('.svg').write_text('\n'.join(svg)+'\n')
