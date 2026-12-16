"""Focused tests for placement rules, partial blocks and image reconstruction."""
import json
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

EXPT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXPT/'static_prefill'),str(EXPT),str(EXPT/'persistent_prefill')]
from campaign import private_nodes
from compiler import policy_flags
from graph import Storage
from image_inventory import compare, restore
from intervals import merged, overlap
from ordering import ffn_placement, redundant_input_replicas, stripe_projections


def op(worker, kind, a, b, c, rows, cols, k=0):
    t = [0]*40
    t[1:10] = [worker, 0, kind, a, b, c, rows, cols, k]
    t[10:16] = [k*2, 2, 2, k*2, cols*2, 2]
    t[38] = int(kind == 1)
    return t


def matrix(name, address, rows, cols):
    return dict(name=name,address=address,rows=rows,cols=cols,elem=2,rs=cols*2,cs=2)


class PlacementTests(unittest.TestCase):
    def test_complete_q_tile_required(self):
        q = op(0,1,0,0,0,17,64,64)
        q[16] = 1
        self.assertNotIn('headq', policy_flags('joint',[q]))
        q[7] = 64
        self.assertIn('headq', policy_flags('joint',[q]))
        self.assertIn('budget', policy_flags('static',[q]))
        self.assertNotIn('ffn', policy_flags('static',[q]))
        self.assertIn('ffn',policy_flags('joint',[q]))
        self.assertEqual(policy_flags('joint+role',[q]), policy_flags('joint',[q]) | {'role'})

    def test_projection_stripes_keep_packed_addresses(self):
        items, tasks = [], []
        for n, name in enumerate(('q','k','v')):
            cols = 2048 if name == 'q' else 512
            base = 8192 + n*2**24
            items.append(matrix('prefill.l0.'+name,base,1024,cols))
            for worker in range(16):
                tasks.append(op(worker,1,worker*64*4096,2**30+n*2**25,
                                base+worker*64*cols*2,64,cols,2048))
        cfg = dict(workers=16,hidden=2048,dim=64,kv_heads=8)
        changed, original = stripe_projections(tasks, Storage(items), cfg)
        self.assertEqual(len(changed), 96)
        for i, t in enumerate(changed):
            old = tasks[original[i]]
            self.assertEqual(t[9], old[9])
            self.assertEqual(t[8]*2,old[8])
            self.assertEqual(t[5],old[5]+i%2*t[8]*4096)
            self.assertEqual(t[6],old[6]+i%2*t[8]*2)
        tasks[-1][7] = 1
        unchanged,_ = stripe_projections(tasks, Storage(items), cfg)
        self.assertEqual(unchanged,tasks)

    def test_complete_owner_and_loan_budget(self):
        tasks, inputs, users = [], {}, {}
        items = [matrix('prefill.l0.'+role,(i+1)*2**24,128,width)
                 for i,(role,width) in enumerate((('gate',8192),('up',8192),('swiglu',8192),('down',2048)))]
        for w in range(2):
            pieces = []
            for pair in range(16):
                ids = []
                for k in range(2):
                    ids.append(len(tasks))
                    tasks.append(op(w,1,4096,2**30+k*2**24+pair*2**20,
                                    items[k]['address']+w*2**20+pair*1024,64,512,2048))
                for row in (0,16,32,48):
                    j = len(tasks)
                    t = op(w,2,1024,2048,items[2]['address']+(w*64+row)*16384+pair*1024,16,512)
                    t[16] = 6
                    t[14] = 8192*2  # The 512-column view writes the full Down row pitch.
                    tasks.append(t)
                    pieces.append((j,0))
                    inputs[j] = [(i,0) for i in ids]
            reader = len(tasks)
            tasks.append(op(w,1,items[2]['address']+w*2**20,0,
                            items[3]['address']+w*64*4096,64,2048,8192))
            inputs[reader] = pieces
            for piece in pieces:
                users[piece] = {reader}
        graph = SimpleNamespace(tasks=tasks,inputs=inputs,users=users,storage=Storage(items))
        self.assertEqual(ffn_placement(graph, set()),set())
        self.assertEqual(len(ffn_placement(graph,{'ffn'})),28)
        self.assertEqual(len(ffn_placement(graph,{'ffn','role'})),29)
        self.assertEqual(len(ffn_placement(graph,{'ffn','rolepair'})),30)
        self.assertEqual(len(ffn_placement(graph,{'limit'})),36)
        removed = ffn_placement(graph,{'budget'})
        self.assertEqual(sum(tasks[i][1] == 0 for i in removed),20)
        self.assertEqual(sum(tasks[i][1] == 1 for i in removed),18)
        users[pieces[0]].add(0)
        self.assertEqual(len(ffn_placement(graph,{'budget'})),20)

    def test_skip_only_redundant_replicas(self):
        tasks = [op(worker,1,1024,2048,4096,64,512,2048) for worker in (0,8) for _ in range(16)]
        graph = SimpleNamespace(tasks=tasks,users={(42,0):set(range(32))},
                              outputs={(42,0):('prefill.l0.rms2',(0,4,2048,4096,2,2))})
        self.assertEqual(redundant_input_replicas(graph), {42})
        tasks[3][4] += 128
        self.assertFalse(redundant_input_replicas(graph))

    def test_disjoint_intersections(self):
        self.assertEqual(merged([(0,64),(16,80),(96,160)]),[(0,80),(96,160)])
        self.assertEqual(overlap([(0,80),(96,160)],[(79,97)]),2)

    def test_image_roundtrip_including_zero_and_last_page(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'sub-direct'
            path.mkdir()
            data = bytes(4096)+b'0'*16384+b'\xff'
            (path/'program.bin').write_bytes(struct.pack('<4Q',0,0,0,len(data))+data)
            (path/'manifest.json').write_text(json.dumps({'config':{'hbm_node_mib':1}}))
            private_nodes(path,len(data),1<<20)
            (path/'output.bin').write_bytes(data)
            info = {kind:compare(path,kind) for kind in ('init','out')}
            target = path/'replicated'
            restore(info,target)
            for f in path.glob('hbm_*bin'):
                self.assertEqual(f.read_bytes(), (target/f.name).read_bytes())
            with (path/'hbm_out_node3.bin').open('r+b') as stream:
                stream.seek(-1,2)
                stream.write(b'\x01')
            with self.assertRaisesRegex(ValueError, 'Nonzero padding'):
                compare(path, 'out')


if __name__ == '__main__':
    unittest.main()
