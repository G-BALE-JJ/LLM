"""Pure Prefill with persistent LTCM bindings on the calibrated direct manager."""
from architecture import PREFILL_SELECTED_CONFIG
from prefill_optimized import main
from persistent_policy import options


def add_arguments(parser):
    parser.add_argument('--control',action='store_true',
                        help='Use the same direct hardware and task policy without persistent optimizations')
    parser.add_argument('--qk-fragments',action='store_true',
                        help='Emit per-fragment timings for QK first matrix reads')


def select_config(parser,args,pure_prefill):
    if not pure_prefill:
        parser.error('Persistent execution is a pure Prefill experiment')
    config=dict(PREFILL_SELECTED_CONFIG,ltcm_page_bytes=4096,ltcm_directory_entries=72,
                ltcm_segments=4,ltcm_length_encoding='bytes',ltcm_rtl_timing=True,
                ltcm_rtl_direct=True,ltcm_rtl_stream=False,ltcm_rtl_split=False,
                ltcm_mode_fixed_interval=False,ltcm_unified_sram_admission=True,
                ltcm_qk_workspace_progress=True,ltcm_share_residual_entries=True,
                ltcm_timeline=True)
    if not args.control:
        config.update(options(q_tiles=4,q_packed=1,attention=1,context=1,ffn=1,
                              leader=1,weights=2,landing=8,adaptive=1))
    config.update(options(trace=args.qk_fragments))
    return config


if __name__=='__main__':
    main(add_experiment_arguments=add_arguments,select_experiment=select_config)
