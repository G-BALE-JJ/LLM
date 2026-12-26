"""Run the candidate's panel packing and retirement through delayed port doubles."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
NATIVE_TESTS = ROOT/'test/golem/small/muticore_attention'


def fragment(source, before, after):
    _, matches = source.split(before, 1)
    if before in matches or after not in matches:
        raise ValueError('Decode panel source boundary changed')
    return matches.split(after, 1)[0]


class DecodePanelRuntimeTest(unittest.TestCase):
    def test_tail_bytes_and_shared_handle_after_reordered_rows_and_output_ack(self):
        sys.path.insert(0, str(NATIVE_TESTS))
        try:
            from test_reuse_window_gemm import STUB
        finally:
            sys.path.pop(0)
        source = (ROOT/'src/sst/elements/golem/hybrid/hybridRuntime.cc').read_text()
        packing = fragment(source, '// Packed B tile is column-major: each CU receives one output column.',
                           '   },{},{},0,downBReadOrder')
        a_layout = fragment(source, 'attentionInput(i,t,kt,count,[=](const Bytes&b){',
                            '});},\n   [](uint32_t nt,uint32_t kt)')
        release = fragment(source, '    allocator.close(storage.a);\n   }\n  }\n',
                           '  if(!dynamicWorkerRelease)closeReaders(i,t);\n }\n bool movableVector')
        if 'w.decodePanelB=storage.b;' not in release or 'allocator.close(handle)' not in release:
            raise ValueError('Decode panel retirement code moved')
        admit = fragment(source, '  const bool panelPv=panel && t[3]==1 && t[16]==2;\n',
                         '  if(!projectionByProducer.empty()')
        bind, = (line for line in source.splitlines() if 'if(panelPv)storage.b=' in line)

        sfu = (ROOT/'src/sst/elements/golem/sfu/sfu.cc').read_text()
        condition = 'if (causal && worker.attentionKeyBegin + col > context.row) {'
        mask = condition + fragment(sfu,condition,'            }\n            statAttentionScaledElements_')
        source = (Path(__file__).with_name('decode_panel_runtime.cc')).read_text()
        for name, part in [('packing',packing),('a_layout',a_layout),('release',release),
                           ('admit',admit),('bind',bind),('mask',mask)]:
            source = source.replace(f'/* {name} */',part)
        self.assertIn('pending.push_back({now+11',STUB)
        stub = STUB.replace('pending.push_back({now+11,[=]{arrays[id].busy=false;cb(id,now);}});',
            'pending.push_back({now+delays.at(id),[=]{rowsAcked.push_back(id);arrays[id].busy=false;cb(id,now);}});')
        stub = stub.replace('uint64_t now=0,attempts=0,drains=0,restores=0;',
            'uint64_t now=0,attempts=0,drains=0,restores=0;\n'
            ' std::vector<uint32_t> rowsAcked, delays{14,5,22,8};')
        stub = stub.replace('for(size_t i=0;i<data.size();++i)bytes[addr+i]=data[i];cb(true,tag);return true;',
            'portWrites.push_back([this,addr,data,cb,tag]{\n'
            '   for(size_t i=0;i<data.size();++i)bytes[addr+i]=data[i];cb(true,tag);\n'
            ' });return true;')
        stub = stub.replace('bool localWriteAsync(', 'std::vector<std::function<void()>> portWrites;\n bool localWriteAsync(')

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for include in ('globalmemory/globalmemory.h','tileengine/tileEngine.h'):
                header = path/'sst/elements/golem'/include
                header.parent.mkdir(parents=True, exist_ok=True)
                header.write_text('#include "stub.h"\n')
            (path/'stub.h').write_text(stub)
            cpp = path/'test.cc'
            cpp.write_text(source)
            binary = path/'test'
            subprocess.run(['g++','-std=c++17','-O2','-I',str(path),'-I',str(ROOT/'src'),
                            str(cpp),'-o',str(binary)],check=True,timeout=90)
            env = dict(os.environ, GOLEM_REUSE_WINDOW_K_TILES='4',
                       GOLEM_REUSE_WINDOW_ARRAY_GROUPS='1',
                       GOLEM_REUSE_WINDOW_EARLY_A='0',GOLEM_REUSE_WINDOW_OUTPUT_OVERLAP='0')
            result = subprocess.run([str(binary)],env=env,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            witness = [line for line in result.stdout.decode().splitlines() if line.endswith('panel_tail_and_ack=PASS')]
            self.assertEqual(len(witness),6)
            print('\n'+'\n'.join(witness))
