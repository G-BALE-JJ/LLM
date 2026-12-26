"""Check mixed mode edges and the slot/broadcast ablation recipes."""
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from experiment.paper.mixed import RECIPES, add_phase_dependencies, input_plan, shared_readonly_image
from experiment.paper.planner import expose_core
from experiment.paper.registry import ROOT as ASSETS, Registry, digest, read, write


def task(mode,kind,step=0,operation=0,operands=(0,0)):
    row=[0]*40
    row[2],row[3],row[30],row[16]=mode,kind,step,operation
    row[4],row[5]=operands
    return row


class MixedPhaseTests(unittest.TestCase):
    def test_switch_and_kv_commit_order(self):
        graph=[task(0,6),task(1,7),task(1,5,1),task(1,3,1),task(1,3,1),
               task(1,8,1,operands=(1024,2048)),task(1,1,1,1),
               task(1,6,1),task(1,5,2)]
        deps=[[],[],[0],[],[],[3,4],[],[6],[7]]
        self.assertEqual(add_phase_dependencies(graph,deps,1),
                         [[],[0],[0,1],[1],[1],[1,3,4],[1,5],[1,6],[1,7]])

    def test_attention_without_step_commit_is_rejected(self):
        graph=[task(0,6),task(1,7),task(1,8,1),task(1,1,2,2)]
        with self.assertRaisesRegex(ValueError,'KV commit'):
            add_phase_dependencies(graph,[[],[],[],[]],1)

    def test_software_broadcast_pair_differs_only_in_broadcast(self):
        self.assertEqual(RECIPES['Ours-SW-mixed-scatter'][:2],RECIPES['Ours-SW-mixed-bcast'][:2])
        self.assertFalse(RECIPES['Ours-SW-mixed-scatter'][2])
        self.assertTrue(RECIPES['Ours-SW-mixed-bcast'][2])

    @unittest.skipUnless(ASSETS.is_dir(), 'Local frozen Wave configuration is required')
    def test_only_prefill_is_lowered_and_decode_ablation_preserves_prefill(self):
        expose_core()
        from graph import read_tasks, schedule
        from program import Program

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            root = Path(directory)
            source = root/'inputs/s128'
            Program(managers=4, prompt=128, decode=4, layers=1, heads=4, kv_heads=2,
                    intermediate=8192, vocab=128, decode_mapping='parallel_n_prefetch',
                    optimized_dataflow=True, gemv_pipeline=True, packed_weights=True,
                    retain_prefill_input=True, prefill_n_split=True, exact_dependencies=True).build().save(source)
            files = {name: digest(source/name) for name in ('program.bin', 'golden.bin', 'manifest.json')}
            write(source/'input_seal.json', {'files': files})
            registry = Registry()
            fixed, software, full = (root/name for name in
                                     ('B0-mixed', 'Ours-SW-mixed-bcast', 'Ours-Full-mixed-bcast'))
            for path in (fixed, software, full):
                input_plan(registry, path, 's128', path.name)

            initial = read(source/'manifest.json')
            optimized = read(full/'manifest.json')
            cfg = optimized['config']
            self.assertEqual(cfg['static_prefill'], 'global-memory-layout-v1')
            self.assertEqual(cfg['prefill_memory_policy'], 'reuse-reclaim-kv')
            self.assertEqual(cfg['ffn_producer_tile_n'], 512)
            for key in ('ffn_packed_512', 'attention_direct_score', 'attention_kv_affinity',
                        'attention_qk_lookahead', 'frontend_head_major_q', 'prefill_vector_spread'):
                self.assertIs(cfg[key], True, key)
            baseline = read(fixed/'manifest.json')['config']
            self.assertFalse(baseline['ltcm_segments'])
            self.assertNotIn('static_prefill', baseline)
            self.assertEqual(digest(fixed/'program.bin'), files['program.bin'])
            self.assertTrue((software/'program.bin').samefile(full/'program.bin'))
            self.assertTrue((software/'golden.bin').samefile(full/'golden.bin'))
            self.assertEqual(optimized['cache'], initial['cache'])
            self.assertEqual(optimized['tokens'], initial['tokens'])

            original = read_tasks(source/'program.bin')[1]
            tasks = read_tasks(full/'program.bin')[1]
            switch, = [i for i, row in enumerate(tasks) if row[3] == 7]
            self.assertEqual([row[1:] for row in tasks[switch:]],
                             [row[1:] for row in original if row[2] == 1])
            self.assertTrue(all(row[2] == 0 for row in tasks[:switch]))
            deps = schedule(full)
            self.assertEqual(deps, schedule(software))
            self.assertEqual(deps[switch], [switch-1])
            for i in range(switch+1, len(tasks)):
                self.assertIn(switch, deps[i])
                if tasks[i][3] == 1 and tasks[i][16] in (1, 2):
                    commits = {j for j in range(switch+1, i)
                               if tasks[j][3] == 8 and tasks[j][30] == tasks[i][30]}
                    self.assertEqual(len(commits), initial['config']['kv_heads'])
                    self.assertTrue(commits.issubset(deps[i]))
            for path, decode_slots in ((software, False), (full, True)):
                data = (path/'ltcm_workspace_slots.bin').read_bytes()
                _, count, bindings, _ = struct.unpack_from('<4Q', data)
                self.assertEqual(count, len(tasks))
                entries = struct.iter_unpack('<4Q', data[32:32+32*bindings])
                self.assertEqual(any(i > switch for i, *_ in entries), decode_slots)

            repaired=root/'Ours-Full-mixed-gqa1'
            input_plan(registry,repaired,'s128',repaired.name)
            patched_manifest = read(repaired/'manifest.json')
            self.assertGreater(patched_manifest['dataflow']['decode_resident_outputs'],0)
            self.assertEqual(schedule(repaired),deps)
            self.assertEqual(read_tasks(repaired/'program.bin')[1],tasks)
            data=(repaired/'ltcm_workspace_slots.bin').read_bytes()
            _, count, bindings, _ = struct.unpack_from('<4Q',data)
            self.assertEqual(count,len(tasks))
            entries=list(struct.iter_unpack('<4Q',data[32:32+32*bindings]))
            self.assertTrue(any(i > switch and use==6 for i,use,_,_ in entries))
            self.assertTrue(all(slot<16 for _,_,_,slot in entries))

    def test_fixed_residency_closes_first_token_with_four_decode_tokens(self):
        expose_core()
        from co_design_metrics_20261221 import static_metrics

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'trace.csv.memory.csv').write_text(
                'event,cycle,worker,bytes\nresident_acquire,20,0,256\n'
                'resident_release,40,0,256\nresident_acquire,60,0,1024\n'
                'resident_release,80,0,1024\n')
            manifest = {'config': {'workers': 16}, 'dataflow': {'reserved_bytes': 1024}}
            perf = {'request_start_cycle': 10, 'token_ready_cycles': [50, 70, 90, 110, 130],
                    'prefill': {'end_cycle': 50}}
            result = static_metrics(root, manifest, perf)
            self.assertEqual(result['published_resident_avg_bytes'], 8)

    def test_shared_aligned_weights_match_pure_fragments_and_preserve_decode(self):
        expose_core()
        from copy import deepcopy
        from global_memory_planner import GlobalMemoryPlanner, HardwareContract, alignment
        from graph import Storage, read_tasks

        gamma_at, lm_at, final_at = 6144, 10240, 534528
        size = final_at+4096
        gamma = dict(name='final.gamma', address=gamma_at, rows=1, cols=2048, rs=4096, cs=2, elem=2)
        lm = dict(name='lm_head', address=lm_at, rows=128, cols=2048, rs=4096, cs=2, elem=2)
        final = dict(gamma, name='prefill.finalnorm', address=final_at)
        norm = task(0,2,operation=2,operands=(0,gamma_at))
        norm[6:9] = [final_at,1,2048]
        projection = task(0,1,operands=(final_at,lm_at))
        projection[7:10] = [1,128,2048]
        projection[13], projection[31], projection[38] = 4096,5,1
        decode = projection.copy()
        decode[2], decode[30] = 1,1
        tasks = [norm,projection,decode]
        header = (0x4859425249443031,16,len(tasks),size)
        meta = dict(config={'hbm_node_mib':128}, checks=[gamma,lm,final])
        model = GlobalMemoryPlanner(HardwareContract(16,4),version=3)
        pure = deepcopy(tasks[:2])
        _, pure_stats = alignment(pure,Storage(deepcopy(meta['checks'])),header,
                                  model.hardware,model.capability,meta['config'])
        self.assertEqual(pure_stats['status'], 'compact aligned')

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'input'
            source.mkdir()
            payload = bytes(range(256))*(size//256)
            (source/'program.bin').write_bytes(struct.pack('<4Q',*header)+payload+
                                               b''.join(struct.pack('<40Q',*t) for t in tasks))
            (source/'golden.bin').write_bytes(payload)
            seal = {'files': {name:digest(source/name) for name in ('program.bin','golden.bin')}}
            path, copied = shared_readonly_image(source,root/'shared',meta,header,tasks,model,seal)
            self.assertEqual(read_tasks(path/'program.bin'),(copied,tasks))
            binary, golden = (path/'program.bin').read_bytes(), (path/'golden.bin').read_bytes()
            self.assertEqual(binary[32:32+size],payload)
            self.assertEqual(golden[:size],payload)
            for copy in meta['prefill_readonly_placement']['copies']:
                start,dest,length = (copy[k] for k in ('source','destination','bytes'))
                self.assertEqual(golden[dest:dest+length],payload[start:start+length])
                self.assertEqual(binary[32+dest:32+dest+length],payload[start:start+length])

            unchanged = decode.copy()
            _, stats = alignment(tasks[:2],Storage(meta['checks']),copied,model.hardware,
                                 model.capability,meta['config'])
            self.assertEqual(tasks[2],unchanged)
            for field in ('tile_requests','page_fragments_before','page_fragments_after','page_crossing_reduction'):
                self.assertEqual(stats[field],pure_stats[field])
            self.assertEqual(projection[5]%16384,pure[1][5]%16384)
            self.assertEqual(norm[5]%16384,pure[0][5]%16384)
