import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from persistent_policy import options, parameters, restore_q_image, add_options


class PersistentPolicyTests(unittest.TestCase):
    def setUp(self):
        self.m = dict(config=dict(layers=1, dim=64, heads=3, prompt=65, persistent_q_packed=1,
                                  ltcm_unified_sram_admission=True, ltcm_rtl_direct=True,
                                  ltcm_qk_workspace_progress=True, ltcm_dma_landing_reuse=True,
                                  ltcm_policy='segmented'),
                      checks=[dict(name='prefill.l0.qr', address=12, rows=65, cols=192,
                                   rs=384, cs=2, elem=2)])

    def test_packed_output_inverse(self):
        self.assertEqual(parameters(self.m)['persistent_q_views'],'12 65 384')
        logical = np.arange(65*3*64, dtype='<u2').reshape(65,3,64)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'manifest.json').write_text(json.dumps(self.m))
            (p/'output.bin').write_bytes(b'_'*12+logical.transpose(1,0,2).tobytes()+b'end')
            restore_q_image(p)
            self.assertEqual((p/'output.bin').read_bytes(), b'_'*12+logical.tobytes()+b'end')

    def test_unsupported_layout(self):
        self.m['checks'][0]['cs']=4
        with self.assertRaises(ValueError):
            parameters(self.m)

    def test_unprotected(self):
        self.m['config']['ltcm_unified_sram_admission']=False
        with self.assertRaises(ValueError):
            parameters(self.m)

    def test_off_by_default(self):
        parser=argparse.ArgumentParser()
        add_options(parser)
        self.assertFalse(any(vars(parser.parse_args([])).values()))
        self.assertEqual(parameters({'config':{}}), {})

    def test_persistent_entry_matches_experiment(self):
        from prefill_persistent import select_config
        from types import SimpleNamespace
        args=SimpleNamespace(control=False,qk_fragments=False)
        policy=select_config(argparse.ArgumentParser(),args,True)
        self.assertEqual(policy['persistent_q_tiles'],4)
        self.assertEqual(policy['persistent_landing'],8)
        self.assertEqual(policy['persistent_weights'],2)
        self.assertTrue(policy['ltcm_qk_workspace_progress'])
        self.assertTrue(policy['ltcm_rtl_direct'])
        args.control=True
        control=select_config(argparse.ArgumentParser(),args,True)
        self.assertEqual({k:v for k,v in policy.items() if not k.startswith('persistent_')},control)

    def test_context_requires_lease_and_weights_exclude_lookahead(self):
        cfg=self.m['config']
        cfg.update(persistent_context=1)
        with self.assertRaises(ValueError):
            parameters(self.m)
        cfg.update(persistent_attention=1)
        self.assertEqual(parameters(self.m)['persistent_context'],1)
        cfg.update(persistent_weights=2,ltcm_prefill_timed_weight=True)
        with self.assertRaises(ValueError):
            parameters(self.m)

    def test_bounds(self):
        for item in (dict(q_tiles=9),dict(landing=17),dict(unknown=1)):
            with self.assertRaises(ValueError):
                options(**item)
