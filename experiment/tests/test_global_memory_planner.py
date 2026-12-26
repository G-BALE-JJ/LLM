"""Offline compiler checks, with shape-derived descriptor and reader fixtures."""
import json
import os
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'experiment/static_prefill'))
from global_memory_planner import (ExecutionCapabilityContract, GlobalMemoryPlanner,
                                   HardwareContract, StorageDomain, local_entry_groups,
                                   read_groups, validate_config)


def fixture(prompt, workers, inner, kv_heads, reader_count):
    checks, tasks = [], []
    cursor = 4096
    hidden, width = 256, 512

    def tensor(name, rows, cols):
        nonlocal cursor
        address = cursor
        checks.append(dict(name=name, address=address, rows=rows, cols=cols, rs=cols*2, cs=2, elem=2))
        cursor += rows*cols*2
        return address

    source = tensor('source', prompt, hidden)
    gate_w = tensor('weights.gate', inner, hidden)
    up_w = tensor('weights.up', inner, hidden)
    down_w = tensor('weights.down', hidden, inner)
    roles = ['gate', 'up', 'swiglu', 'down']
    gate, up, activation, down = [tensor('prefill.l0.'+r, prompt, c)
                                  for r, c in zip(roles, [inner]*3+[hidden])]
    cache = []
    for i in range(kv_heads):
        k, v = (tensor(f'l0.h{i}.{key}', prompt+3, 64) for key in 'KV')
        cache.append(dict(k_address=k, v_address=v, capacity=prompt+3, dim=64, layer=0, head=i))

    def add(w, kind, a, b, c, m, n, k, ar, br, bc, cr, op=0):
        t = [0]*40
        t[:17] = [len(tasks), w, 0, kind, a, b, c, m, n, k, ar, 2, br, bc, cr, 2, op]
        t[26] = 2
        t[38] = int(kind == 1)
        tasks.append(t)

    for rec in cache:
        for address in (rec['k_address'], rec['v_address']):
            add(rec['head'] % workers, 3, source, 0, address, prompt, 64, 0, hidden*2, 0, 0, 128)
        add(rec['head'] % workers, 8, rec['k_address'], rec['v_address'], 0, prompt, 64,
            rec['capacity'], 128, 128, 2, 0)
        tasks[-1][20:22] = [rec['layer'], rec['head']]

    for band, start in enumerate(range(0, prompt, 64)):
        w = band % workers
        m = min(prompt-start, 64)
        for col in range(0, inner, width):
            n = min(inner-col, width)
            for role, weights in ((gate, gate_w), (up, up_w)):
                add(w, 1, source+start*hidden*2, weights+col*hidden*2, role+(start*inner+col)*2,
                    m, n, hidden, hidden*2, 2, hidden*2, inner*2)
        for col in range(0, inner, width):
            for row in range(start, start+m, 16):
                off = (row*inner+col)*2
                add(w, 2, gate+off, up+off, activation+off, min(start+m-row, 16),
                    min(width, inner-col), 0, inner*2, inner*2, 2, inner*2, 6)
        for reader in range(reader_count):
            cols = hidden//reader_count
            add((w+reader) % workers, 1, activation+start*inner*2, down_w+reader*cols*inner*2,
                down+(start*hidden+reader*cols)*2, m, cols, inner, inner*2, 2, inner*2, hidden*2)
    config = dict(workers=workers, managers=workers//4, decode=0, prompt=prompt, layers=1,
                  heads=0, kv_heads=kv_heads, intermediate=inner, hbm_node_mib=2048, exact_dependencies=True,
                  ltcm_segments=4, ltcm_page_bytes=4096, ltcm_directory_entries=72,
                  ltcm_admission='all', ltcm_unified_sram_admission=True, ltcm_down_private_c=True,
                  ltcm_peer_activations=True, ltcm_prefill_producer_a=True, ltcm_prefill_a_window=True,
                  ltcm_peer_down_stream=True, ltcm_prefill_defer_window_c=True, ltcm_prefill_protect=True,
                  ltcm_prefill_exchanges=True, ltcm_prefill_residency=True, ltcm_ffn_admission='joint')
    return tasks, dict(config=config, checks=checks, cache=cache), (0x4859425249443031, workers, len(tasks), cursor)


