"""Static relocation preserves data and exact descriptors, including a displaced hole."""
from pathlib import Path
from random import Random
import struct
import sys
import tempfile
import unittest

EXPERIMENT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXPERIMENT/'static_prefill'),str(EXPERIMENT)]
from graph import read_tasks
from lm_placement import copy_ranges, verify_bytes, move_descriptors
from paired_bound import paired_bound
from ffn_planner import exhaustive
from cohort_analysis import retired_prefix


class Relocation(unittest.TestCase):
    def test_every_byte_and_hole(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp)/'source'
            output = Path(tmp)/'placed'
            m=dict(old=256,new=1024,length=128,old_size=720,new_size=1152)
            original.write_bytes(Random(0).randbytes(720))
            copy_ranges(original,output,m)
            verify_bytes(original,output,m)
            a,b=original.read_bytes(),output.read_bytes()
            self.assertEqual(b[:256],a[:256])
            self.assertEqual(b[256:384],bytes(128))
            self.assertEqual(b[384:720],a[384:])
            self.assertEqual(b[720:1024],bytes(304))
            self.assertEqual(b[1024:],a[256:384])
            with output.open('r+b') as stream:
                stream.seek(261)
                stream.write(b'X')
            with self.assertRaisesRegex(ValueError,'Relocation'):
                verify_bytes(original,output,m)

    def test_only_packed_lm_input_moves(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp)/'source'
            output = Path(tmp)/'placed'
            m=dict(old=4096,new=32768,length=16384,old_size=24576,new_size=49152)
            header = (0x4859425249443031,16,3,m['old_size'])
            t = [[0]*40 for _ in range(3)]
            for j in (1,2):
                t[j][5]=4096+(j-1)*8192
                t[j][8],t[j][9],t[j][13],t[j][31],t[j][38]=64,64,128,5,1
            original.write_bytes(struct.pack('<4Q',*header)+Random(8).randbytes(m['old_size'])+
                                 b''.join(struct.pack('<40Q',*x) for x in t))
            move_descriptors(t,m)
            copy_ranges(original,output,m,header,t)
            _,old=read_tasks(original)
            h,changed=read_tasks(output)
            self.assertEqual(h[3],m['new_size'])
            verify_bytes(original,output,m,32)
            self.assertEqual(changed[0],old[0])
            self.assertEqual([r[5] for r in changed],[0,32768,40960])
            old[1][38]=0
            with self.assertRaises(ValueError):
                move_descriptors(old,m)

    def test_prefix_excludes_concurrent_retirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            timeline=path/'trace.csv.tasks.csv'
            header='task,retire_cycle\n3,2\n4,8\n'
            timeline.write_text(header+'6,9\n')
            a=retired_prefix(path,9)
            self.assertEqual(a[0],2)
            timeline.write_text(header+'1,10\n')
            self.assertEqual(a,retired_prefix(path,9))
            timeline.write_text(header.replace('4,8','4,7')+'1,10\n')
            self.assertNotEqual(a,retired_prefix(path,9))


class BoundedSearch(unittest.TestCase):
    def test_bound_brackets_exhaustive(self):
        rng=Random(19)
        for _ in range(20):
            costs=[[dict(end=rng.randrange(100,170),saving=rng.randrange(1,35))
                    for _ in range(5)] for _ in range(2)]
            b=paired_bound(costs,2)
            best,_=exhaustive(costs,2)
            self.assertLessEqual(b['score'],best)
            self.assertGreaterEqual(b['upper'],best)
            if b['certified']:
                self.assertEqual(b['score'],best)

    def test_independent_objectives_can_win_when_partners_differ(self):
        left = [dict(end=100,saving=25),dict(end=180,saving=35)]
        right = [dict(end=180,saving=30),dict(end=100,saving=10)]
        b=paired_bound([left,right],1)
        self.assertFalse(b['certified'])
        self.assertEqual(exhaustive([left,right],1)[0],65)
        self.assertEqual(b['score'],35)
        self.assertEqual(b['upper'],65)
