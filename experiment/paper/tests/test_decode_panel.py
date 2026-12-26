"""Check grouping, mask inputs and exact existing per-head dependencies."""
from pathlib import Path
import tempfile
import unittest

from experiment.paper.decode_panel import describe, lower
from experiment.paper.mixed import add_phase_dependencies
from experiment.paper.planner import expose_core
from experiment.paper.registry import read


class DecodePanelTests(unittest.TestCase):
    def test_tile_and_context_boundaries(self):
        expose_core()
        from program import Program
        from dataflow_plan import plan
        from graph import schedule

        for prompt in (62,63,64,766,767,768,769):
            with self.subTest(prompt=prompt), tempfile.TemporaryDirectory() as tmp:
                p = Program(prompt=prompt,decode=1,layers=1,heads=4,kv_heads=1,
                            intermediate=64,vocab=16).build()
                p.save(Path(tmp))
                manifest = read(Path(tmp)/'manifest.json')
                p.config['exact_dependencies']=True
                plan(p,Path(tmp))
                switch, = [i for i,t in enumerate(p.tasks) if t[3]==7]
                deps = add_phase_dependencies(p.tasks,schedule(Path(tmp)),switch)
                original = [t.copy() for t in p.tasks]
                four = describe(p.tasks,manifest,deps,4)['panels']
                one = describe(p.tasks,manifest,deps,1)['panels']
                self.assertEqual(original,p.tasks)
                self.assertEqual(sum(x['valid_rows'] for x in four),prompt+1)
                self.assertEqual(sum(x['valid_rows'] for x in one),4*(prompt+1))
                self.assertEqual(four[-1]['valid_rows'],(prompt%64)+1)
                for panel in four:
                    self.assertEqual(panel['position'],prompt)
                    self.assertEqual([r['head'] for r in panel['readers']],list(range(4)))
                    self.assertEqual(len({r['online_job'] for r in panel['readers']}),4)
                    self.assertEqual(len({r['pv_task'] for r in panel['readers']}),4)
                    for reader in panel['readers']:
                        self.assertIn(panel['commit'],reader['pv_dependencies'])
                grouped = lower(p.tasks,manifest,{'panels':four},len(p.initial))
                self.assertEqual(original,p.tasks)
                self.assertEqual(grouped[:switch],original[:switch])
                sfus = [t[20:26] for t in grouped if t[2]==1 and t[3]==4]
                self.assertCountEqual(sfus,[t[20:26] for t in original if t[2]==1 and t[3]==4])
                gemms = [t for t in grouped if t[2]==1 and t[3]==1 and t[16] in (1,2)]
                self.assertEqual(len(gemms),2*len(four))
                self.assertTrue(all(t[7]==4 and t[29] for t in gemms))
                self.assertEqual(sum(t[8]*t[9]*2 for t in gemms),(prompt+1)*64*4)
                self.assertEqual(len(manifest['validation_views']),12*len(four))
