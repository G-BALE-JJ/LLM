"""Opt-in software policies on the calibrated direct manager.

Q is produced by RoPE. The HBM permutation changes only the location of
each head's contiguous rows. Resident tensors keep their logical views.
"""
import json
from pathlib import Path

import numpy as np

OPTIONS = {
    'q_tiles': (0, 1, 2, 4, 8),
    'q_packed': (0, 1),
    'attention': (0, 1),
    'context': (0, 1),
    'ffn': (0, 1),
    'leader': (0, 1),
    'weights': (0, 1, 2),
    'landing': (0, 1, 2, 4, 8, 12, 16),
    'finish_first': (0, 1),
    'adaptive': (0, 1),
    'trace': (0, 1),
}


def add_options(parser):
    group = parser.add_argument_group('Persistent Prefill')
    for name, choices in OPTIONS.items():
        key = '--persistent-' + name.replace('_', '-')
        if choices == (0, 1):
            group.add_argument(key, action='store_true')
        else:
            group.add_argument(key, type=int, choices=choices, default=0)


def options(**values):
    result = {}
    for name, value in values.items():
        if name not in OPTIONS or value not in OPTIONS[name]:
            raise ValueError(f'Unsupported Persistent Prefill option {name}={value}')
        if value:
            result['persistent_' + name] = int(value)
    return result


def q_views(manifest):
    cfg = manifest['config']
    if not cfg.get('persistent_q_packed'):
        return []
    if cfg.get('decode') or cfg['dim'] != 64:
        raise ValueError('Head-major Q requires pure Prefill d64')
    views = []
    for t in manifest['checks']:
        if t['name'].startswith('prefill.') and t['name'].endswith('.qr'):
            if (t['rows'], t['cols'], t['rs'], t['cs'], t['elem']) != (
                    cfg['prompt'], 64 * cfg['heads'], 128 * cfg['heads'], 2, 2):
                raise ValueError('Unexpected RoPE Q output view')
            views.append((t['address'], t['rows'], t['rs']))
    views.sort()
    if len(views) != cfg['layers'] or any(a + m * s > b for (a, m, s), (b, _, _) in zip(views, views[1:])):
        raise ValueError('Missing or overlapping RoPE Q outputs')
    return views


def parameters(manifest):
    cfg = manifest['config']
    params = options(**{name: cfg.get('persistent_' + name, 0) for name in OPTIONS})
    mixed_weights_only = (cfg.get('phase_aware_mixed') and 'persistent_weights' in params
                          and params.keys() == {'persistent_weights'})
    if params and not (cfg.get('ltcm_rtl_direct') and cfg.get('ltcm_unified_sram_admission')
                       and cfg.get('ltcm_dma_landing_reuse') and cfg.get('ltcm_qk_workspace_progress')
                       and cfg.get('ltcm_policy') == 'segmented' and (not cfg.get('decode') or mixed_weights_only)):
        raise ValueError('Persistent Prefill requires direct, protected, segmented pure Prefill')
    if cfg.get('persistent_weights') and any(cfg.get(k) for k in
            ('ltcm_logits_prefetch', 'ltcm_prefill_timed_weight', 'ltcm_prefill_global_lookahead')):
        raise ValueError('Select either mapped B or first-weight lookahead')
    if cfg.get('persistent_context') and not (cfg.get('persistent_ffn') or cfg.get('persistent_attention')):
        raise ValueError('Continuation requires --persistent-attention or --persistent-ffn')
    if cfg.get('persistent_q_packed'):
        params['persistent_q_views'] = ' '.join(str(n) for view in q_views(manifest) for n in view)
    return params


def restore_q_image(path):
    """Inverse HBM address mapping during collection, before numerical validation.

    Operates exclusively on physical output bytes. No reference or resident
    observations enter this permutation. All other tensors are untouched.
    """
    path = Path(path)
    for base, rows, stride in q_views(json.loads((path / 'manifest.json').read_text())):
        shape = (stride // 128, rows, 128)
        raw = np.memmap(path / 'output.bin', dtype=np.uint8, mode='r+', offset=base, shape=shape)
        raw.reshape(rows, shape[0], 128)[:] = raw.transpose(1, 0, 2).copy()
        raw.flush()
        del raw
