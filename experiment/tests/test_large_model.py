import os
from pathlib import Path
import sys
import unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reference_gemm import fp16_gemm as compiled, projection_gemm, projection_gemm_simd
from program import fp16_gemm as numpy_reference,Program

class LargeModelTests(unittest.TestCase):
    def test_projection_oracles_preserve_fp32_seed_and_mask_k_tail(self):
        a = np.zeros((2, 67), dtype=np.float16)
        a[:, :5] = [32768, 1/1024, -32768, 1/4096, 1]
        a[:, 64:] = [32768, -1, -32768]
        b = np.ones((67, 11), dtype=np.float16)
        for oracle in (projection_gemm, projection_gemm_simd):
            first = oracle(a[:, :64], b[:64])
            np.testing.assert_array_equal(first.view('u4'), np.full((2, 11), 0x3f802800))
            np.testing.assert_array_equal(first.astype('f2').view('u2'), np.full((2, 11), 0x3c01))
            for result in (oracle(a, b), oracle(a[:, 64:], b[64:], initial=first)):
                np.testing.assert_array_equal(result.view('u4'), np.zeros((2, 11), dtype='u4'))

    def test_independent_simd_oracle_matches_ordered_numpy(self):
        rng=np.random.default_rng(19)
        for m,k,n in [(1,65,513),(17,128,256),(64,129,129),(2,64,8)]:
            a=rng.normal(0,.1,(m,k));b=rng.normal(0,.1,(k,n))
            self.assertTrue(np.array_equal(compiled(a,b).astype('f2').view('u2'),numpy_reference(a,b).astype('f2').view('u2')))
        # Include gradual-underflow products, rounding ties, signed zero and
        # cancellation; check storage bits, rather than numeric allclose.
        a=np.array([[2**-12,2**-12,-2**-12,0.,-0.,1.,-1.]])
        b=np.array([[2**-13]*9,[2**-13]*9,[2**-13]*9,[1.]*9,[1.]*9,[2**-11]*9,[2**-11]*9])
        self.assertTrue(np.array_equal(compiled(a,b).astype('f2').view('u2'),numpy_reference(a,b).astype('f2').view('u2')))

    def test_token_width_and_capacity_contract(self):
        p=Program(vocab=128256,hbm_node_mib=2048)
        self.assertEqual(p.config['token_id_bytes'],4)
        self.assertEqual(p.config['hbm_node_mib'],2048)
        self.assertEqual(Program(vocab=65536).config['token_id_bytes'],2)
        for args in [dict(vocab=1048577),dict(hbm_node_mib=129)]:
            with self.assertRaises(ValueError):Program(**args)

if __name__=='__main__':unittest.main()
