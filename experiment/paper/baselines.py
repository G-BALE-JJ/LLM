"""Named policies on one locked implementation, with explicit case overrides."""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Recipe:
    directory_entries: int
    dynamic: bool
    coupled: bool
    local_early_release: bool = False
    planner_version: int = 0
    slot_reuse: bool = False
    residual_sharing: bool = False
    research_only: bool = False


RECIPES = MappingProxyType({
    'B0': Recipe(72, False, False),
    'B1': Recipe(72, False, False),
    'B2': Recipe(72, True, False, local_early_release=True),
    'B2-d96': Recipe(96, True, False, local_early_release=True),
    'B2-d128-ideal': Recipe(128, True, False, local_early_release=True, research_only=True),
    'B3': Recipe(72, True, True),
    'Ref': Recipe(72, True, True, residual_sharing=True),
    'Ours': Recipe(72, True, True, planner_version=2, slot_reuse=True),
    'Ours-SW': Recipe(72, True, True, planner_version=3, residual_sharing=True),
    'Ours-Full': Recipe(72, True, True, planner_version=3, slot_reuse=True, residual_sharing=True),
})

CONTROLLED = frozenset({'ltcm_directory_entries', 'ltcm_attention_directory_headroom',
                        'ltcm_share_residual_entries', 'ltcm_slot_reuse_enable'})


def coupled_settings(config):
    return {key: value for key, value in config.items()
            if key.startswith(('ltcm_', 'persistent_'))}


def qualification(name, allow_idealized=False):
    r = RECIPES[name]
    if r.research_only and not allow_idealized:
        raise ValueError(f'{name} requires explicit --allow-idealized')
    return dict(sensitivity_only=r.research_only, hardware_qualified=not r.research_only)


def configuration(original, name, defaults, *, wave=None, allow_idealized=False):
    r = RECIPES[name]
    qualification(name, allow_idealized)
    cfg = {k: v for k, v in original.items() if not k.startswith(('ltcm_', 'persistent_'))}
    cfg.update(compact_artifacts=True)
    if r.coupled:
        if wave is None or wave.get('persistent_weights') != 2:
            raise ValueError('A verified Wave mapped-weight contract is required')
        cfg.update(coupled_settings(wave))
        overrides = dict(ltcm_directory_entries=r.directory_entries,
                         ltcm_attention_directory_headroom=16,
                         ltcm_share_residual_entries=r.residual_sharing,
                         ltcm_slot_reuse_enable=r.slot_reuse)
        cfg.update({key: overrides[key] for key in CONTROLLED})
        return cfg
    cfg.update(defaults)
    cfg.update(ltcm_policy='segmented' if r.dynamic else 'fixed',
               ltcm_segments=4 if r.dynamic else 0, ltcm_directory_entries=r.directory_entries,
               ltcm_page_bytes=4096, ltcm_rtl_timing=r.dynamic, ltcm_rtl_stream=r.dynamic,
               ltcm_rtl_direct=False, ltcm_single_page_commit=r.dynamic,
               ltcm_slot_reuse_enable=r.slot_reuse, ltcm_timeline=True,
               ltcm_worker_release=r.local_early_release,
               ltcm_prefill_early_release=r.local_early_release, ltcm_dma_landing_reuse=r.dynamic,
               ltcm_share_residual_entries=r.residual_sharing,
               ltcm_length_encoding='bytes', ltcm_admission='demand', persistent_weights=0)
    return cfg
