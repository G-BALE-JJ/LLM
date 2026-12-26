"""Keep host compaction separate from simulated DMA, protection and layout."""
import tempfile
import unittest
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'static_prefill'))
from v02_l1 import contract, reserve_space, run, DIRECT
from v02_layout import image, relocate
from v02_matrix import cases, POLICIES, SHAPES
from v02_plan import omissions
from persistent_policy import parameters
from architecture import PREFILL_PROJECTION_CONFIG, PREFILL_LTCM_CONFIG
from report import pressure


class Campaign(unittest.TestCase):
    def test_compact_hbm_maps_private_output_and_validates_it_in_memory(self):
        raw = bytes(4096) + bytes(range(256)) * 103 + b'last'
        expected = b'X' + raw[1:]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)

            def save(out):
                image = out / 'program.bin'
                image.write_bytes(bytes(32) + raw)
                return image

            def simulate(_command, *, env, **_kwargs):
                self.assertEqual(env['HYBRID_PRIVATE_BACKING'], '1')
                with (path / 'hbm_out_node0.bin').open('r+b') as stream:
                    stream.write(b'X')

            program = SimpleNamespace(config={'managers': 1, 'hbm_node_mib': 1}, initial=raw, save=save)
            with patch.object(run, 'build', return_value=path), \
                 patch.object(run, 'network_libraries', return_value=[]), \
                 patch.object(run, 'record_provenance'), \
                 patch.object(run.subprocess, 'run', side_effect=simulate), \
                 patch.object(run, 'validate', return_value={'passed': True}) as validator:
                run.run_prepared(program, path, validator=validator, compact_hbm=True)

            validator.assert_called_once_with(path, assembled=expected)
            record = json.loads((path / 'assembled.json').read_text())
            self.assertEqual(record['sha256'], hashlib.sha256(expected).hexdigest())
            self.assertTrue(json.loads((path / 'host_backing.json').read_text())['byte_equal_before_load'])
            self.assertFalse((path / 'output.bin').exists())
            self.assertEqual(len(list(path.glob('hbm_init_node*.bin'))), 4)
            self.assertEqual(len(list(path.glob('hbm_out_node*.bin'))), 4)
            with (path / 'hbm_init_node0.bin').open('rb') as stream:
                self.assertEqual(stream.read(1), b'\0')

    def test_in_memory_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            raw=bytes(4096)+bytes(range(256))*103+b'last'
            for j in range(4):
                (p/f'hbm_out_node{j}.bin').write_bytes(b''.join(
                    raw[k:k+4096] for k in range(j*4096,len(raw),16384)))
            actual,h=run.assemble_nodes(p,len(raw))
            self.assertEqual(actual,raw)
            self.assertFalse((p/'output.bin').exists())
            self.assertEqual(h,hashlib.sha256(raw).hexdigest())
            run.collect_hbm(p,len(raw),sparse=True)
            self.assertEqual((p/'output.bin').read_bytes(),actual)
            (p/'hbm_out_node2.bin').write_bytes(b'')
            with self.assertRaises(ValueError):
                run.assemble_nodes(p,len(raw))

    def test_relocation(self):
        def tensor(name,a,n,m):
            return dict(name=name,address=a,rows=n,cols=m,rs=m*2,cs=2,elem=2)
        for align in (True,False):
            meta=dict(config=dict(hidden=64,prompt=1,hbm_node_mib=1),
                      checks=[tensor('final.gamma',4096,1,64),tensor('lm_head',4224,64,64),
                              tensor('prefill.finalnorm',12416,1,64)])
            norm,head=[0]*40,[0]*40
            norm[3],norm[5],norm[6],norm[7],norm[16]=2,4096,12416,1,2
            head[5],head[8],head[9],head[13],head[31],head[38]=4224,64,64,128,5,1
            m=relocate(meta,[norm,head],12544,align)
            self.assertEqual(norm[5]%16384,4096)
            self.assertEqual(head[5],4096 if align else 4224)
            self.assertEqual(norm[6],12416)
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                src,dest=p/'source',p/'moved'
                src.write_bytes(bytes(range(256))*49)
                image(src,dest,m)
                self.assertEqual(dest.read_bytes()[head[5]:head[5]+8192],src.read_bytes()[4224:12416])
                self.assertEqual(dest.read_bytes()[norm[5]:],src.read_bytes()[4096:4224])

    def test_wrong_contract(self):
        cfg=dict(PREFILL_PROJECTION_CONFIG,layers=1,decode=0,hidden=2048,dim=64,seed=11,
                 sfu_precision='fp16',workers=16,managers=4,prompt=512)
        contract(cfg,'s512')
        for k,v in [('decode',1),('layers',2),('projection_timing','legacy'),('prompt',1024)]:
            with self.assertRaises(ValueError):
                contract(dict(cfg,**{k:v}),'s512')

    def test_dma_requires_paired_manager(self):
        cfg=dict(PREFILL_LTCM_CONFIG,persistent_weights=2,decode=0)
        with self.assertRaises(ValueError):
            parameters(dict(config=cfg))
        self.assertEqual(parameters(dict(config=cfg|DIRECT))['persistent_weights'],2)
        self.assertEqual(DIRECT['ltcm_segments'],cfg['ltcm_segments'])
        self.assertEqual(DIRECT['ltcm_directory_entries'],64)

    def test_reserve(self):
        with patch('v02_l1.shutil.disk_usage',return_value=SimpleNamespace(free=412*2**30)):
            reserve_space('.',12)
            with self.assertRaisesRegex(ValueError,'Space guard'):
                reserve_space('.',13)

    def test_missing_log_route(self):
        cfg=dict(allocator_capacity_denials=2,allocator_segment_denials=0,allocator_directory_denials=0)
        with patch('report.rows',return_value=[]):
            with self.assertRaises(ValueError):
                pressure(Path('.'),cfg)
            _,r=pressure(Path('.'),cfg,partial_trace=True)
            self.assertEqual((r[0]['path'],r[0]['attempts']),('unattributed',2))
            with self.assertRaises(ValueError):
                pressure(Path('.'),dict(cfg,allocator_capacity_denials=-1),partial_trace=True)

    def test_plan_cardinality(self):
        stripes={i:[dict(bytes=65536,readers=range(4),task=i*32+j) for j in range(32)] for i in range(16)}
        groups=[dict(leader=i,peer=i+1,b6=[[1,3],[2,6]]) for i in range(0,16,2)]
        for k,n in [('b3',288),('cap',320),('b6',288)]:
            skip=omissions(stripes,groups,k)
            self.assertEqual(len(skip),n)
            self.assertFalse(any(i%32<12 for i in skip))
        with self.assertRaises(ValueError):
            omissions(stripes,groups[:-1],'b6')

    def test_exact_matrix(self):
        matrix={s:{k:s+':'+(v.replace('+page','') if s in ('s17','s65') else v)
                    for k,v in POLICIES.items()} for s in SHAPES}
        self.assertEqual(len(cases(matrix)),77)
        self.assertEqual(len(set(cases(matrix))),77)
