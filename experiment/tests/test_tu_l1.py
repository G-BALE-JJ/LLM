import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'static_prefill'))
from tu_l1 import Frozen, settings
from report import interval_bounds
from tu_analysis import detail
from unittest.mock import patch


class SingleLayerTest(unittest.TestCase):
    def test_refuse_old_graph(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            cfg = dict(layers=2, ltcm_page_bytes=4096, ltcm_segments=4, ltcm_directory_entries=72,
                       ltcm_unified_sram_admission=True, ltcm_qk_workspace_progress=True,
                       ltcm_share_residual_entries=True, ltcm_rtl_timing=True, ltcm_rtl_direct=True,
                       ltcm_rtl_stream=False, decode=0, managers=4, workers=16, dim=64)
            (p/'manifest.json').write_text(json.dumps(dict(config=cfg)))
            with self.assertRaisesRegex(ValueError, 'layers'):
                Frozen(p, 'wave')

    def test_intervals(self):
        marks = dict(zip(('prefill.embedding','prefill.l0.residual1','prefill.l0.residual2'), (5,50,100)))
        intervals = interval_bounds(marks, 150, layers=1)
        self.assertEqual(len(intervals),4)
        self.assertEqual(sum(b-a for _,a,b in intervals),150)
        self.assertEqual(intervals[-1],('Final',100,151))

    def test_controls(self):
        for mode, expected in [('wave', ('1','2')), ('single', ('0','1')), ('split', ('0','2'))]:
            env=settings(mode)
            self.assertEqual((env['GOLEM_REUSE_WINDOW_SCATTER_WAVE'],
                              env['GOLEM_REUSE_WINDOW_ARRAY_GROUPS']), expected)
            self.assertEqual(settings(mode+'+seam'),dict(env,GOLEM_REUSE_WINDOW_OVERLAP_N='1'))
        with self.assertRaises(KeyError):
            settings('wave+unknown')

    def test_command_fence(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/'s1024-wave+detail'
            p.mkdir()
            def line(kind, req, submit, start, done, visible, client):
                return (f'[RESOURCE_INTERVAL] domain=te resource={kind} core=0 request={req} tag=0 '
                        f'generation=0 submit_tick={submit*1000} start_tick={start*1000} done_tick={done*1000} '
                        f'visible_tick={visible*1000} bytes=0 client={client} traffic=0 ok=1\n')
            events=[line('command_queue',1,0,1,1,1,9),line('command_queue',2,20,21,21,21,9),
                    line('array_compute',1,0,1,65,66,-1),line('array_compute',2,20,21,85,86,-1),
                    line('command_queue',3,86,87,87,87,1),line('matrix_broadcast',4,87,87,126,126,-1),
                    line('command_queue',5,127,128,128,128,3),line('input_scatter',6,128,128,145,145,-1),
                    line('command_queue',7,146,147,147,147,9)]
            with patch('tu_analysis.records',return_value={0:[(0,300,1,'gate',[0]*7+[64])]}):
                (p/'sst.log').write_text(''.join(events))
                self.assertEqual(detail(p)[0]['gap'],62)
                events[4]=line('command_queue',3,84,87,87,87,1)
                (p/'sst.log').write_text(''.join(events))
                with self.assertRaisesRegex(ValueError,'Unsafe programming'):
                    detail(p)
