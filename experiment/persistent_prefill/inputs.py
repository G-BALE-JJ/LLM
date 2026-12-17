"""Frozen pure-Prefill input adapters. Use a fresh graph if the archive is absent."""
import json
import os
from pathlib import Path
import struct
import sys

EXPT=Path(__file__).resolve().parents[1]
ROOT=EXPT.parent
sys.path.insert(0,str(EXPT))
from architecture import (PREFILL_ENVIRONMENT, PREFILL_MODEL, PREFILL_FFN_TILE_N,
                          LTCM_BASE_CONFIG, PREFILL_LTCM_CONFIG, PREFILL_SELECTED_CONFIG)
from run import run_prepared


SHAPES=('s17','s64','s65','s256','s512','s1024','s65-h1024')
GEOMETRY=EXPT/'results/ltcm_geometry_20261212'
DEFAULT=EXPT/'results/persistent_prefill_20261215'/'final'


def run_config():
    for key in list(os.environ):
        if key.startswith(('GOLEM_', 'HYBRID_')) and key!='HYBRID_BUILD_DIRECTORY':
            del os.environ[key]
    os.environ.update(PREFILL_ENVIRONMENT)
    os.environ.update(HYBRID_HOST_FP16_SIMD='1', HYBRID_REFERENCE_BACKEND='simd',
                      OPENBLAS_NUM_THREADS='2', OMP_NUM_THREADS='2',
                      GOLEM_LTCM_SAMPLE_OCCUPANCY='1', HYBRID_SHARED_ORACLE='1')
    libs=os.environ.get('LD_LIBRARY_PATH','')
    os.environ['LD_LIBRARY_PATH']=':'.join(filter(None,('/local/packages/dramsim3',libs)))


def prepared(workspace,shape):
    if shape not in SHAPES:
        raise ValueError(shape)
    old=EXPT/'results/ltcm_qk_progress_20261211/runs'/(shape+'-qk-protected-residual')
    src=old if shape in ('s512','s1024') else workspace/'inputs'/shape
    if (src/'manifest.json').is_file():
        return src
    return DEFAULT.parent/'inputs'/shape


def generate(shape):
    from program import Program
    from replay_pipeline import Replay
    from scheduling import spread_vectors, tile_ffn_producers
    out=prepared(GEOMETRY,shape)
    if (out/'manifest.json').exists():
        return
    run_config()
    out.parent.mkdir(parents=True,exist_ok=True)
    source=out.with_name(shape+'-source')
    # Reconstruct the frozen 2026-12 L2 graphs when archived inputs are absent.
    model=dict(PREFILL_MODEL, layers=2)
    if shape.endswith('-h1024'):
        model.update(heads=16,kv_heads=4,intermediate=4096)
    prompt=int(shape.split('-')[0][1:])
    if not (source/'manifest.json').exists():
        Program(prompt=prompt,decode=0,capacity=prompt+3,**model).build().save(source)
    replay=Replay(source,pipeline=True,prefill=True,retain_prefill_input=True,exact_dependencies=True)
    spread_vectors(replay)
    tile_ffn_producers(replay,PREFILL_FFN_TILE_N)
    replay.config.update(LTCM_BASE_CONFIG,prefill_n_split=True)
    replay.config.update(PREFILL_LTCM_CONFIG)
    replay.config.update(PREFILL_SELECTED_CONFIG,ltcm_down_trace=False)
    replay.config.update(ltcm_share_residual_entries=True)
    replay.save(out)


class Prepared:
    def __init__(self, source, page, entries):
        self.source=source
        self.manifest=json.loads((source/'manifest.json').read_text())
        self.config=dict(self.manifest['config'],ltcm_page_bytes=page,ltcm_directory_entries=entries,
                         ltcm_unified_sram_admission=True,ltcm_qk_workspace_progress=True,
                         ltcm_share_residual_entries=True,ltcm_timeline=True,compact_artifacts=True,
                         ltcm_rtl_timing=False,ltcm_length_encoding='bytes',ltcm_segments=8)
        with (source/'program.bin').open('rb') as stream:
            self.initial=range(struct.unpack('<4Q',stream.read(32))[3])

    def save(self, path):
        path.mkdir()
        for p in self.source.iterdir():
            if p.name in ('program.bin','golden.bin','residency.bin','schedule.bin') or (
                    p.name.startswith('ltcm_') and p.suffix=='.bin'):
                os.link(p,path/p.name)
        (path/'manifest.json').write_text(json.dumps(self.manifest | {'config':self.config})+'\n')
        return path/'program.bin'
