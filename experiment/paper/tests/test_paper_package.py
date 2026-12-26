import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from experiment.paper import delta
from experiment.paper.baselines import RECIPES, configuration, coupled_settings
from experiment.paper.planner import expose_core, paper_plan
from experiment.paper.registry import OLD_RESULTS, ROOT as ASSETS, Registry, read, write


requires_frozen_assets = unittest.skipUnless(ASSETS.is_dir(), 'Local frozen asset pool is required')


class PaperPackageTests(unittest.TestCase):
    def test_saved_fixed_dynamic_and_slot_metrics(self):
        from experiment.paper.metrics import hardware_metrics, NA

        root = Path(__file__).resolve().parents[3]/'experiment/results'
        cases = (
            ('codesign_gate_20261221/runs/s1024-B0', 7705388036, 5820244996, 2717176864, NA, NA),
            ('paper_runs/m4_eval01_20261223/s1024-B2-d96', 7829964036, 5896668420, 2671318560, 55.76253412456738, NA),
            ('paper_runs/m4_eval01_20261223/s1024-Ours-Full', 6099928324, 4118390020, 1663374880, 33.26002499090436, 42836),
        )
        for directory, local_read, local_write, dram, occupancy, hits in cases:
            with self.subTest(directory=directory):
                if not (root/directory).is_dir():
                    self.skipTest('Local historical metrics archive is required')
                row = hardware_metrics(root/directory)
                self.assertEqual(row['local_sram_read_bytes'], local_read)
                self.assertEqual(row['local_sram_write_bytes'], local_write)
                self.assertEqual(row['local_sram_total_bytes'], local_read+local_write)
                self.assertEqual(row['hbm_physical_dram_bytes'], dram)
                self.assertEqual(row['hbm_nominal_bytes_per_cycle'], 1280)
                self.assertAlmostEqual(row['onchip_to_offchip_traffic_ratio'],
                                       (local_read+local_write)/row['hbm_total_bytes'])
                self.assertEqual(row['lease_hits'], hits)
                self.assertIsInstance(row['tu_busy_utilization_pct'], float)
                self.assertIn('GlobalMemoryImplement',row['local_sram_read_bytes_scope'])
                if occupancy == NA:
                    self.assertEqual(row['avg_claimed_sram_utilization_pct'], NA)
                    self.assertEqual(row['resident_turnover_bytes_per_mbyte_cycle'], NA)
                else:
                    self.assertAlmostEqual(row['avg_claimed_sram_utilization_pct'], occupancy)
                    self.assertGreater(row['sampled_occupied_bytes_per_worker'], 0)
                    self.assertEqual(row['peak_safe_frames_pct'], NA)

    def test_incomplete_stats_and_unresolved_geometry_are_unavailable(self):
        from experiment.paper.metrics import hardware_metrics, hbm_geometry, NA

        net = dict(backend='ramulator2', hbm_config='explicit', hbm_nodes=2,
                   hbm_channels_per_node=3, hbm_bytes_per_command=64,
                   hbm_clock='800MHz', accelerator_clock='1GHz')
        self.assertAlmostEqual(hbm_geometry(net)[3],307.2)
        del net['hbm_clock']
        self.assertIsNone(hbm_geometry(net))
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            write(out/'resolved_network.json',net)
            (out/'sst.log').write_text('RAMULATOR2_COMMAND_SUMMARY node=0 channel=0 rd=7 wr=3\n')
            row=hardware_metrics(out,manifest={'config':{'workers':4,'decode':0}},
                                 performance={'ttft_cycles':10,'prefill':{'hbm_read_bytes':3,'hbm_write_bytes':4}})
            self.assertEqual(row['hbm_total_bytes'],7)
            self.assertEqual(row['hbm_physical_dram_bytes'],NA)
            self.assertEqual(row['local_sram_total_bytes'],NA)
            self.assertEqual(row['tu_busy_utilization_pct'],NA)

    @requires_frozen_assets
    def test_frozen_assets(self):
        registry = Registry()
        report = registry.verify_all()
        self.assertEqual(report['registered_files'], report['sha256_matches'])
        self.assertEqual(report['external_hardlinks'], 0)
        self.assertEqual(report['symlinks'], 0)
        self.assertEqual(len(registry.index['shapes']), 8)
        self.assertTrue(registry.rtl_locked().is_dir())

    def test_configuration_scrubs_previous_case(self):
        expose_core()
        from architecture import LTCM_BASE_CONFIG

        old = {'ltcm_slot_reuse_enable': True, 'ltcm_prefill_early_release': True,
               'ltcm_directory_entries': 128, 'persistent_weights': 2, 'workers': 16}
        wave = dict(LTCM_BASE_CONFIG, persistent_weights=2, ltcm_segments=4)
        for name, recipe in RECIPES.items():
            with self.subTest(name=name):
                config = configuration(old,name,LTCM_BASE_CONFIG,wave=wave,allow_idealized=True)
                self.assertEqual(config['ltcm_slot_reuse_enable'],recipe.slot_reuse)
                self.assertEqual(config['ltcm_directory_entries'],recipe.directory_entries)
                self.assertEqual(config.get('ltcm_prefill_early_release',False),recipe.local_early_release)
                self.assertEqual(config['persistent_weights'],2 if recipe.coupled else 0)
                self.assertEqual(config['ltcm_segments'],4 if recipe.dynamic else 0)
        self.assertTrue(RECIPES['B2-d128-ideal'].research_only)

    def test_ideal_cli_requires_explicit_opt_in(self):
        from experiment.paper.cli import main

        args=['paper','run','--shape','s1024','--case','B2-d128-ideal','--campaign','denied']
        with patch.object(sys,'argv',args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main()
        with (patch.object(sys,'argv',args+['--allow-idealized']),
              patch('experiment.paper.cli.run_campaign',return_value={}) as launch,
              redirect_stdout(io.StringIO())):
            main()
            self.assertIs(launch.call_args.kwargs['allow_idealized'],True)

    @requires_frozen_assets
    def test_generated_wave_configs_and_ideal_labels(self):
        registry=Registry()
        pin=registry.index['smoke_recipe']
        wave=read(registry.asset(pin+'/manifest.json'))['config']
        frozen_env=read(registry.asset(pin+'/schedule_env.json'))
        history=Path(__file__).resolve().parents[3]/'experiment/results'
        for shape in ('s512','s1024'):
            for name in ('B3','Ref','Ours-SW','Ours-Full','B2-d128-ideal'):
                with (self.subTest(name=name,shape=shape), patch.dict(os.environ),
                      tempfile.TemporaryDirectory() as directory):
                    out=Path(directory)/name
                    paper_plan(registry,out,shape,name,allow_idealized=(name=='B2-d128-ideal'))
                    result=read(out/'manifest.json')
                    if name=='B2-d128-ideal':
                        self.assertIs(result['sensitivity_only'],True)
                        self.assertIs(result['hardware_qualified'],False)
                        self.assertEqual(result['config']['persistent_weights'],0)
                        continue
                    recipe=RECIPES[name]
                    expected=coupled_settings(wave) | dict(
                        ltcm_directory_entries=72,ltcm_share_residual_entries=recipe.residual_sharing,
                        ltcm_slot_reuse_enable=recipe.slot_reuse)
                    self.assertEqual(coupled_settings(result['config']),expected)
                    env=read(out/'schedule_env.json')
                    self.assertEqual({k:env[k] for k in frozen_env},frozen_env)
                    self.assertEqual((out/'ltcm_workspace_slots.bin').is_file(),recipe.slot_reuse)
                    if name in ('B3','Ref'):
                        prior=history/'codesign_gate_20261221/runs'/f'{shape}-{name}'
                    elif shape=='s512':
                        prior=history/'ours_v3_holdout_20261222/plans/s512-Ours-v3'
                    else:
                        prior=history/'ours_v2_20261222/plans/s1024-Ours-v2'
                    if not prior.is_dir():
                        continue
                    prior_cfg=coupled_settings(read(prior/'manifest.json')['config'])
                    # Historical plans omit the new slot flag. Normalize only the
                    # deliberate ablation flag and the approved shape-specific change.
                    prior_cfg['ltcm_slot_reuse_enable']=recipe.slot_reuse
                    differences={k for k in expected.keys() | prior_cfg.keys()
                                 if expected.get(k)!=prior_cfg.get(k)}
                    self.assertEqual(differences,{'ltcm_attention_directory_headroom'} if shape=='s512' else set())
                    if shape=='s512':
                        self.assertEqual((prior_cfg['ltcm_attention_directory_headroom'],
                                          expected['ltcm_attention_directory_headroom']),(20,16))
                    historical_env=read(prior/'schedule_env.json')
                    self.assertTrue(historical_env.pop('HYBRID_BUILD_DIRECTORY').endswith('/build'))
                    self.assertEqual(env,historical_env)

    @requires_frozen_assets
    def test_small_wave_plans_keep_ffn_pairs_with_bounded_exchanges(self):
        registry = Registry()
        with tempfile.TemporaryDirectory() as directory:
            for shape in ('s64', 's256'):
                with self.subTest(shape=shape), patch.dict(os.environ):
                    path = Path(directory)/shape
                    paper_plan(registry, path, shape, 'Ours-SW')
                    report = read(path/'planner_audit.json')
                    residency = report['residency']
                    self.assertGreater(residency['pairs'], 0)
                    self.assertEqual(residency['kept_pairs'], residency['pairs'])
                    self.assertEqual(residency['clipped_pairs'], 0)
                    for budget in residency['budgets'].values():
                        self.assertLessEqual(budget['peak_entries'], 72)
                        self.assertLessEqual(budget['peak_pages'], 512)
                        for window in budget['windows']:
                            exchange = window['base'].get('exchange_replica', {})
                            self.assertLessEqual(exchange.get('entries', 0), 16)
                            self.assertLessEqual(exchange.get('pages', 0), 64)

    @requires_frozen_assets
    def test_named_planner_accepts_registered_graph_without_residual_groups(self):
        registry = Registry()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ):
            path = Path(directory)/'plan'
            paper_plan(registry, path, 's17', 'Ours-SW')
            audit = read(path/'planner_audit.json')['directory']
            cfg = read(path/'manifest.json')['config']
            self.assertEqual(cfg['ltcm_share_residual_entries'], audit['enable_adjacent_extension'])
            self.assertEqual(audit['residual_groups'], 0)

    def test_exact_node_delta(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            base,target,packed,restored=(root/n for n in ('a','b','pages','restored'))
            base.write_bytes(b'a'*4096+bytes(4096)+b'last')
            target.write_bytes(b'a'*4096+b'z'*4096+b'lost')
            meta=delta.pack(base,target,packed)
            self.assertEqual(meta['changed_pages'],2)
            delta.verify(base,target,packed,meta)
            delta.materialize(base,packed,restored,hashlib.sha256(target.read_bytes()).hexdigest())
            self.assertEqual(restored.read_bytes(),target.read_bytes())

    def test_registry_rejects_path_traversal_and_hardlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            file=root/'file'
            file.write_text('x')
            os.link(file,root/'alias')
            (root/'registry.json').write_text('{"version":1,"assets":{"file":{"path":"file","size_bytes":1}}}')
            registry = Registry(root)
            with self.assertRaises(ValueError):
                registry.asset('../registry.json')
            with self.assertRaises(ValueError):
                registry.asset('file')

    def test_history_filter_allows_the_current_campaign_and_root(self):
        self.assertFalse(OLD_RESULTS.search(b'"/x/experiment/results/paper_runs"'))
        self.assertFalse(OLD_RESULTS.search(b'"/x/experiment/results/paper_runs/case/a"'))
        self.assertTrue(OLD_RESULTS.search(b'"/x/experiment/results/old_batch/program.bin"'))

    def test_mixed_profile_validates_each_token_node(self):
        from experiment.paper.metrics import collect
        expose_core()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            manifest=dict(config={'prompt':17,'decode':1,'ltcm_segments':0},tokens=[40,50],
                checks=[dict(name='prefill.token',address=0,elem=4),
                        dict(name='decode1.token',address=4096,elem=4)])
            write(root/'manifest.json',manifest)
            write(root/'performance.json',dict(token_ready_cycles=[100,150],request_start_cycle=10,
                  ttft_cycles=90,decode_steps=1,tpot_cycles=50,total_latency_cycles=160,accounting_closed=True))
            write(root/'validation.json',dict(passed=True,cache_exact=True,architecture_audit='PASS',
                  bitwise_tensors=2,total_tensors=2))
            (root/'hbm_out_node0.bin').write_bytes((40).to_bytes(4,'little'))
            (root/'hbm_out_node1.bin').write_bytes((50).to_bytes(4,'little'))
            with patch('co_design_metrics_20261221.log_metrics') as drained:
                self.assertEqual(collect(root,'prepared-mixed','fixture')['token_sequence'],[40,50])
                drained.assert_called_once_with(root)
                (root/'hbm_out_node1.bin').write_bytes((51).to_bytes(4,'little'))
                with self.assertRaisesRegex(ValueError,'token 1 differs'):
                    collect(root,'prepared-mixed','fixture')
