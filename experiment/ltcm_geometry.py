"""Replay the standard pure Prefill model with one LTCM organization."""

from argparse import BooleanOptionalAction

from prefill_optimized import main


def add_arguments(parser):
    from persistent_policy import add_options
    add_options(parser)
    parser.add_argument('--page-bytes', type=int, choices=(1024, 2048, 4096), default=4096)
    parser.add_argument('--directory-entries', type=int, choices=range(32, 129), default=64,
                        metavar='32..128')
    parser.add_argument('--segments', type=int, choices=range(1, 9), default=8)
    parser.add_argument('--length-encoding', choices=('bytes', 'tail'), default='bytes')
    parser.add_argument('--kv-trace', action='store_true', help='Trace K/V requests and their DMA fragments')
    parser.add_argument('--parallel-v-read', action='store_true',
                        help='Queue both PV V replica read fragments without waiting for the first ACK')
    parser.add_argument('--packed-v-source', action='store_true',
                        help='Read fully covered, transposed V tiles in their packed LTCM order')
    parser.add_argument('--coalesce-resident-io', action=BooleanOptionalAction, default=True,
                        help='Coalesce matrix loads and stores using their resident layout')
    parser.add_argument('--share-residual-entries', action='store_true',
                        help='Share LTCM directory entries for adjacent residual tiles with matching reader roles')
    parser.add_argument('--credit-retained-workspace', action='store_true',
                        help='Credit a planned GEMM A handoff and commit Down C with its input window')
    parser.add_argument('--consumer-admission', action='store_true',
                        help='Protect the downstream workspace and reuse capacity across task lifetimes')
    parser.add_argument('--unified-sram-admission', action='store_true',
                        help='Use a shared SRAM budget for workspaces, resident data and DMA landing')
    parser.add_argument('--qk-workspace-progress', action='store_true',
                        help='Guard the workspace of a nearby ready QK in optional admissions')
    parser.add_argument('--defer-down-protection', action='store_true',
                        help='Allow a bounded wait for upstream Down producers before the first A/C grant')
    parser.add_argument('--reuse-active-demand-landing', action='store_true',
                        help='Credit an independently draining demand landing in admission')
    parser.add_argument('--split-c-protection', action='store_true',
                        help='Back part of the protected Down C with reserved TE-private SRAM')
    parser.add_argument('--attention-tile-lookahead', action='store_true',
                        help='Prefetch reusable K/V tiles for the next timed Attention consumer')
    lookahead = parser.add_mutually_exclusive_group()
    lookahead.add_argument('--coordinate-prefill-lookahead', action='store_true',
                           help='Arbitrate Prefill K/V, replicas and first weights together')
    lookahead.add_argument('--independent-timed-weight', action='store_true',
                           help='Enable timed first-weight prefetch with the existing independent scheduling')
    lookahead.add_argument('--prefill-tile-scheduling', action='store_true',
                           help='Coordinate activation windows and DMA prefetch using tile readiness')
    parser.add_argument('--manager-mode', choices=('fixed', 'split', 'stream', 'direct'),
                        help='Enable RTL timing with fixed eight-cycle steps or independent, pipelined or single-page direct commit')
    parser.add_argument('--single-page-commit', action=BooleanOptionalAction,
                        help='Override early commit independently of split/stream access scheduling')
    parser.add_argument('--rtl-timing', action='store_true',
                        help='Use the measured single-worker RTL timing and arbitration')


def select_config(parser, args, pure_prefill):
    if not pure_prefill:
        parser.error('LTCM geometry replay requires pure Prefill')
    selected_mode = args.manager_mode or ('stream' if args.rtl_timing or args.single_page_commit is not None else None)
    commit = selected_mode == 'direct' if args.single_page_commit is None else args.single_page_commit
    if commit and selected_mode == 'fixed':
        parser.error('Single-page commit requires split or stream scheduling')
    rtl_timing = args.rtl_timing or selected_mode is not None
    if rtl_timing:
        calibrated = (
            args.page_bytes == 4096 and args.directory_entries in (64, 96) and args.segments in (2, 4, 8)
            or (args.page_bytes, args.directory_entries, args.segments) in ((4096, 72, 4), (2048, 96, 4))
        )
        if not calibrated or args.length_encoding != 'bytes':
            parser.error('--rtl-timing requires 4 KiB with 64/96 entries and 2/4/8 segments, '
                         '4 KiB with 72 entries and 4 segments, or 2 KiB with 96 entries and 4 segments, '
                         'with exact bounds')
    from architecture import PREFILL_SELECTED_CONFIG
    config = dict(PREFILL_SELECTED_CONFIG, ltcm_page_bytes=args.page_bytes,
                ltcm_directory_entries=args.directory_entries, ltcm_segments=args.segments,
                ltcm_length_encoding=args.length_encoding, ltcm_rtl_timing=rtl_timing,
                ltcm_single_page_commit=commit,
                ltcm_mode_fixed_interval=selected_mode == 'fixed',
                ltcm_rtl_split=selected_mode == 'split',
                ltcm_rtl_stream=selected_mode == 'stream',
                ltcm_rtl_direct=selected_mode == 'direct',
                prefill_kv_trace=args.kv_trace, ltcm_prefill_parallel_v_read=args.parallel_v_read,
                ltcm_prefill_packed_v_source=args.packed_v_source,
                ltcm_prefill_coalesce_resident_io=args.coalesce_resident_io,
                ltcm_share_residual_entries=args.share_residual_entries,
                ltcm_prefill_coordinate_lookahead=args.coordinate_prefill_lookahead or args.prefill_tile_scheduling,
                ltcm_prefill_tile_scheduling=args.prefill_tile_scheduling,
                ltcm_prefill_timed_weight=args.coordinate_prefill_lookahead or args.independent_timed_weight)
    if args.credit_retained_workspace:
        config.update(ltcm_credit_retained_workspace=True, ltcm_prefill_defer_window_c=False)
    if args.consumer_admission:
        if args.credit_retained_workspace:
            parser.error('--consumer-admission requires deferred Down C allocation')
        config.update(ltcm_credit_retained_workspace=True, ltcm_consumer_admission=True,
                      ltcm_share_residual_entries=True)
    if args.unified_sram_admission:
        if args.consumer_admission or args.credit_retained_workspace:
            parser.error('--unified-sram-admission selects its own workspace policy')
        config['ltcm_unified_sram_admission'] = True
    if (args.defer_down_protection or args.reuse_active_demand_landing) and not args.unified_sram_admission:
        parser.error('Down protection and active demand landing comparisons require --unified-sram-admission')
    config.update(ltcm_qk_workspace_progress=args.qk_workspace_progress,
                  ltcm_defer_down_protection=args.defer_down_protection,
                  ltcm_reuse_active_demand_landing=args.reuse_active_demand_landing)
    if args.split_c_protection:
        if not args.consumer_admission:
            parser.error('--split-c-protection requires --consumer-admission')
        config['ltcm_split_c_protection'] = True
    if args.attention_tile_lookahead:
        config['ltcm_attention_tile_lookahead'] = True
    from persistent_policy import OPTIONS, options
    persistent = options(**{k: getattr(args, 'persistent_' + k) for k in OPTIONS})
    if persistent:
        if args.manager_mode != 'direct' or not args.unified_sram_admission or not args.qk_workspace_progress:
            parser.error('Persistent modes require --manager-mode direct --unified-sram-admission --qk-workspace-progress')
        config.update(persistent)
    return config


if __name__ == '__main__':
    main(add_experiment_arguments=add_arguments, select_experiment=select_config)
