"""Pure front-end checks with a tiny independent causal Prefill graph."""
import json
import os
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

EXPT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXPT/'static_prefill'), str(EXPT), str(EXPT/'persistent_prefill')]
from attention import chains, lower, oracle_tiles
from architecture import PREFILL_ENVIRONMENT
from campaign import private_nodes
from compiler import Compiled
from graph import Dependencies, Storage, read_tasks, schedule
from layout import pack_producers, packed_oracle
from ordering import balance_logits
from program import Program


class StaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.src = Path(cls.temp.name) / 'ref'
        with patch.dict(os.environ, PREFILL_ENVIRONMENT):
            program = Program(managers=1, prompt=65, decode=0, heads=4, kv_heads=2, dim=64,
                              intermediate=512, vocab=128, optimized_dataflow=True,
                              exact_dependencies=True).build()
            program.config.update(ltcm_segments=4, ltcm_prefill_tile_stream=True,
                                  ltcm_prefill_norm_tiles=True, ltcm_prefill_exchanges=True)
            program.save(cls.src)
        cls.manifest = json.loads((cls.src/'manifest.json').read_text())
        cls.cfg = cls.manifest['config']
        cls.st = Storage(cls.manifest['checks'])

    def graph(self):
        _, tasks = read_tasks(self.src/'program.bin')
        return Dependencies(tasks, self.st, self.cfg['workers'])

    def test_spread_and_inline_tail(self):
        g = self.graph()
        original = [t.copy() for t in g.tasks]
        tiles, removed, aliases, counts = lower(g, self.cfg, 'spread')
        self.assertEqual(len(tiles), 8)
        self.assertEqual(list(counts.values()), [2]*4)
        self.assertFalse(removed or aliases)
        for t, old in zip(g.tasks, original):
            self.assertEqual(t[:1]+t[2:], old[:1]+old[2:])
        g = self.graph()
        tiles, removed, aliases, _ = lower(g, self.cfg, 'inline')
        self.assertEqual(len(removed), 16)
        self.assertEqual(len(aliases), 12)
        self.assertEqual(sum(x['rows'] == 1 for x in tiles), 4)
        oracle_tiles(self.src/'golden.bin', tiles)
        for tile in tiles:
            u = g.tasks[tile['update']]
            self.assertEqual(u[6], tile['final'])
            self.assertEqual(u[14], 512)
            self.assertEqual(u[7], tile['rows'])
        g = Dependencies([t for i,t in enumerate(g.tasks) if i not in removed], self.st, 4)
        g.check_coverage(self.cfg, aliases)

    def test_corrupt_oracle_rejected(self):
        g = self.graph()
        tiles = list(chains(g, self.cfg))
        data = bytearray((self.src/'golden.bin').read_bytes())
        data[tiles[-1]['online']] ^= 1
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / 'corrupt'
            target.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'oracle outputs differ'):
                oracle_tiles(target, tiles)

    def test_no_elision_if_another_reader_exists(self):
        g = self.graph()
        tile = next(chains(g, self.cfg))
        g.users[tile['first'], 0].add(tile['readers'][0])
        with self.assertRaisesRegex(ValueError, 'Copy readers'):
            lower(g, self.cfg, 'inline')

    def test_bad_causal_sequence_and_view(self):
        g = self.graph()
        soft = next(t for t in g.tasks if t[3] == 4 and t[21] == 1)
        soft[21] = 0
        with self.assertRaisesRegex(ValueError, 'causal tile'):
            Dependencies(g.tasks, self.st, 4)
        s = self.st.by_name['prefill.l0.attention']
        with self.assertRaisesRegex(ValueError, 'Out-of-bounds'):
            self.st.rectangle((s['address']+s['rs']-4, 2, 64, s['rs'], 2, 2))

    def test_dependencies_and_retirement(self):
        g = self.graph()
        g.add_lanes()
        g.check_schedule(self.src)
        g.check_residency(self.src)
        g.check_tiles(self.src, schedule(self.src))
        reasons = {reason for edges in g.edges for kinds in edges.values() for reason in kinds}
        self.assertTrue({'te', 'sfu', 'RAW', 'KV_commit', 'state'} <= reasons)
        tile = next(chains(g, self.cfg))
        bad = g.tasks + [g.tasks[tile['first']].copy()]
        g = Dependencies(bad, self.st, 4)
        self.assertIn('WAR', g.edges[-1][tile['second']])
        self.assertIn('WAW', g.edges[-1][tile['first']])
        with self.assertRaisesRegex(ValueError, 'Incomplete output|Unexpected overwrite'):
            g.check_coverage(self.cfg, {})

    def test_compiler_roundtrip(self):
        for mode in ('direct', 'spread', 'single', 'inline', 'headq', 'inline+headq', 'qkv+last'):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp, patch.dict(os.environ, PREFILL_ENVIRONMENT):
                target = Path(tmp) / 'run'
                model = Compiled(self.src, mode)
                model.save(target)
                self.assertEqual(read_tasks(target/'program.bin')[1], model.tasks)
                self.assertEqual(len(model.checks), len(self.manifest['checks']))
                if mode == 'direct':
                    for name in ('program.bin','schedule.bin','residency.bin','ltcm_objects.bin'):
                        self.assertEqual((target/name).read_bytes(), (self.src/name).read_bytes())
                if mode.startswith('inline'):
                    self.assertEqual(len(model.manifest['validation_views']), 12)
                if mode == 'single':
                    self.assertEqual(len(model.manifest['validation_views']), 4)
                    self.assertEqual(len(model.tasks), self.manifest['tasks']-8)
                self.assertFalse((target/'program.bin').samefile(self.src/'program.bin'))

    def test_sparse_private_initialization(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'test-direct'
            path.mkdir()
            pages = [bytes([value])*4096 for value in (0, 48, 92, 0, 255)]
            raw = b''.join(pages) + b'last'
            (path / 'program.bin').write_bytes(bytes(32)+raw)
            private_nodes(path, len(raw), 8192)
            for node in range(4):
                a, b = (path / f'hbm_{kind}_node{node}.bin' for kind in ('init','out'))
                self.assertFalse(a.samefile(b))
                self.assertEqual(a.read_bytes(), b.read_bytes())
                self.assertEqual(a.stat().st_size, 8192)
                self.assertEqual(a.read_bytes()[:4096], pages[node])
            self.assertEqual((path/'hbm_out_node1.bin').read_bytes()[4096:4100], b'last')

    def test_lm_covers_every_tile(self):
        cfg = dict(vocab=128256, workers=16, hidden=2048)
        st = Storage([dict(name='lm_head', address=4096, rows=128256, cols=2048, rs=4096, cs=2, elem=2),
                      dict(name='prefill.logits', address=536870912, rows=1, cols=128256, rs=256512, cs=2, elem=2)])
        jobs = []
        for i in range(32):
            t = [0]*40
            t[1], t[3], t[6], t[7], t[9], t[13], t[15], t[31], t[38] = (
                i%16, 1, 536870912, 1, 2048, 4096, 2, 5, 1)
            jobs.append(t)
        balance_logits(jobs, st, cfg)
        cursor = 0
        totals = [0]*16
        for t in jobs:
            self.assertEqual((t[5], t[6]), (4096+cursor*4096, 536870912+cursor*2))
            self.assertTrue(t[8] <= 4096 and t[8]%64 == 0)
            cursor += t[8]
            totals[t[1]] += t[8]
        self.assertEqual(cursor, 128256)
        self.assertEqual(max(totals)-min(totals), 64)


if __name__ == '__main__':
    unittest.main()
