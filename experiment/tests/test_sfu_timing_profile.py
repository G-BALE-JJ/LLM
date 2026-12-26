"""Check the archived SFU primitive settings and the scheduler boundary."""
import json
import unittest
from hashlib import sha256
from pathlib import Path

from experiment.architecture import CONTRACT, SFU_PARAMS, sfu_profile_params, worker_alu_profile_params


CASE = Path(__file__).resolve().parents[1]/'results/paper_runs/m4_align02c_20261224'
CALIBRATION = CASE/'sfu_rtl_calibration_v2.json'


class SFUTimingProfileTests(unittest.TestCase):
    def test_legacy_has_no_configuration_overrides(self):
        effective = sfu_profile_params('legacy')
        self.assertEqual(effective, SFU_PARAMS)
        self.assertEqual(worker_alu_profile_params('legacy'), {})
        self.assertIsNot(effective, SFU_PARAMS)
        self.assertEqual(CONTRACT['latency_basis'], 'architectural_assumption')

    def test_nonlinear_effective_latency_and_single_divider_contract(self):
        expected = dict(exp_latency=12, exp_ii=1, online_exp_latency=12, online_exp_ii=1,
                        silu_direct_latency=12, silu_direct_ii=1, reciprocal_latency=5,
                        reciprocal_ii=1, vector_rsqrt_latency=5, vector_rsqrt_ii=1,
                        vector_divide_latency=18, vector_divide_ii=1, vector_buffer_latency=2)
        params = sfu_profile_params('rtl_v1')
        self.assertEqual(params['sfu_timing_profile'], 'rtl_v1')
        for name, value in expected.items():
            self.assertEqual(params[name], value, name)
        self.assertEqual(params['special_replicas'], 4)
        self.assertEqual(params['execution_replicas'], 1)
        self.assertEqual(params['lut_exp_ports'], 1)
        self.assertEqual(params['lut_reciprocal_ports'], 1)
        for name in ('vector_op','scale','online_mul','online_add','normalize_vector'):
            self.assertEqual((params[name+'_latency'],params[name+'_ii']),(9,1))
        for name in ('max_compare','online_max'):
            self.assertEqual((params[name+'_latency'],params[name+'_ii']),(3,1))

    def test_worker_alu_and_scheduler_settings(self):
        params = worker_alu_profile_params('rtl_v1')
        for param, expected in {
            'lanes':32, 'issue_width':32, 'read_operands':96, 'write_results':32,
            'to_sfu_bpc':256, 'from_sfu_bpc':256, 'ii':1,
        }.items():
            self.assertEqual(params['worker_alu_'+param], expected)
        for op in ('add','sub','mul','fma','compare','max','min','neg','abs'):
            self.assertEqual(params['worker_alu_latency_'+op], 9 if op in ('add','sub','mul','fma') else 3)
        rtl = sfu_profile_params('rtl_v1')
        for name, value in SFU_PARAMS.items():
            self.assertEqual(rtl[name],value,name)

    @unittest.skipUnless(CALIBRATION.is_file(), 'Frozen calibration is not distributed with the source tree')
    def test_accepted_rtl_evidence_pins(self):
        raw = CALIBRATION.read_bytes()
        calibration = json.loads(raw)
        profile = CONTRACT['sfu_timing_profiles']['rtl_v1']
        self.assertEqual(profile['calibration_sha256'],sha256(raw).hexdigest())
        self.assertTrue(calibration['acceptance_pass'])
        self.assertEqual(profile['mapped_sha256'], calibration['transaction_verification']['mapped_sha256'])
        self.assertEqual(calibration['parameters']['exp_configuration']['rtl_v1_lut_increment'],0)
        self.assertEqual(calibration['parameters']['exp_configuration']['legacy_effective_cycles'],10)
        self.assertEqual(profile['calibration_revision'], 2)
        divider = calibration['divider']
        self.assertEqual((divider['replicas'], divider['lanes']), (1,16))
        self.assertFalse(divider['serial_operands'])
        self.assertEqual(divider['ii_cycles'],1)
        self.assertEqual(divider['pipeline_credits'],18)
        sfu = calibration['parameters']['SFU_PARAMS']
        for name, value in sfu_profile_params('rtl_v1').items():
            if name not in SFU_PARAMS and name != 'sfu_timing_profile':
                self.assertEqual(value, sfu[name]['rtl_v1'], name)
        alu = calibration['parameters']['WorkerAlu']
        for name, value in worker_alu_profile_params('rtl_v1').items():
            if name != 'sfu_timing_profile':
                self.assertEqual(value, alu[name]['rtl_v1'], name)


    def test_unknown_profile_is_rejected(self):
        for factory in (sfu_profile_params, worker_alu_profile_params):
            with self.assertRaises(ValueError):
                factory('unknown')
