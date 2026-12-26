"""Offline storage planning for the existing Hybrid task and allocation formats."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import asdict, dataclass
from enum import Enum
import json
from math import ceil
import os
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
for directory in (HERE, HERE.parent):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from dataflow_plan import memory_views, plan, resident_entry_groups
from graph import Dependencies, Storage, read_tasks, require, words


class FenceKind(str, Enum):
    PUBLISH = 'publish'
    READER_ACK = 'reader_ack'
    PHASE_DRAIN = 'phase_drain'
    MODE_ACK = 'mode_ack'


class StorageDomain(str, Enum):
    HBM_AUTHORITATIVE_KV = 'HBM_AUTHORITATIVE_KV'
    LOCAL_RECLAIMABLE = 'LOCAL_RECLAIMABLE'
    SHARED_WEIGHT = 'SHARED_WEIGHT'


@dataclass(frozen=True)
class PhaseStep:
    phase: int
    step: int


@dataclass(frozen=True)
class Fence:
    kind: FenceKind
    scope: PhaseStep
    tasks: tuple[int, ...]


@dataclass(frozen=True)
class StorageObject:
    tensor: str
    owner: int
    domain: StorageDomain
    scope: PhaseStep
    view: tuple[int, ...]
    publish: Fence
    retire: Fence
    valid_prefix: tuple[int, int] | None = None
    append_range: tuple[int, int] | None = None


@dataclass(frozen=True)
class Resources:
    pages: int = 0
    entries: int = 0

    def __add__(self, other):
        return Resources(self.pages + other.pages, self.entries + other.entries)

    def __sub__(self, other):
        return Resources(self.pages - other.pages, self.entries - other.entries)

    def fits(self, capacity):
        return self.pages <= capacity.pages and self.entries <= capacity.entries


@dataclass(frozen=True)
class HardwareContract:
    workers: int
    managers: int
    data_pages: int = 512
    page_bytes: int = 4096
    directory_entries: int = 72
    max_segments: int = 4
    dma_concurrency: int = 16  # NetworkMemory::slots
    dma_landing_bytes: int = 4096
    # HybridRuntime limits per Worker from reservation through reader close.
    exchange_page_budget: int = 64
    exchange_entry_budget: int = 16
    protected_pages: int = 1  # reserveTask peer progress sentinel
    protected_entries: int = 1
    down_private_c_bytes: int = 65536
    # Runtime optional admission floors. They overlap mandatory reserves.
    optional_page_floor: int = 160
    optional_dir_floor: int = 24

    def __post_init__(self):
        require(min(self.workers, self.managers, self.data_pages, self.page_bytes,
                    self.directory_entries, self.max_segments, self.dma_concurrency,
                    self.dma_landing_bytes) > 0 and self.workers % self.managers == 0,
                'Invalid hardware contract')

    @property
    def capacity(self):
        return Resources(self.data_pages, self.directory_entries)

    def claim(self, size):
        return Resources(ceil(size / self.page_bytes), 1) if size else Resources()

    def down_accumulator(self, rows, columns, capability, *, windowed, private):
        tile_bytes = rows * capability.n_tile * capability.accumulator_bytes
        tiles = ceil(columns / capability.n_tile)
        if not windowed:
            return self.claim(min(tiles, capability.c_scratch_tiles) * tile_bytes)
        private_tiles = self.down_private_c_bytes // tile_bytes
        if private and 0 < private_tiles < tiles:
            tiles -= private_tiles
        return self.claim(tiles * tile_bytes)


@dataclass(frozen=True)
class ExecutionCapabilityContract:
    supported_phases: tuple[int, ...] = (0,)
    gemm: bool = True
    gemv: bool = True
    gemv_modes: tuple[str, ...] = ('serial_n', 'parallel_n', 'parallel_n_prefetch')
    mapped_tiles: bool = True
    scatter_wave: bool = True
    attention_handoffs: bool = True
    hbm_nodes: int = 4
    hbm_stripe_bytes: int = 4096
    k_tile: int = 64
    n_tile: int = 64
    row_tile: int = 64
    tu_per_worker: int = 64
    k_window_tiles: int = 32
    weight_slots: int = 4
    c_scratch_tiles: int = 4
    accumulator_bytes: int = 4
    weight_element_bytes: int = 2
    vector_lanes: int = 32
    # Host planning supports shape changes independent of frozen peer format.
    # The binary peer path accepts only its compiled Swiglu piece geometry.
    peer_piece_rows: int = 16
    peer_piece_columns: int = 512
    peer_k_windows: int = 4
    local_bytes_per_cycle: int = 256
    hbm_bytes_per_node_cycle: int = 320
    special_banks: int = 4
    group_member_limit: int = 4
    graph_builder: type = Dependencies

    @property
    def peer_input_columns(self):
        return self.peer_k_windows * self.k_window_tiles * self.k_tile

    @property
    def weight_slot_bytes(self):
        return self.k_tile * self.n_tile * self.weight_element_bytes

    def scope(self, task):
        return PhaseStep(task[2], task[30])

    def work(self, t):
        if t[3] == 1:
            return ceil(t[9] / self.k_tile) * (ceil(min(t[9], self.k_tile) / 2) + 4) * max(
                1, ceil(t[8] / (self.n_tile * (self.tu_per_worker if t[31] else 1))))
        return max(1, ceil(t[7] * t[8] / self.vector_lanes))


def validate_config(config, environment, contract):
    def on(key):
        return bool(config.get(key, False))

    mapped = config.get('persistent_weights', 0)
    dynamic = on('ltcm_segments')
    pure = not config.get('decode')
    fences = environment.get('HYBRID_ATTENTION_TASK_COMPLETION') == '1'
    deep = environment.get('HYBRID_ATTENTION_DEEP') == '1'
    ffn_lane = environment.get('GOLEM_FFN_PRODUCER_PIPELINE') == '1'
    persistent = mapped or any(on(k) for k in ('persistent_q_tiles', 'persistent_attention',
                                               'persistent_ffn', 'persistent_leader'))
    require(not persistent or (dynamic and pure and fences and not on('ltcm_prefill_early_release')
                               and environment.get('HYBRID_ATTENTION_Q_REUSE') != '1'),
            'Persistent bindings require dynamic pure Prefill, completion fences and no early release/Q reuse')
    require(mapped in (0, 1, 2) and (not mapped or contract.mapped_tiles),
            'Unsupported mapped-B capability')
    require(not mapped or not any(on(k) for k in ('ltcm_logits_prefetch', 'ltcm_prefill_timed_weight',
                                                 'ltcm_prefill_global_lookahead')),
            'Mapped B conflicts with first-weight lookahead')
    require(not on('ltcm_direct_replicas') or (on('ltcm_prefill_delayed_exchanges')
                and on('ltcm_unified_sram_admission')), 'Direct replicas require delayed/unified admission')
    require(not on('ltcm_prefill_delayed_exchanges') or (pure and on('ltcm_prefill_protect')),
            'Delayed exchanges require protected pure Prefill')
    require(not on('ltcm_prefill_protect') or (on('ltcm_peer_activations') and on('ltcm_prefill_exchanges')),
            'Protected exchanges require peer/exchange metadata')
    require(not on('ltcm_prefill_defer_window_c') or on('ltcm_prefill_a_window'),
            'Deferred C requires A windows')
    require(not on('ltcm_prefill_a_window') or (pure and on('ltcm_peer_down_stream')
                and int(environment.get('GOLEM_REUSE_WINDOW_K_TILES', contract.k_window_tiles)) == 32),
            'A windows require the existing 32-tile peer streaming mode')
    require(not on('ltcm_unified_sram_admission') or (on('ltcm_prefill_defer_window_c')
                and on('ltcm_down_private_c')), 'Unified admission requires deferred/private C')
    require(not on('ltcm_prefill_tile_stream') or (deep and ffn_lane), 'Tile streaming requires split lanes')
    require(not on('ltcm_prefill_track_a_tiles') or on('ltcm_prefill_tile_stream'), 'A tracking requires tile streaming')
    require(not on('ltcm_prefill_graph_a_reuse') or (on('ltcm_prefill_track_a_tiles') and
                int(environment.get('GOLEM_REUSE_WINDOW_K_TILES', contract.k_window_tiles)) == 32),
            'Graph A reuse requires tracked 32-tile windows')
    require(not on('ltcm_early_second_window') or (on('ltcm_unified_sram_admission')
                and on('ltcm_protect_dma_window') and on('ltcm_prefill_defer_window_c')
                and not on('ltcm_prefill_tile_scheduling')), 'Early window needs C and DMA protection')
    if persistent:
        require(on('ltcm_rtl_direct') and on('ltcm_unified_sram_admission')
                and on('ltcm_dma_landing_reuse') and on('ltcm_qk_workspace_progress')
                and config.get('ltcm_policy') == 'segmented',
                'Persistent Prefill requires direct, protected, segmented pure Prefill')
    if 'decode_mapping' in config:
        require(config['decode_mapping'] in contract.gemv_modes, 'Unsupported GEMV mode')


class Lifetimes:
    """Reachability certifies non-overlap. Weighted DAG levels only rank savings."""
    def __init__(self, graph, capability):
        self.graph = graph
        self.ancestors = []
        self.start, self.finish = [], []
        for i, deps in enumerate(graph.edges):
            prior = 0
            for dep in deps:
                require(dep < i, 'Non-topological dependency')
                prior |= self.ancestors[dep] | (1 << dep)
            self.ancestors.append(prior)
            self.start.append(max((self.finish[p] for p in deps), default=0))
            self.finish.append(self.start[-1] + capability.work(graph.tasks[i]))

    def before(self, readers, producer):
        return bool(readers) and all(self.ancestors[producer] >> r & 1 for r in readers)

    def overlap(self, a, b):
        return not (self.before(a.readers, b.first) or self.before(b.readers, a.first))


@dataclass(frozen=True)
class Candidate:
    worker: int
    producers: tuple[int, ...]
    readers: tuple[int, ...]
    resources: Resources
    saved_bytes: int
    span: int

    @property
    def first(self):
        return min(self.producers)

    @property
    def density(self):
        return self.saved_bytes / (self.resources.pages * self.span)


def discover_pairs(graph, hardware, life):
    """Select only complete same-owner Gate/Up pairs with identical readers."""
    pairs = []
    for key, (name, view) in graph.outputs.items():
        if not name.endswith('.gate'):
            continue
        readers = tuple(sorted(graph.users[key]))
        p = key[0]
        w = graph.tasks[p][1]
        if not readers or any(graph.tasks[j][1] != w or graph.tasks[j][3] != 2
                              or graph.tasks[j][16] != 6 for j in readers):
            continue
        partners = {k for r in readers for k in graph.inputs[r]
                    if graph.outputs[k][0] == name[:-4] + 'up'}
        if len(partners) != 1:
            continue
        up, = partners
        q = up[0]
        if (graph.users[up] != set(readers) or graph.tasks[q][1] != w or
                graph.tasks[q][2] != graph.tasks[p][2] or graph.outputs[up][1][1:] != view[1:]):
            continue
        # The existing joint binary requires a projection-shaped full tile.
        if any(graph.tasks[i][3] != 1 or graph.tasks[i][16] or graph.tasks[i][31]
               for i in (p, q)) or view[4] != view[5]:
            continue
        size = view[1] * view[2] * view[5]
        saved = 0
        for obj in (key, up):
            name, out = graph.outputs[obj]
            _, rect = graph.storage.rectangle(out)
            for r in readers:
                for v in graph.views[r][0]:
                    other_name, other = graph.storage.rectangle(v)
                    if other_name == name:
                        saved += (max(0, min(rect[1], other[1]) - max(rect[0], other[0])) *
                                  max(0, min(rect[3], other[3]) - max(rect[2], other[2])))
        pairs.append(Candidate(w, (p, q), readers, hardware.claim(size) + hardware.claim(size),
                               2 * size + saved, max(life.finish[r] for r in readers)
                               - life.start[min(p, q)]))
    return pairs


def protective_budgets(graph, hw, cap, config, pairs, environment):
    """Upper bounds by Worker and lane epoch for named workspace classes."""
    by_worker = defaultdict(lambda: defaultdict(Resources))
    by_input = defaultdict(list)
    paired = {p for c in pairs for p in c.producers}
    for i, t in enumerate(graph.tasks):
        if t[3] == 1 and (i, 0) in graph.outputs and graph.outputs[i, 0][0].endswith('.down'):
            by_input[(t[2], t[4], t[7], t[9])].append((i, t))

    def update(worker, key, r):
        old = by_worker[worker][key]
        by_worker[worker][key] = Resources(max(old.pages, r.pages), max(old.entries, r.entries))

    for jobs in by_input.values():
        for i, t in jobs:
            worker = t[1]
            stream = config.get('ltcm_peer_down_stream', False)
            windowed = stream and len(jobs) == 1 and config.get('ltcm_prefill_a_window', False)
            # Existing peer window recycles after ACK. Budget one additional
            # window where the input has another window, even when optional.
            rows, _, inner = t[7:10]
            if not stream:
                continue
            width = min(inner, cap.k_window_tiles * cap.k_tile) if windowed else inner
            a = hw.claim(rows * width * cap.weight_element_bytes)
            window_count = min(2, ceil(inner / width)) if windowed else 1
            c = hw.down_accumulator(rows, t[8], cap, windowed=windowed,
                                    private=config.get('ltcm_down_private_c', False))
            update(worker, 'down_c', c)
            update(worker, 'down_a', Resources(a.pages * window_count, a.entries * window_count))
    for i, t in enumerate(graph.tasks):
        if t[3] != 1 or t[31]:
            continue
        rows, cols, k = t[7:10]
        worker = t[1]
        if t[16] == 1 and config.get('ltcm_qk_workspace_progress'):
            score = hw.claim(rows * min(cols, cap.n_tile) * cap.accumulator_bytes)
            update(worker, 'qk', hw.claim(rows * min(k, cap.k_window_tiles * cap.k_tile) * cap.weight_element_bytes)
                   + hw.claim(cap.weight_slots * cap.weight_slot_bytes) + score + score)
        if i in paired:
            a = hw.claim(rows * min(k, cap.k_window_tiles * cap.k_tile) * cap.weight_element_bytes)
            b = hw.claim(cap.weight_slots * cap.weight_slot_bytes)
            c = hw.down_accumulator(rows, cols, cap, windowed=False, private=False)
            # The blocked consumer's C is simultaneously protected while
            # producer A/B/C are live. Reserve staging for a second B cohort
            # when the selected transport can use worker sharing.
            update(worker, 'gate_workspace', a + b + c +
                   (b if environment.get('GOLEM_HYBRID_WEIGHT_SHARE', '0') != '0' else Resources()))
    baseline = hw.claim(hw.dma_landing_bytes)
    landing = Resources(baseline.pages * hw.dma_concurrency, hw.dma_concurrency)
    guard = Resources(hw.protected_pages, hw.protected_entries)
    budgets, explanation = {}, {}
    for worker in range(hw.workers):
        b = by_worker[worker]
        down = b['down_c'] + b['down_a'] + b['gate_workspace']
        required = landing + guard + Resources(max(down.pages, b['qk'].pages),
                                               max(down.entries, b['qk'].entries))
        required = Resources(max(required.pages, hw.optional_page_floor + b['gate_workspace'].pages),
                             max(required.entries, hw.optional_dir_floor + b['gate_workspace'].entries))
        available = Resources(max(0, hw.data_pages - required.pages),
                              max(0, hw.directory_entries - required.entries))
        budgets[worker] = available
        explanation[worker] = dict(components={k: asdict(v) for k, v in b.items()},
                                   dma=asdict(landing), guard=asdict(guard),
                                   required=asdict(required), optional_budget=asdict(available),
                                   mandatory_envelope_fits=required.fits(hw.capacity))
    return budgets, explanation


def select(pairs, budgets, life, enabled):
    selected = defaultdict(list)
    omitted, audit = set(), []
    for c in sorted(pairs, key=lambda p: (-p.density, p.span, p.first)):
        # Pairwise overlap is a conservative clique superset. Recheck each
        # neighbor as well so a newly admitted pair cannot overbook an
        # earlier candidate's otherwise safe envelope.
        current = selected[c.worker]
        close = [p for p in current if life.overlap(c, p)]
        group = [*current, c]
        safe = all(sum((p.resources for p in group if p is member or life.overlap(member, p)),
                       Resources()).fits(budgets[c.worker]) for member in [c, *close])
        keep = not enabled or safe
        if keep:
            current.append(c)
        else:
            omitted.update(c.producers)
        audit.append(asdict(c) | dict(density=c.density, keep=keep, budget_safe=safe,
                                      overlap_candidates=len(close)))
    return omitted, audit


def weight_cohorts(graph, cap, env):
    """Frozen transport cohorts are disjoint Worker groups sharing a B view."""
    width = int(env.get('GOLEM_HYBRID_WEIGHT_SHARE', '0'))
    if not width:
        return {}
    epochs = defaultdict(dict)
    for i, t in enumerate(graph.tasks):
        if (t[2] or t[3] != 1 or t[16] or t[31] or not t[38]
                or t[7] != cap.row_tile or t[8] % cap.n_tile or t[9] % cap.k_tile):
            continue
        key = (t[5], t[8], t[9], t[12], t[13], t[1] // width)
        epochs[key][t[1]] = i
    return {i: (width, w % width == 0)
            for group in epochs.values() if len(group) == width for w, i in group.items()}


def weighted_levels(graph, hw, cap, cohorts):
    """Max-plus workload envelope, in estimated native cycles."""
    duration, starts, ends, depths = [], [], [], []
    hbm_share = max(1, cap.hbm_nodes * cap.hbm_bytes_per_node_cycle // hw.workers)
    for i, t in enumerate(graph.tasks):
        reads, writes = graph.views[i]
        r, w = (sum(v[1]*v[2]*v[5] for v in views) for views in (reads, writes))
        port = ceil(max(r, w) / cap.local_bytes_per_cycle)
        native = cap.work(t)
        hbm = 0
        if t[3] == 1:
            # The packed B stream is fetched once per eligible cohort. A and
            # the output still use each Worker's own ports.
            cohort_size, _ = cohorts.get(i, (1, False))
            compulsory = t[8] * t[9] * cap.weight_element_bytes
            hbm = ceil(compulsory / (hbm_share * cohort_size))
        elif (t[3], t[16]) == (2, 6) or t[3] == 4:
            native = max(native, ceil(t[7] * t[8] / cap.special_banks))
        elif t[3] == 5:
            hbm = ceil(t[8]*cap.weight_element_bytes / hbm_share)
        duration.append(max(1, native, port, hbm))
        edges = graph.edges[i]
        starts.append(max((ends[p] for p in edges), default=0))
        ends.append(starts[-1] + duration[-1])
        depths.append(1 + max((depths[p] for p in edges), default=0))
    tail = duration.copy()
    for i in reversed(range(len(graph.tasks))):
        for p in graph.edges[i]:
            tail[p] = max(tail[p], duration[p] + tail[i])
    return duration, starts, ends, depths, tail


@dataclass(frozen=True)
class WindowClaim:
    worker: int
    begin: int
    end: int
    cost: Resources
    kind: str
    entry_group: int | None = None


def window_frontiers(graph, hw, cap, peer, config, cohorts, levels):
    duration, start, finish, _, _ = levels
    start, finish = start.copy(), finish.copy()
    claims, audit, owned = [], [], set()
    primary = hw.claim(cap.weight_slots * cap.weight_slot_bytes)
    k_window = cap.k_window_tiles * cap.k_tile
    for readers in peer:
        members = sorted({i for i, slot in graph.inputs[readers[0]] if graph.users[i, slot] == set(readers)
                          and graph.outputs[i, slot][0].endswith('.swiglu')})
        owned.update(members)
        t = graph.tasks[readers[0]]
        base = t[4]
        windowed = len(readers) == 1 and config.get('ltcm_prefill_a_window', False)
        keys = {i: ((graph.tasks[i][6]-base) % graph.tasks[i][14]) // cap.weight_element_bytes for i in members}
        prereq = {p for i in [*members, *readers] for p in graph.edges[i] if p not in members}
        first_k = [i for i in members if keys[i] == 0]
        enter = max(finish[i] for i in [*first_k, *prereq])
        piece_begin = min(start[i] for i in members)
        amounts = {}
        for i in readers:
            task = graph.tasks[i]
            a = hw.claim(task[7] * min(task[9], k_window if windowed else task[9]) *
                         cap.weight_element_bytes)
            c = hw.down_accumulator(task[7], task[8], cap, windowed=windowed,
                                    private=config.get('ltcm_down_private_c', False))
            b = primary + (primary if cohorts.get(i, (1, False))[1] else Resources())
            amounts[i] = (a, b, c)
        sectors = ceil(t[9]/k_window) if windowed else 1
        # A window can recycle after its final read. The next may get a
        # separate buffer once the consumer is active. Only configurations
        # that support speculative writes can move this boundary earlier.
        speculative = config.get('ltcm_early_second_window') or config.get('ltcm_prefill_tile_scheduling')
        sector_cost = max(1, ceil(max(duration[i] for i in readers)/sectors))
        previous = defaultdict(int)
        window_starts = defaultdict(list)
        for i in members:
            w = graph.tasks[i][1]
            sector = keys[i] // k_window if windowed else 0
            release = enter + (sector-1)*sector_cost if sector else 0
            if sector == 1 and speculative:
                release = 0
            start[i] = max(start[i], previous[w], release)
            finish[i] = start[i] + duration[i]
            previous[w] = finish[i]
            window_starts[sector].append(start[i])
        close = max(enter + max(duration[i] for i in readers), max(finish[i] for i in members))
        for i in readers:
            w = graph.tasks[i][1]
            a, b, c = amounts[i]
            claims.extend((WindowClaim(w, piece_begin, close, a, 'down_current_a'),
                           WindowClaim(w, piece_begin, close, b, 'down_weight'),
                           WindowClaim(w, piece_begin, close, c, 'down_protected_c')))
            if sectors > 1:
                for sector in range(1, sectors):
                    lo = min(window_starts[sector])
                    hi = max(lo+1, enter + sector*sector_cost)
                    claims.append(WindowClaim(w, lo, min(hi, close), a, 'down_next_a'))
            audit.append(dict(worker=w, consumer=i, reader_multiplicity=len(readers),
                              local_a=asdict(a), c_protected=asdict(c), b_staging=asdict(b),
                              first_writer=piece_begin, down_entry=enter, last_read_envelope=close,
                              k_sectors=sectors, external_prerequisites=sorted(prereq)))
    return start, finish, claims, audit, owned


def dual_reader_release_constraints(graph, life, peer, config):
    """Prove when a cross-Worker producer can only use the deferred path."""
    if not (config.get('ltcm_prefill_protect') and config.get('ltcm_prefill_delayed_exchanges')
            and config.get('ltcm_prefill_exchanges')):
        return {}
    frontiers = defaultdict(list)
    for readers in peer:
        if len(readers) < 2:
            continue
        members = {i for i, s in graph.inputs[readers[0]] if graph.users[i, s] == set(readers)
                   and graph.outputs[i, s][0].endswith('.swiglu')}
        for consumer in readers:
            w = graph.tasks[consumer][1]
            producer_ids = {i for i in members if graph.tasks[i][1] == w}
            ancestors = {p for i in producer_ids for p in graph.edges[i]
                         if graph.tasks[p][1] == w and graph.tasks[p][3] == 1 and not graph.tasks[p][16]}
            if producer_ids:
                frontiers[w].append((consumer, min(producer_ids | ancestors), members))
    return frontiers


def deferred_destinations(graph, life, frontiers, i, destinations):
    w = graph.tasks[i][1]
    # The runtime admits an exchange atomically across its destinations.
    # A protected destination forces that producer's whole exchange deferred.
    for dest in {w, *destinations}:
        users = destinations.get(dest, (i,))
        for consumer, threshold, writers in frontiers.get(dest, ()):
            if i < consumer and max(users) >= threshold and all(life.before((i,), p) for p in writers):
                return True
    return False



def local_entry_groups(graph, enabled, share_residual_entries):
    if not enabled:
        return {}
    resident, readers = {}, {}
    for (i, slot), (name, view) in graph.outputs.items():
        task = graph.tasks[i]
        users = sorted(graph.users[i, slot])
        if (task[2] or task[3] in (5, 6, 8) or len(graph.views[i][1]) != 1
                or not users or any(graph.tasks[r][1] != task[1] for r in users)
                or not name.startswith('prefill.')):
            continue
        resident[i, slot] = (0, users[-1], view)
        readers[i, slot] = users
    storage = graph.storage
    checks = [(row['name'], SimpleNamespace(**row)) for row in storage.items]
    groups = resident_entry_groups(graph.tasks, resident, readers, checks,
                                   lambda view: bisect_right(storage.bases, view[0])-1,
                                   share_residual_entries)
    return {i: tuple(members) for _, members in groups for i in members}


def production_claims(graph, hw, cap, pairs, owned, skip_replicas, levels, start, finish, cohorts,
                      config, life, frontiers, groups=None):
    duration, nominal, _, _, _ = levels
    weight = hw.claim(cap.weight_slots * cap.weight_slot_bytes)
    relevant_workers = {p.worker for p in pairs}
    pair_outputs = {i for p in pairs for i in p.producers}
    claims, constraints = [], []
    for i, t in enumerate(graph.tasks):
        w = t[1]
        if w not in relevant_workers or t[3] != 1 or (i, 0) not in graph.outputs:
            continue
        if i not in pair_outputs and t[16] != 1:
            continue
        if t[16] == 1 and not config.get('ltcm_qk_workspace_progress'):
            continue
        rows, cols, k = t[7:10]
        a = hw.claim(rows * min(k, cap.k_window_tiles*cap.k_tile) * cap.weight_element_bytes)
        c = hw.down_accumulator(rows, cols, cap, windowed=False, private=False)
        if t[16] == 1:
            c += hw.claim(rows * min(cols, cap.n_tile) * cap.accumulator_bytes)
        # Adjacent TE tasks use one physical scratch size envelope. Their
        # live intervals meet at the same dependency boundary.
        b = weight + (weight if cohorts.get(i, (1, False))[1] else Resources())
        claims.append(WindowClaim(w, nominal[i], nominal[i]+duration[i], a+b+c,
                                  'qk_workspace' if t[16] == 1 else 'producer_workspace'))
    for (i, slot), (name, view) in graph.outputs.items():
        if i in pair_outputs or i in owned or i in skip_replicas:
            continue
        if not name.startswith('prefill.') or view[4] != view[5] or graph.tasks[i][3] in (5, 6, 8):
            continue
        w = graph.tasks[i][1]
        readers = graph.users[i, slot]
        # Private resident outputs and per-destination exchange replicas
        # occupy separate managers. Bound replicated bytes by the complete
        # writer rectangle; one copy per destination regardless of fanout.
        by_owner = defaultdict(list)
        for r in readers:
            by_owner[graph.tasks[r][1]].append(r)
        if len(by_owner) > 1 and not config.get('ltcm_prefill_exchanges'):
            continue
        cross_worker = set(by_owner) != {w}
        if cross_worker and not config.get('ltcm_prefill_exchanges'):
            continue
        deferred = cross_worker and frontiers and deferred_destinations(graph, life, frontiers, i, by_owner)
        if groups is not None and cross_worker and not deferred and by_owner:
            # Immediate exchanges allocate the producer's source staging even
            # when all steady-state readers are on other Workers.
            by_owner.setdefault(w, [i])
        for dest, users in by_owner.items():
            if dest not in relevant_workers:
                continue
            live = [p for p in pairs if p.worker == dest and
                    not life.before(users, p.first) and not life.before(p.readers, i)]
            if not live:
                continue
            lo = start[i]
            hi = max(finish[r] for r in users)
            if deferred:
                if config.get('ltcm_prefill_exchange_window') == 'reused' and len(users) < 2:
                    constraints.append(dict(producer=i, tensor=name, destination=dest, readers=sorted(users),
                                            action='HBM only, deferred exchange requires reuse',
                                            removed=asdict(hw.claim(view[1]*view[2]*view[5]))))
                    continue
                # Non-tiled offers require at most one unretired predecessor.
                # Keep the allocation live through every reader's ACK.
                if not config.get('ltcm_prefill_tile_scheduling'):
                    def eligibility(reader):
                        ends = sorted(finish[p] for p in graph.edges[reader] if p != i)
                        return max(finish[i], ends[-2] if len(ends) > 1 else 0)
                    lo = min(eligibility(r) for r in users)
                    constraints.append(dict(producer=i, tensor=name, destination=dest, readers=sorted(users),
                                            action='deferred until reader eligibility', begin=lo, end=hi))
            if hi > lo:
                is_local = dest == w and not cross_worker
                members = groups.get(i) if groups is not None and is_local else None
                if members:
                    # An extension reuses the handle. Its pages are reclaimed
                    # only after the last live member closes the whole group.
                    hi = max(hi, *(finish[r] for p in members for r in graph.users[p, 0]))
                claims.append(WindowClaim(dest, lo, hi, hw.claim(view[1]*view[2]*view[5]),
                                          'local_live' if is_local else 'exchange_replica',
                                          members[0] if members else None))
    return claims, constraints


def scheduled_windows(graph, hw, cap, config, pairs, peer, skip_replicas, life, environment, enabled,
                      *, dual_release=False, share_residual_entries=False):
    cohorts = weight_cohorts(graph, cap, environment)
    levels = weighted_levels(graph, hw, cap, cohorts)
    _, _, _, depth, tail = levels
    start, finish, claims, groups, owned = window_frontiers(graph, hw, cap, peer, config, cohorts, levels)
    frontiers = dual_reader_release_constraints(graph, life, peer, config) if dual_release else {}
    entries = (local_entry_groups(graph, config.get('ltcm_prefill_residency'), share_residual_entries)
               if dual_release else None)
    ordinary, constraints = production_claims(graph, hw, cap, pairs, owned, skip_replicas, levels,
                                               start, finish, cohorts, config, life, frontiers, entries)
    claims.extend(ordinary)
    landing = hw.claim(hw.dma_landing_bytes)
    dma = Resources(landing.pages * hw.dma_concurrency, hw.dma_concurrency)
    guard = Resources(hw.protected_pages, hw.protected_entries)
    by_worker = defaultdict(list)
    for pair in pairs:
        by_worker[pair.worker].append(pair)
    kept, omitted, decisions, budgets = [], set(), [], {}
    tail_limit = max(tail, default=1)
    for w, choices in sorted(by_worker.items()):
        # Pair allocation is atomic at the first producer. Count a handle
        # through its reader ACK even if the other member publishes later.
        lifetime = {p: (start[p.first], max(finish[r] for r in p.readers)+1) for p in choices}
        events = {x for interval in lifetime.values() for x in interval}
        relevant = [c for c in claims if c.worker == w and c.begin < c.end
                    and any(c.begin < hi and lo < c.end for lo, hi in lifetime.values())]
        for claim in relevant:
            events.update((claim.begin, claim.end))
        edges = sorted(events)
        ranges = {p: range(bisect_left(edges, lo), bisect_left(edges, hi)) for p, (lo, hi) in lifetime.items()}
        mandatory, detail = [], []
        for lo, hi in zip(edges, edges[1:]):
            components = defaultdict(Resources)
            live_groups = set()
            for c in relevant:
                if c.begin <= lo < c.end:
                    if c.entry_group is not None and c.entry_group in live_groups:
                        components[c.kind] += Resources(c.cost.pages)
                    else:
                        components[c.kind] += c.cost
                    if c.entry_group is not None:
                        live_groups.add(c.entry_group)
            if dual_release and 'exchange_replica' in components:
                exchange = components['exchange_replica']
                components['exchange_replica'] = Resources(min(exchange.pages, hw.exchange_page_budget),
                                                           min(exchange.entries, hw.exchange_entry_budget))
            base = sum(components.values(), Resources())
            if config.get('ltcm_unified_sram_admission'):
                reserve = base + dma + guard
            else:
                reserve = base + guard + Resources(max(dma.pages, hw.optional_page_floor),
                                                   max(dma.entries, hw.optional_dir_floor))
            mandatory.append(reserve)
            detail.append(dict(begin=lo, end=hi, base={k: asdict(v) for k, v in components.items()},
                               required=asdict(reserve)))
        scores = {}
        for pair in choices:
            _, last = lifetime[pair]
            published = [finish[i] for i in pair.producers]
            holds = [max(1, last-1-pub) for pub in published]
            hold = sum(holds)/len(holds)
            down_overlap = sum(max(0, edges[i+1]-max(edges[i], min(published))) for i in ranges[pair]
                               if 'down_protected_c' in detail[i]['base'])
            critical = max(tail[r] for r in pair.readers)
            # Add the fraction of the hold falling inside the protected
            # Down envelope. Use tail work as a bounded criticality weight.
            pressure = 1 + down_overlap / max(1, last-min(published))
            tail_fraction = critical / tail_limit
            density = pair.saved_bytes * (1 + tail_fraction) / (pair.resources.pages * hold * pressure)
            name, rect = graph.storage.rectangle(graph.views[pair.readers[0]][1][0])
            scores[pair] = dict(density=density, weighted_hold=hold, per_output_hold=holds,
                                allocation_interval=lifetime[pair], pressure_factor=pressure,
                                downstream_work=critical, tail_fraction=tail_fraction,
                                producer_wave=depth[pair.first], tensor=name, row=rect[0],
                                column=rect[2] // cap.weight_element_bytes)
        occupied = [Resources() for _ in mandatory]
        ranked = sorted(choices, key=lambda p: (-scores[p]['density'], p.first))
        for rank, pair in enumerate(ranked, 1):
            safe = all((mandatory[i]+occupied[i]+pair.resources).fits(hw.capacity) for i in ranges[pair])
            take = safe or not enabled
            if take:
                kept.append(pair)
                for i in ranges[pair]:
                    occupied[i] += pair.resources
            else:
                omitted.update(pair.producers)
            decisions.append(asdict(pair) | scores[pair] | dict(rank=rank, keep=take, budget_safe=safe))
        for i, r in enumerate(occupied):
            detail[i]['resident_optional'] = asdict(r)
            detail[i]['slack'] = asdict(hw.capacity - mandatory[i] - r)
        budgets[w] = dict(windows=detail, dma=asdict(dma), guard=asdict(guard),
                          peak_pages=max(x.pages+y.pages for x,y in zip(mandatory, occupied)),
                          peak_entries=max(x.entries+y.entries for x,y in zip(mandatory, occupied)))
    return omitted, decisions, budgets, groups, constraints


@dataclass(frozen=True)
class Permutation:
    address: int
    shape: tuple[int, ...]
    axes: tuple[int, ...]

    def data(self, source):
        original = np.frombuffer(source, dtype='<u2').reshape(self.shape)
        packed = original.transpose(self.axes).copy()
        require(np.array_equal(packed.transpose(np.argsort(self.axes)), original),
                'Oracle permutation does not invert')
        return packed


def split_ffn_layout(tasks, manifest, capability):
    """Tile equivalent Gate/Up columns and elementwise SwiGLU by descriptor shape."""
    storage = Storage(manifest['checks'])
    rows_per_tile = capability.row_tile
    columns = capability.peer_piece_columns
    vector_rows = capability.peer_piece_rows
    output, report = [], []
    i = 0
    while i < len(tasks):
        t = tasks[i]
        name = storage.name(t[6]) if t[6] else ''
        if t[2] or t[3] != 1 or not name.endswith('.gate'):
            output.append(t)
            i += 1
            continue
        prefix = name.rsplit('.', 1)[0]
        tensors = {role: storage.by_name[prefix+'.'+role] for role in ('gate', 'up', 'swiglu')}
        by_role = {role: [] for role in tensors}
        end = i
        while end < len(tasks):
            x = tasks[end]
            role = storage.name(x[6]).removeprefix(prefix+'.') if x[6] else ''
            if role not in by_role:
                break
            by_role[role].append(x)
            end += 1
        g, u, activation = by_role.values()
        width = t[8]
        full_rows = tensors['gate']['rows']
        full_cols = tensors['gate']['cols']

        def key(job, role):
            return divmod(job[6]-tensors[role]['address'], tensors[role]['rs'])

        expected = {(row, col*tensors['gate']['elem']) for row in range(0, full_rows, rows_per_tile)
                    for col in range(0, full_cols, width)}
        vector_rows_covered = [(r, x) for x in activation
                               for r in range(key(x, 'swiglu')[0], key(x, 'swiglu')[0]+x[7])]
        source_vectors = dict(vector_rows_covered)
        valid = (not full_rows % rows_per_tile and not full_cols % width and not width % columns
                 and not rows_per_tile % vector_rows and manifest['config']['intermediate'] == full_cols
                 and len(g) == len(u) == len(expected)
                 and all(x[2] == x[16] == x[31] == 0 and x[3] == 1 and x[7:9] == [rows_per_tile,width]
                         for x in (*g, *u))
                 and all({key(x, role) for x in group} == expected
                         for group, role in ((g, 'gate'), (u, 'up')))
                 and all(x[2] == 0 and x[3] == 2 and x[16] == 6 and x[7] > 0 and x[8] == full_cols
                         and key(x, 'swiglu')[1] == 0 for x in activation)
                 and len(vector_rows_covered) == len(source_vectors) == full_rows
                 and set(source_vectors) == set(range(full_rows)))
        if not valid:
            output.extend(tasks[i:end])
            report.append(dict(layer=prefix, action='identity, descriptor grid not eligible'))
            i = end
            continue
        up_owners = {key(x, 'up'): x[1] for x in u}
        require(all(up_owners[key(x, 'gate')] == x[1] for x in g), 'Mismatched FFN producers')
        for offset in range(0, width, columns):
            for job in (*g, *u):
                x = job.copy()
                x[5] += offset * x[13]
                x[6] += offset * x[15]
                x[8] = columns
                output.append(x)
            for job in g:
                row, col_bytes = key(job, 'gate')
                col = col_bytes // tensors['gate']['elem'] + offset
                for r in range(row, row+rows_per_tile, vector_rows):
                    x = source_vectors[r].copy()
                    x[1], x[7], x[8] = job[1], vector_rows, columns
                    for role, addr in (('gate',4), ('up',5), ('swiglu',6)):
                        view = tensors[role]
                        x[addr] = view['address'] + r*view['rs'] + col*view['elem']
                    output.append(x)
        report.append(dict(layer=prefix, action='full-K descriptor tiling, pointwise SwiGLU',
                           logical_rows=full_rows, logical_columns=full_cols, tile_columns=columns,
                           tile_vector_rows=vector_rows, native_peer_abi=full_cols == capability.peer_input_columns))
        i = end
    return output, report


def tensor_permutations(tasks, storage, cap):
    """Prove complete tile grids and preserve each logical element's address map."""
    changes = []
    for name, tensor in storage.by_name.items():
        role = name.rsplit('.', 1)[-1]
        if not name.startswith('prefill.') or role not in ('gate', 'up', 'qr'):
            continue
        start, rows, cols, stride = (tensor[k] for k in ('address', 'rows', 'cols', 'rs'))
        q = role == 'qr'
        if tensor['elem'] != cap.weight_element_bytes or (q and rows < cap.row_tile):
            continue
        block_rows = rows if q else cap.row_tile
        candidates = []
        for t in tasks:
            for field in (4, 5, 6):
                if start <= t[field] < start + rows * stride:
                    if q:
                        width = t[8] if field == 6 else t[9]
                        valid = ((field == 6 and (t[3], t[16]) == (2, 1)) or
                                 (field == 4 and (t[3], t[16]) == (1, 1))) and width == cap.k_tile
                    else:
                        width = t[8]
                        valid = ((field == 6 and (t[3], t[16], t[7]) == (1, 0, block_rows)) or
                                 (field != 6 and (t[3], t[16]) == (2, 6)))
                    row, column = divmod(t[field] - start, stride)
                    if not (valid and t[2] == 0 and t[2*field+2] == stride and
                            t[2*field+3] == tensor['elem'] and row % block_rows + t[7] <= block_rows):
                        candidates = []
                        break
                    candidates.append((t, field, width, row, column))
            else:
                continue
            if not candidates:
                break
        widths = {c[2] for c in candidates}
        if len(widths) != 1:
            continue
        width = widths.pop()
        if rows % block_rows or cols % width:
            continue
        width_bytes = width * tensor['elem']
        if any(c % width_bytes or r + t[7] > rows for t, _, _, r, c in candidates):
            continue
        covered = set()
        for t, field, _, row, col in candidates:
            cells = {(r, col) for r in range(row, row + t[7])}
            if field == 6:
                if covered & cells:
                    break
                covered.update(cells)
            elif not cells <= covered:
                break
        else:
            if len(covered) != rows * (cols // width):
                continue
            for t, field, _, row, col in candidates:
                t[field] = start + row // block_rows * block_rows * stride + col * block_rows + row % block_rows * width_bytes
                t[2*field+2] = width_bytes
            tensor.update(rows=rows * (cols // width), cols=width, rs=width_bytes)
            changes.append((role, Permutation(start, (rows // block_rows, block_rows, cols // width, width),
                                               (0, 2, 1, 3))))
    return sorted(changes, key=lambda item: item[1].address)


def balance_tail(tasks, storage, hw, cap):
    lm = storage.by_name.get('lm_head')
    logits = storage.by_name.get('prefill.logits')
    if lm is None or logits is None:
        return []
    jobs = [t for t in tasks if logits['address'] <= t[6] < logits['address'] + logits['rs']]
    total, tail = divmod(logits['cols'], cap.n_tile)
    if (not jobs or tail or any(t[2] or t[3] != 1 or t[7] != 1 or t[31] != 5 or not t[38] for t in jobs)
            or len(jobs) != ceil(total / cap.tu_per_worker)
            or any(t[1] != i % hw.workers for i, t in enumerate(jobs))):
        return []
    full_waves = (total - 1) // (hw.workers * cap.tu_per_worker)
    tail_tiles = total - full_waves * hw.workers * cap.tu_per_worker
    tail_workers = len(jobs) - full_waves * hw.workers
    if not tail_workers:
        return []
    cursor, widths = 0, []
    for i, t in enumerate(jobs):
        n = (cap.tu_per_worker if i < full_waves * hw.workers
             else tail_tiles // tail_workers + int(t[1] < tail_tiles % tail_workers))
        widths.append(n * cap.n_tile)
        t[5] = lm['address'] + cursor * t[13]
        t[6] = logits['address'] + cursor * t[15]
        t[8] = widths[-1]
        cursor += t[8]
    require(cursor == logits['cols'], 'LM rebalance coverage')
    return widths


def alignment(tasks, storage, header, hw, cap, config):
    """Align a read-only mapped table when a reversible compact move is possible."""
    lm = storage.by_name.get('lm_head')
    if lm is None:
        return None, dict(status='no mapped table')
    base, pitch, rows = (lm[k] for k in ('address', 'rs', 'rows'))
    jobs = sorted((t for t in tasks if base <= t[5] < base + pitch * rows), key=lambda t: t[5])
    aligned = base - base % hw.page_bytes
    prefill_weights = storage.by_name.get('prefill.lm_head_aligned')
    if prefill_weights is not None:
        aligned = prefill_weights['address']
    spans = []
    for t in jobs:
        if not (t[3] == 1 and t[31] and t[38] and t[13] == pitch):
            return None, dict(status='unsupported LM descriptor')
        for n in range(0, t[8], cap.n_tile):
            for k in range(0, t[9], cap.k_tile):
                length = min(cap.n_tile, t[8]-n) * min(cap.k_tile, t[9]-k) * cap.weight_element_bytes
                spans.append((t[5] - base + n*pitch + k*cap.n_tile*cap.weight_element_bytes, length))
    def crossings(address):
        return sum(ceil(((address + offset) % hw.page_bytes + length) / hw.page_bytes)
                   for offset, length in spans)
    delta = crossings(base) - crossings(aligned)
    if delta <= 0:
        return None, dict(status='already aligned' if base == aligned else 'no page crossing reduction',
                          tile_requests=len(spans), page_crossing_reduction=delta)
    prior = storage.by_name['final.gamma'] if prefill_weights is not None else storage.find(aligned)
    a, moved_bytes = prior['address'], prior['rs'] * prior['rows']
    size = header[3]
    grain = cap.hbm_nodes * cap.hbm_stripe_bytes
    b = size + (a - size) % grain
    if (prior['name'] != 'final.gamma' or (prefill_weights is None and not a <= aligned < base)
            or a + moved_bytes != base or
            b + moved_bytes > cap.hbm_nodes * config['hbm_node_mib'] * (1 << 20)):
        return None, dict(status='no compact legal inverse map', page_crossing_reduction=delta)
    gamma_users = [t for t in tasks if any(a <= v[0] < base for v in memory_views(t)[0])]
    if any(t[5] != a or (t[3], t[16]) != (2, 2) or not storage.name(t[6]).endswith('.finalnorm')
           for t in gamma_users):
        return None, dict(status='unsupported displaced view', page_crossing_reduction=delta)
    cursor = base
    for t in jobs:
        require(t[5] == cursor, 'Noncontiguous mapped LM table')
        cursor += t[8] * pitch
    require(cursor == base + rows * pitch, 'Incomplete LM weights')
    if prefill_weights is not None:
        prefill_gamma = storage.by_name['prefill.final_gamma_aligned']
        require(not any(t[2] for t in tasks) and aligned % hw.page_bytes == 0
                and aligned % grain == (base - base % hw.page_bytes) % grain
                and prefill_gamma['address'] % grain == a % grain
                and all(prefill_weights[k] == lm[k] and prefill_gamma[k] == prior[k]
                        for k in ('rows', 'cols', 'rs', 'cs', 'elem')),
                'Invalid planned Prefill read-only placement')
        for t in jobs:
            t[5] += aligned - base
        for t in gamma_users:
            t[5] = prefill_gamma['address']
        return None, dict(status='page-aligned Prefill read-only copy', old=base, new=aligned,
                          gamma_old=a, gamma_new=prefill_gamma['address'], length=rows*pitch,
                          tile_requests=len(spans), page_fragments_before=crossings(base),
                          page_fragments_after=crossings(aligned), page_crossing_reduction=delta)
    for t in jobs:
        t[5] += aligned - base
    for t in gamma_users:
        t[5] = b
    prior['address'], lm['address'] = b, aligned
    mapping = dict(old=base, new=aligned, length=rows*pitch, gamma_old=a, gamma_new=b,
                   gamma_bytes=moved_bytes, old_size=size, new_size=b+moved_bytes, aligned=True)
    return mapping, dict(status='compact aligned', tile_requests=len(spans), page_fragments_before=crossings(base),
                         page_fragments_after=crossings(aligned), page_crossing_reduction=delta, **mapping)


def emit_image(source, destination, header, tasks, permutations, mapping, *, golden=False):
    """Write sparse image, proving byte equality of relocated initialized regions."""
    from compiler import serialize
    from v02_layout import image
    if mapping:
        image(source, destination, mapping, None if golden else header, tasks)
    elif golden and not permutations:
        os.link(source, destination)
    else:
        serialize(destination, source.parent, header, tasks)
    if golden and permutations:
        if not mapping:
            from shutil import copyfile
            copyfile(source, destination)
        with destination.open('r+b') as out, source.open('rb') as old, (source.parent/'program.bin').open('rb') as initial:
            for _, record in permutations:
                size = 2 * int(np.prod(record.shape))
                old.seek(record.address)
                initial.seek(32 + record.address)
                require(initial.read(size) == bytes(size), 'Permutation needs a zero-initialized output')
                out.seek(record.address)
                out.write(record.data(old.read(size)))


def inspect_prefill(graph, settings, capability):
    """Choose only streams the frozen decoder can bind end to end."""
    by_down_input = defaultdict(list)
    for i, t in enumerate(graph.tasks):
        if (i, 0) in graph.outputs and graph.outputs[i, 0][0].endswith('.down'):
            by_down_input[tuple(t[j] for j in (2, 4, 7, 9, 10, 11))].append(i)
    peer = []
    for ids in by_down_input.values():
        t = graph.tasks[ids[0]]
        rr = set(ids)
        inputs = graph.inputs[ids[0]]
        if not (1 <= len(ids) <= 2 and len({graph.tasks[i][1] for i in ids}) == len(ids)
                and t[7] == capability.row_tile and t[9] == capability.peer_input_columns):
            continue
        members = [p for p in inputs if graph.users[p] == rr and graph.outputs[p][0].endswith('.swiglu')
                   and graph.tasks[p[0]][1] in {graph.tasks[i][1] for i in ids}
                   and graph.outputs[p][1][1:3] == (capability.peer_piece_rows, capability.peer_piece_columns)]
        if len(members) * capability.peer_piece_rows * capability.peer_piece_columns == t[7] * t[9]:
            peer.append(ids)
    omit = set()
    for key, (name, _) in graph.outputs.items():
        if not name.endswith('.rms2'):
            continue
        grouped = defaultdict(list)
        for i in sorted(graph.users[key]):
            grouped[graph.tasks[i][1]].append(graph.tasks[i])
        # A replica is redundant only if all consumer cohorts can retain the
        # same full-K A and have a local consecutive Gate/Up sequence.
        if len(grouped) != 2:
            continue
        if all(len(jobs) > 1 and len({tuple(t[i] for i in (4, 7, 9, 10, 11)) for t in jobs}) == 1
               and all((t[3], t[16], t[31]) == (1, 0, 0) and
                       graph.storage.name(t[6]).endswith(('.gate', '.up')) for t in jobs)
               for jobs in grouped.values()):
            omit.add(key[0])
    if not settings.get('ltcm_prefill_graph_a_reuse'):
        omit.clear()
    return peer, omit


def residual_reuse(graph, life, hardware, capability):
    """Separate implicit post-ACK reuse from explicit adjacent-view extension."""
    by_role = defaultdict(list)
    implicit = []
    for key, (name, view) in graph.outputs.items():
        p = key[0]
        t = graph.tasks[p]
        readers = tuple(sorted(graph.users[key]))
        if (t[3], t[16]) != (2, 3) or 'residual' not in name or len(readers) < 2:
            continue
        if (any(graph.tasks[r][1] != t[1] for r in readers) or
                view[1] * view[2] * view[5] % hardware.page_bytes):
            continue
        role = tuple((graph.tasks[r][3], graph.tasks[r][16]) for r in readers)
        members = by_role[t[1], name, view[1:], role]
        reusable = next((old for old, ack in reversed(members) if life.before(ack, p)), None)
        if reusable is not None:
            implicit.append((reusable, p))
        members.append((p, readers))
    # Version 2 emits live adjacent members sharing one handle. The existing
    # free list already handles genuinely disjoint lifetimes after final ACK.
    # A global flag is safe only for the frozen group ABI and its page size.
    enable = bool(by_role) and hardware.page_bytes == 4096 and capability.group_member_limit == 4
    return enable, implicit


def read_groups(path):
    if not path.exists():
        return []
    data = words(path)
    version, count = next(data), next(data)
    require(version in (1, 2), 'Unknown resident group ABI')
    groups = []
    for _ in range(count):
        reader, n = next(data), next(data)
        groups.append(dict(first_reader=reader, producers=[next(data) for _ in range(n)]))
    require(next(data, None) is None, 'Trailing resident group words')
    return groups


class GlobalMemoryPlanner:
    def __init__(self, hardware, capability=ExecutionCapabilityContract(), *, version=1):
        require(version in (1, 2, 3), 'Unknown planning policy')
        self.hardware = hardware
        self.capability = capability
        self.version = version

    def lower_layout(self, tasks, manifest, header):
        storage = Storage(manifest['checks'])
        tail = balance_tail(tasks, storage, self.hardware, self.capability)
        perms = tensor_permutations(tasks, storage, self.capability)
        mapping, decision = alignment(tasks, storage, header, self.hardware, self.capability, manifest['config'])
        manifest['checks'].sort(key=lambda s: s['address'])
        manifest['config'].update(frontend_head_major_q=any(role == 'qr' for role, _ in perms),
                                  ffn_packed_512=any(role in ('gate', 'up') for role, _ in perms),
                                  static_prefill='global-memory-layout-v1')
        return perms, mapping, dict(lm_alignment=decision, lm_columns_by_task=tail,
                                   permutations=[dict(role=role, **asdict(p)) for role, p in perms],
                                   inverse='checked permutation and disjoint image byte-range map')

    def build(self, tasks, manifest, environment, *, optimize=True, coupled=True):
        hw, cap, config = self.hardware, self.capability, manifest['config']
        require(config['workers'] == hw.workers and config['managers'] == hw.managers, 'Geometry mismatch')
        require(all(cap.scope(t).phase in cap.supported_phases for t in tasks), 'No lowering for requested phase')
        require(all(t[3] != 1 or (cap.gemv if t[31] else cap.gemm) for t in tasks),
                'Missing operator execution capability')
        storage = Storage(manifest['checks'])
        graph = cap.graph_builder(tasks, storage, hw.workers)
        graph.add_lanes()
        life = Lifetimes(graph, cap)
        peer, skip_replicas = inspect_prefill(graph, config, cap) if coupled else ([], set())
        if coupled:
            if not cap.attention_handoffs:
                for key in ('ltcm_peer_activations', 'ltcm_peer_down_stream', 'ltcm_prefill_producer_a',
                            'ltcm_prefill_a_window', 'ltcm_prefill_defer_window_c', 'ltcm_down_trace',
                            'ltcm_down_b_read_order', 'ltcm_down_private_c', 'ltcm_prefill_retry_down_window',
                            'ltcm_unified_sram_admission', 'ltcm_prefill_delayed_exchanges', 'ltcm_prefill_protect',
                            'ltcm_prefill_timed_kv', 'ltcm_direct_replicas'):
                    config[key] = False
            if optimize:
                full_weight_tiles = any(t[3] == 1 and t[38] and t[8] >= cap.n_tile and t[9] >= cap.k_tile
                                        for t in tasks)
                config['persistent_weights'] = 2 if (cap.mapped_tiles and full_weight_tiles
                    and not config.get('decode') and config.get('ltcm_segments')
                    and config.get('ltcm_unified_sram_admission') and config.get('ltcm_rtl_direct')
                    and config.get('ltcm_dma_landing_reuse') and config.get('ltcm_qk_workspace_progress')) else 0
                environment['GOLEM_REUSE_WINDOW_SCATTER_WAVE'] = '1' if cap.scatter_wave and full_weight_tiles else '0'
                environment['GOLEM_REUSE_WINDOW_K_TILES'] = str(cap.k_window_tiles)
                environment['GOLEM_REUSE_WINDOW_PREFETCH_SLOTS'] = str(cap.weight_slots)
        if config.get('ltcm_segments'):
            require((config.get('ltcm_page_bytes'), config.get('ltcm_directory_entries'), config['ltcm_segments'])
                    == (hw.page_bytes, hw.directory_entries, hw.max_segments), 'Allocator geometry mismatch')
        validate_config(config, environment, cap)
        pairs = discover_pairs(graph, hw, life) if coupled else []
        share, implicit = residual_reuse(graph, life, hw, cap) if optimize and coupled else (False, [])
        constraints = []
        if self.version >= 2:
            skip, decisions, explanation, windows, constraints = scheduled_windows(
                graph, hw, cap, config, pairs, peer if config.get('ltcm_peer_down_stream') else [],
                skip_replicas, life, environment, optimize and coupled, dual_release=self.version == 3,
                share_residual_entries=share)
            density = 'saved bytes * (1 + tail fraction) / (pages * mean publish-to-reader-ACK work * pressure)'
            proof = 'max-plus DAG waves with reader-ACK intervals and explicit peer windows'
        else:
            budget, explanation = protective_budgets(graph, hw, cap, config, pairs, environment)
            skip, decisions = select(pairs, budget, life, optimize and coupled)
            windows = []
            density = '(HBM write bytes + complete reader bytes) / (pages * weighted DAG span)'
            proof = 'transitive DAG ACK-before-admit, else overlapping'

        config['ltcm_share_residual_entries'] = share
        return Plan(tasks, manifest, graph, life, cap, environment, skip, skip_replicas, dict(
            planner_version=self.version,
            hardware=asdict(hw),
            capability={k: v for k, v in asdict(cap).items() if k != 'graph_builder'},
            peer_down_consumers=peer,
            residency=dict(pairs=len(pairs), kept_pairs=sum(d['keep'] for d in decisions),
                           clipped_pairs=sum(not d['keep'] for d in decisions), omitted_producers=sorted(skip),
                           density_formula=density, ordering_proof=proof, down_windows=windows,
                           exchange_lifetime_constraints=constraints,
                           envelope_scope='optional pairs and named progress workspaces; physical placement, other resident paths, reclaim and fragmentation use runtime guards',
                           budgets=explanation, decisions=decisions),
            directory=dict(enable_adjacent_extension=share, serial_ack_reuse_candidates=implicit,
                           serial_handle_assignment='existing allocator free list after ACK'),
            dma=dict(mapped_B=config.get('persistent_weights', 0),
                     scatter_wave=environment.get('GOLEM_REUSE_WINDOW_SCATTER_WAVE', '0'),
                     k_window_tiles=cap.k_window_tiles, weight_slots=cap.weight_slots,
                     redundant_rms2_replicas=sorted(skip_replicas), exact_issue='runtime readiness and landing credits'),
            release=dict(policy='publish after writes; explicit complete reader set with real ACK gating',
                         fallback='existing HBM output path and demand fetch; no synthetic completion',
                         phase_fences=[FenceKind.PHASE_DRAIN.value, FenceKind.MODE_ACK.value],
                         phase_fence_lowering='existing request protocol; mixed-mode lowering pending'),
            static_exclusion_checks='PASS'))


def project_storage_ir(graph, capability, cache_records):
    """Authoritative bounds and logical lifetimes, independent of slot assignment."""
    for (producer, slot), (name, view) in graph.outputs.items():
        t = graph.tasks[producer]
        scope = capability.scope(t)
        readers = tuple(sorted(graph.users[producer, slot]))
        matching = next((record for record in cache_records if
                         record['k_address'] <= view[0] < record['k_address'] + record['capacity'] * record['dim'] * view[5]
                         or record['v_address'] <= view[0] < record['v_address'] + record['capacity'] * record['dim'] * view[5]), None)
        if matching is None:
            yield StorageObject(name, t[1], StorageDomain.LOCAL_RECLAIMABLE, scope, view,
                                Fence(FenceKind.PUBLISH, scope, (producer,)),
                                Fence(FenceKind.READER_ACK, scope, readers))
            continue
        base = graph.storage.by_name[name]['address']
        start = (view[0] - base) // (matching['dim'] * view[5])
        commits = tuple(i for i in readers if graph.tasks[i][3] == 8)
        require(start + view[1] <= matching['capacity'], 'KV append exceeds authoritative storage')
        yield StorageObject(name, t[1], StorageDomain.HBM_AUTHORITATIVE_KV, scope, view,
                            Fence(FenceKind.PUBLISH, scope, commits),
                            Fence(FenceKind.PHASE_DRAIN, scope, ()),
                            (0, start), (start, start + view[1]))
    immutable = defaultdict(set)
    for i, t in enumerate(graph.tasks):
        if t[3] == 1 and t[38] and t[5]:
            name = graph.storage.name(t[5])
            immutable[name, capability.scope(t)].add(i)
    for (name, scope), readers in immutable.items():
        record = graph.storage.by_name[name]
        yield StorageObject(name, -1, StorageDomain.SHARED_WEIGHT, scope,
                            tuple(record[k] for k in ('address', 'rows', 'cols', 'rs', 'cs', 'elem')),
                            Fence(FenceKind.PUBLISH, scope, ()),
                            Fence(FenceKind.READER_ACK, scope, tuple(sorted(readers))))


class Plan:
    def __init__(self, tasks, manifest, graph, life, capability, environment, skip, replicas, audit):
        self.tasks = tasks
        self.manifest = manifest
        self.config = manifest['config']
        self.checks = [(row['name'], SimpleNamespace(**row)) for row in manifest['checks']]
        self.cache_records = manifest['cache']
        self.workers = self.config['workers']
        self.graph = graph
        self.life = life
        self.capability = capability
        self.environment = environment
        self.skip_residency = skip
        self.skip_exchanges = replicas
        self.audit = audit

    def emit(self, path):
        require(all(os.environ.get(k) == v for k, v in self.environment.items()),
                'Plan encoding environment differs from the validated environment')
        self.manifest['dataflow'] = plan(self, path)
        if self.skip_residency:
            self.manifest['dataflow']['ffn_hbm'] = sorted(self.skip_residency)
        entries = read_groups(path/'ltcm_resident_groups.bin')
        residual = [g for g in entries if all('residual' in self.graph.outputs[i, 0][0]
                                               for i in g['producers'])]
        self.audit['directory'].update(explicit_groups=len(entries), residual_groups=len(residual),
                                       residual_members=residual)
        if self.config.get('ltcm_segments'):
            self.graph.check_schedule(path)
            objects = self.graph.check_residency(path)
            require(not self.skip_residency & {i for i, _ in objects}, 'Clipped producer still resident')
        else:
            objects = set()
        ir = list(project_storage_ir(self.graph, self.capability, self.cache_records))
        self.audit['release'].update(resident_reader_sets_checked=len(objects),
                                     ir_domains={d.value: sum(obj.domain == d for obj in ir) for d in StorageDomain},
                                     kv_ir=[asdict(obj) for obj in ir if obj.domain == StorageDomain.HBM_AUTHORITATIVE_KV],
                                     kv_authoritative_records=len(self.cache_records),
                                     dependencies=self.manifest['dataflow']['dependency_edges'])
        require(not self.config.get('ltcm_prefill_protect') or
                all((path/name).is_file() for name in ('ltcm_peer_activations.bin', 'ltcm_prefill_exchanges.bin')),
                'Missing protected runtime sidecar members')
        with (path/'planner_audit.json').open('x') as out:
            json.dump(self.audit, out, indent=2, sort_keys=True)
            out.write('\n')


@dataclass(frozen=True)
class WorkspaceLeaseObject:
    """One statically typed allocation and its complete retirement fence."""
    worker: int
    producer: int
    use: int
    size: int
    address: int
    release: tuple[int, ...]


def workspace_lease_chains(objects, ancestors, capacity=16):
    """Keep a slot's size/Use constant until the phase drain.

    An incomparable release creates a new chain. A chain with one object
    costs a directory lease but cannot save an allocation, so omit it.
    """
    require(0 < capacity <= 16, 'Invalid compiler-numbered lease capacity')
    signatures = defaultdict(list)
    for obj in sorted(objects, key=lambda o: (o.producer, o.address)):
        require(obj.release and all(r >= obj.producer for r in obj.release), 'Invalid lease lifetime')
        chains = signatures[obj.worker, obj.use, obj.size]
        eligible = [c for c in chains if all(ancestors[obj.producer] >> r & 1 for r in c[-1].release)]
        if eligible:
            max(eligible, key=lambda c: (len(c), c[-1].producer)).append(obj)
        else:
            chains.append([obj])
    workers = defaultdict(list)
    for (worker, _, _), chains in signatures.items():
        workers[worker].extend(c for c in chains if len(c) > 1)
    return {w: sorted(chains, key=lambda c: (-(len(c)-1), -c[0].size, c[0].producer, c[0].use,
                                             c[0].address))[:capacity]
            for w, chains in workers.items()}


def emit_workspace_slots(source, output, capability=ExecutionCapabilityContract(), *, tasks=None):
    """Lower existing pure Prefill DAGs without rescheduling, profile input or payload changes."""
    from graph import schedule, take

    meta = json.loads((source/'manifest.json').read_text())
    cfg = meta['config']
    require(cfg['decode']==0 and cfg.get('ltcm_segments') and cfg.get('exact_dependencies'),
            'Workspace lease pass requires the exact dynamic Prefill DAG')
    require(not any(cfg.get(k) for k in ('persistent_attention','persistent_ffn','persistent_q_tiles',
                                         'ltcm_worker_release','ltcm_prefill_early_release')),
            'Workspace leases need the ordinary final-reader completion fences')
    env = json.loads((source/'schedule_env.json').read_text())
    if tasks is None:
        _, tasks = read_tasks(source/'program.bin')
    deps = schedule(source)
    require(len(tasks)==len(deps),'Workspace schedule count')
    ancestors = []
    for i, row in enumerate(deps):
        mask = 0
        for p in row:
            require(p<i,'Non-topological workspace schedule')
            mask |= (1<<p) | ancestors[p]
        ancestors.append(mask)
    k_window = int(env.get('GOLEM_REUSE_WINDOW_K_TILES',capability.k_window_tiles))
    b_slots = int(env.get('GOLEM_REUSE_WINDOW_PREFETCH_SLOTS',capability.weight_slots))
    objects = []
    for i,t in enumerate(tasks):
        if t[2] or t[3] != 1 or t[16] not in (1,2) or t[31]:
            continue
        a = min(ceil(t[9]/capability.k_tile),k_window) * t[7] * capability.k_tile * capability.weight_element_bytes
        b = b_slots * capability.weight_slot_bytes
        c = min(ceil(t[8]/capability.n_tile),capability.c_scratch_tiles) * t[7] * capability.n_tile * capability.accumulator_bytes
        objects.extend(WorkspaceLeaseObject(t[1],i,use,size,0,(i,)) for use,size in enumerate((a,b,c)))
    resident = words(source/'residency.bin')
    readers = words(source/'ltcm_objects.bin')
    count = next(resident)
    require((next(readers),next(readers))==(1,count), 'Workspace object table count')
    storage = Storage(meta['checks'])
    shared = {p for group in read_groups(source/'ltcm_resident_groups.bin') for p in group['producers']}
    for _ in range(count):
        i, _, _, address, rows, cols, _, _, element = (next(resident) for _ in range(9))
        users = tuple(take(readers))
        t = tasks[i]
        name = storage.name(address)
        # Pair-admitted PV/.old and directory extensions may allocate before
        # their task dispatch. Restrict output leases to direct admissions.
        eligible = ((t[3],t[16]) == (1,1) or t[3]==4 or
                    (t[3],t[16])==(2,3) and name.endswith('.out'))
        if t[2] or i in shared or not (eligible and users and all(tasks[u][1]==t[1] for u in users)):
            continue
        objects.append(WorkspaceLeaseObject(t[1],i,6,rows*cols*element,address,users))
    require(next(resident,None) is None and next(readers,None) is None, 'Trailing workspace object records')

    chains = workspace_lease_chains(objects,ancestors)
    bindings, fences, stats = [], [], []
    for worker, worker_chains in sorted(chains.items()):
        release = {r for chain in worker_chains for obj in chain for r in obj.release}
        # A full-lane consumer that depends on every last reader is a legal
        # boundary. Version 1 also requires an unconditional phase-end drain.
        fence = next((i for i,t in enumerate(tasks) if i>max(release,default=-1) and t[1]==worker
                      and t[3] in (2,3,6) and all(ancestors[i] >> r & 1 for r in release)), None)
        if fence is not None:
            fences.append(fence)
        for slot, chain in enumerate(worker_chains):
            bindings.extend((obj.producer,obj.use,obj.address,slot) for obj in chain)
            stats.append(dict(worker=worker,slot=slot,objects=[asdict(o) for o in chain],phase_fence=fence))
    require(len({(task,use,addr) for task,use,addr,_ in bindings})==len(bindings),'Duplicate workspace binding')
    with (output/'ltcm_workspace_slots.bin').open('xb') as f:
        f.write(struct.pack('<4Q',1,len(tasks),len(bindings),len(fences)))
        for binding in sorted(bindings):
            f.write(struct.pack('<4Q',*binding))
        for fence in sorted(fences):
            f.write(struct.pack('<Q',fence))
    result=dict(version=1, chains=len(stats), objects=len(bindings), candidate_objects=len(objects),
                tasks=len({i for i,_,_,_ in bindings}), output_objects=sum(use==6 for _,use,_,_ in bindings),
                maximum_slots=max(map(len,chains.values()),default=0), phase_fences=fences,
                theoretical_links=len(bindings)-len(stats), worker_chains=stats)
    with (output/'workspace_plan_audit.json').open('x') as f:
        json.dump(result,f,indent=2)
        f.write('\n')
    return result