class PlannerTests(unittest.TestCase):
    def test_illegal_runtime_options(self):
        cap = ExecutionCapabilityContract()
        env = dict(HYBRID_ATTENTION_TASK_COMPLETION='1')
        cases = [
            (dict(ltcm_segments=4, persistent_weights=2, ltcm_prefill_early_release=True), 'early release'),
            (dict(ltcm_segments=4, persistent_weights=2, ltcm_prefill_timed_weight=True), 'first-weight'),
            (dict(ltcm_direct_replicas=True), 'Direct replicas'),
            (dict(ltcm_prefill_defer_window_c=True), 'Deferred C'),
            (dict(decode=1, ltcm_segments=4, persistent_weights=2), 'pure Prefill'),
        ]
        for cfg, message in cases:
            with self.subTest(cfg=cfg), self.assertRaisesRegex(ValueError, message):
                validate_config(cfg, env, cap)

    def test_parametric_graphs(self):
        import tempfile
        env = dict(HYBRID_ATTENTION_TASK_COMPLETION='1', HYBRID_ATTENTION_DEEP='1',
                   HYBRID_ATTENTION_CONCURRENT='1', GOLEM_FFN_PRODUCER_PIPELINE='1')
        workspace = Path(os.environ.get('LTCM_PLANNER_TEST_DIR',
                                        ROOT/'experiment/results/ltcm_slot_reuse_sst_20261223')).resolve()
        workspace.mkdir(exist_ok=True)
        for prompt, workers, inner, kv, reader_count in [
                (17,16,8192,8,1), (64,16,8192,8,2), (128,16,8192,8,1),
                (512,16,8192,8,2), (1024,16,8192,8,1), (1024,16,8192,4,1),
                (1024,16,4096,8,1), (128,4,4096,4,1), (128,8,8192,4,2)]:
            with self.subTest(prompt=prompt, workers=workers, inner=inner, kv=kv, readers=reader_count):
                folder = Path(tempfile.mkdtemp(prefix='unit-', dir=workspace))
                tasks, meta, header = fixture(prompt, workers, inner, kv, reader_count)
                planner = GlobalMemoryPlanner(HardwareContract(workers, workers//4), version=3)
                _, _, layout = planner.lower_layout(tasks, meta, header)
                run_env = dict(env)
                model = planner.build(tasks, meta, run_env)
                model.audit['layout'] = layout
                model.graph.check_coverage(meta['config'], {})
                # A descriptor fixture may use a sparse zero image. SST is never launched.
                with (folder/'program.bin').open('xb') as image:
                    image.write(struct.pack('<4Q', *header))
                    image.seek(32 + header[3])
                    for t in tasks:
                        image.write(struct.pack('<40Q', *t))
                with patch.dict(os.environ, run_env, clear=True):
                    model.emit(folder)
                audit = json.loads((folder/'planner_audit.json').read_text())
                self.assertEqual(audit['hardware']['workers'], workers)
                report = audit['residency']
                self.assertEqual(report['pairs'], ((prompt+63)//64)*(inner//512))
                self.assertEqual(report['kept_pairs'] + report['clipped_pairs'], report['pairs'])
                self.assertTrue(all(d['budget_safe'] for d in report['decisions'] if d['keep']))
                if prompt >= 128:
                    self.assertGreater(len({d['density'] for d in report['decisions']}), 1)
                for budget in report['budgets'].values():
                    for window in budget['windows']:
                        if window['resident_optional']['pages']:
                            self.assertGreaterEqual(window['slack']['pages'], 0)
                            self.assertGreaterEqual(window['slack']['entries'], 0)
                windows = report['down_windows']
                if prompt >= 64 and inner == planner.capability.peer_input_columns:
                    self.assertTrue(windows)
                    expected = 1 if reader_count == 2 else planner.capability.peer_k_windows
                    self.assertTrue(all(x['reader_multiplicity'] == reader_count and
                                        x['k_sectors'] == expected for x in windows))
                    first = windows[0]
                    a_bytes = planner.capability.row_tile * inner * planner.capability.weight_element_bytes
                    self.assertEqual(first['local_a']['pages'], a_bytes // expected // planner.hardware.page_bytes)
                else:
                    self.assertFalse(windows)
                self.assertEqual(audit['release']['kv_authoritative_records'], kv)
                self.assertEqual(audit['release']['ir_domains'][StorageDomain.HBM_AUTHORITATIVE_KV.value], kv*2)
                self.assertGreater(audit['release']['ir_domains'][StorageDomain.SHARED_WEIGHT.value], 0)
                self.assertTrue((folder/'ltcm_objects.bin').exists())
                print(f'S{prompt} W{workers} FFN{inner} KV{kv}: candidates={report["pairs"]} '
                      f'clipped={report["clipped_pairs"]} scores={len({d["density"] for d in report["decisions"]})} '
                      f'residual_groups={audit["directory"]["residual_groups"]}', flush=True)


    def test_frozen_holdout_descriptor_scores(self):
        from graph import read_tasks
        source = ROOT/'experiment/results/ours_v1_20261221/validated/plans/s128-Ours'
        if not source.is_dir():
            import tempfile
            from experiment.paper.planner import paper_plan
            from experiment.paper.registry import ROOT as ASSETS, Registry

            if not ASSETS.is_dir():
                self.skipTest('Local frozen holdout plan or asset pool is required')

            directory = tempfile.TemporaryDirectory()
            self.addCleanup(directory.cleanup)
            source = Path(directory.name)/'registered-s128'
            with patch.dict(os.environ):
                paper_plan(Registry(), source, 's128', 'Ours-SW')
        meta = json.loads((source/'manifest.json').read_text())
        env = json.loads((source/'schedule_env.json').read_text())
        _, tasks = read_tasks(source/'program.bin')
        planner = GlobalMemoryPlanner(HardwareContract(meta['config']['workers'],
                                                        meta['config']['managers']), version=2)
        model = planner.build(tasks, meta, env)
        decisions = model.audit['residency']['decisions']
        scores = {d['density'] for d in decisions}
        self.assertGreater(len(scores), 1)
        print(f'frozen S128 input only: {len(decisions)} candidates, {len(scores)} distinct scores', flush=True)

    def test_local_live_uses_emitted_directory_groups(self):
        from tempfile import TemporaryDirectory

        tasks, manifest, _ = fixture(64, 4, 4096, 4, 1)
        planner = GlobalMemoryPlanner(HardwareContract(4, 1), version=3)
        environment = dict(HYBRID_ATTENTION_TASK_COMPLETION='1', HYBRID_ATTENTION_DEEP='1',
                           HYBRID_ATTENTION_CONCURRENT='1', GOLEM_FFN_PRODUCER_PIPELINE='1')
        model = planner.build(tasks, manifest, environment)
        cfg = manifest['config']
        groups = local_entry_groups(model.graph, cfg['ltcm_prefill_residency'],
                                    cfg['ltcm_share_residual_entries'])
        with TemporaryDirectory() as directory:
            out = Path(directory)
            with patch.dict(os.environ, environment, clear=True):
                model.emit(out)
            emitted = read_groups(out/'ltcm_resident_groups.bin')
        swiglu = [tuple(row['producers']) for row in emitted
                  if all(model.graph.outputs[i, 0][0].endswith('.swiglu') for i in row['producers'])]
        self.assertTrue(swiglu)
        for members in swiglu:
            self.assertTrue(all(groups[i] == members for i in members))
        for worker in model.audit['residency']['budgets'].values():
            self.assertEqual(worker['dma'], {'entries': 16, 'pages': 16})
            self.assertEqual(worker['guard'], {'entries': 1, 'pages': 1})
            self.assertLessEqual(worker['peak_entries'], 72)
            self.assertLessEqual(worker['peak_pages'], 512)


    def test_dual_reader_keeps_real_local_lifetimes(self):
        from graph import read_tasks
        source = ROOT/'experiment/results/ours_v2_20261222/plans/s512-Ours-v2'
        if not source.is_dir():
            self.skipTest('Optional dual-reader workload unavailable')
        text = (source/'manifest.json').read_text()
        env = json.loads((source/'schedule_env.json').read_text())
        _, tasks = read_tasks(source/'program.bin')
        audit = {}
        for version in (2, 3):
            meta = json.loads(text)
            model = GlobalMemoryPlanner(HardwareContract(meta['config']['workers'],
                                                          meta['config']['managers']), version=version)
            audit[version] = model.build(tasks, meta, env.copy()).audit['residency']
        self.assertGreater(audit[3]['kept_pairs'], audit[2]['kept_pairs'])
        self.assertTrue(all(x['budget_safe'] for x in audit[3]['decisions'] if x['keep']))
        removed = [x for x in audit[3]['exchange_lifetime_constraints'] if 'removed' in x]
        self.assertTrue(removed and all(len(x['readers']) == 1 for x in removed))
        self.assertTrue(any(win['base'].get('local_live',{}).get('pages',0)
                            for budget in audit[3]['budgets'].values() for win in budget['windows']))
        print(f'dual reader selected {audit[2]["kept_pairs"]} -> {audit[3]["kept_pairs"]}; '
              f'{len(removed)} deferred destinations require reuse', flush=True)


    def test_workspace_slots_require_release_and_exact_type(self):
        from global_memory_planner import WorkspaceLeaseObject, workspace_lease_chains
        objects = [
            WorkspaceLeaseObject(0,0,6,8192,32,(1,2)),
            WorkspaceLeaseObject(0,3,6,8192,64,(3,)),
            WorkspaceLeaseObject(0,4,6,8192,96,(4,)),
            WorkspaceLeaseObject(0,5,6,4096,128,(5,)),
            WorkspaceLeaseObject(1,6,6,8192,160,(6,)),
        ]
        # Task 3 follows one reader only. Task 4 follows both readers.
        ancestry=[0,1,1,3,7,31,63]
        slots=workspace_lease_chains(objects,ancestry,1)
        self.assertEqual(set(slots),{0,1})
        self.assertEqual([[o.producer for o in c] for c in slots[0]],[[0,4]])
        self.assertEqual(slots[1],[])


if __name__ == '__main__':
    unittest.main()
