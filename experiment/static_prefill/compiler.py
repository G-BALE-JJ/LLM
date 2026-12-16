"""Compile the final Replay task image, leaving Program/Replay defaults unchanged."""
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from attention import lower, oracle_tiles, update_assignments
from dataflow_plan import plan
from graph import Dependencies, Storage, read_tasks, require
from ordering import permutations, balance_logits, ffn_placement, redundant_input_replicas, stripe_projections
from layout import pack_producers, packed_oracle


def policy_flags(policy, tasks):
    """One rule per graph. Skip Q packing if no complete Q tile is present."""
    if policy in ('joint', 'static', 'joint+role'):
        flags = {'spread', 'last', 'lm', 'sharedA'}
        if any(t[3] == 1 and t[16] == 1 and t[7] == t[9] == 64 for t in tasks):
            flags.add('headq')
        flags.update({'pack', 'budget'} if policy == 'static' else {'ffn'})
        if policy == 'joint+role':
            flags.add('role')
        return flags
    return set(policy.split('+'))


def serialize(image, src, header, tasks):
    """Write a private image and skip empty physical pages in uninitialized outputs."""
    magic, workers, _, size = header
    h = sha256()
    with image.open('xb') as dst, (src/'program.bin').open('rb') as old:
        old.seek(32)
        dst.write(struct.pack('<4Q', magic, workers, len(tasks), size))
        left = size
        while left:
            buf = old.read(min(1 << 20, left))
            require(buf, 'Truncated input')
            h.update(buf)
            if not buf.strip(b'\0'):
                dst.seek(len(buf), 1)
            else:
                dst.write(buf)
            left -= len(buf)
        for t in tasks:
            dst.write(struct.pack('<40Q', *t))
    # Hash actual input bytes from the new image, separately from the task list.
    copy = sha256()
    with image.open('rb') as stream:
        stream.seek(32)
        left = size
        while left:
            block = stream.read(min(4 << 20, left))
            require(block, 'Truncated output')
            copy.update(block)
            left -= len(block)
    require(copy.digest() == h.digest(), 'Initial HBM changed')
    return h.hexdigest()


class Compiled:
    def __init__(self, src, policy):
        self.source = src
        self.policy = policy
        self.manifest = json.loads((src / 'manifest.json').read_text())
        self.config = self.manifest['config']
        self.workers = self.config['workers']
        self.cache_records = self.manifest['cache']
        self.checks = [(s['name'], SimpleNamespace(**s)) for s in self.manifest['checks']]
        self.storage = Storage(self.manifest['checks'])
        self.header, tasks = read_tasks(src / 'program.bin')
        self.initial = range(self.header[3])
        require(self.workers == self.header[1] and len(tasks) == self.manifest['tasks']
                and self.storage.end <= self.header[3], 'Input mismatch')
        flags = policy_flags(policy, tasks)
        modes = flags & {'owner', 'spread', 'inline', 'single'}
        allowed = {'direct', 'ffn', 'last', 'lm', 'rope', 'qkv', 'norm', 'upfirst', 'cap7', 'role', 'rolepair',
                   'pack', 'weights', 'guard', 'limit', 'headq', 'budget', 'sharedA', 'stripe'}
        require(len(modes) <= 1 and not flags - modes - allowed, f'Unknown policy {flags}')
        require(len(flags & {'cap7', 'role', 'rolepair', 'limit', 'budget'}) <= 1, 'Conflicting residency policies')
        if 'ffn' in flags:
            self.config.update(ltcm_early_second_window=True, ltcm_protect_dma_window=True,
                               persistent_weights=1)
        if flags.intersection(('cap7', 'guard')):
            self.config.update(ltcm_protect_dma_window=True)
        if 'weights' in flags:
            self.config['persistent_weights'] = 1
        mode = next(iter(modes), 'original')
        old = Dependencies(tasks, self.storage, self.workers)
        old.check_coverage(self.config, {})
        origin = list(range(len(tasks)))
        if 'stripe' in flags:
            tasks, origin = stripe_projections(tasks, self.storage, self.config)
            old = Dependencies(tasks, self.storage, self.workers)
            old.check_coverage(self.config, {})
            flags.add('qkv')
        tiles, removed, aliases, distribution = lower(old, self.config, mode)
        oracle_tiles(src / 'golden.bin', tiles)
        order = [i for i in range(len(tasks)) if i not in removed]
        moved = permutations(old, order, self.config, flags)
        if 'lm' in flags:
            balance_logits(tasks, self.storage, self.config)
        self.tasks = [tasks[i] for i in order]
        self.layouts = []
        if flags.intersection(('ffn', 'pack')) and not self.config.get('ffn_packed_512'):
            self.layouts = pack_producers(self.tasks, self.storage, self.config)
        if 'headq' in flags:
            from frontend import pack_q
            self.layouts.extend((base, rows, heads*128, 'q') for base, rows, heads in
                                pack_q(self.tasks, self.manifest['checks'], self.config))
            self.config['frontend_head_major_q'] = True
        if self.layouts:
            self.storage = Storage(self.manifest['checks'])
            self.checks = [(s['name'], SimpleNamespace(**s)) for s in self.manifest['checks']]
        ids = {old_id: j for j, old_id in enumerate(order)}
        for i in order:
            for j in old.edges[i]:
                require(j in removed or ids[j] < ids[i], f'Crossed original dependency {j}->{i}')
        for tile in tiles:
            final = {'inline': 'update', 'single': 'first'}.get(mode, 'second')
            tile['writer'] = ids[tile[final]]
            tile['wo'] = [ids[i] for i in tile['readers']]
        self.tiles = tiles
        self.graph = Dependencies(self.tasks, self.storage, self.workers)
        self.graph.check_coverage(self.config, aliases)
        self.skip_residency = ffn_placement(self.graph, flags)
        self.skip_exchanges = (redundant_input_replicas(self.graph)
                               if flags.intersection(('budget', 'sharedA')) else set())
        self.order = [origin[i] for i in order]
        for tile in tiles:
            require(self.graph.users[tile['writer'], 0] == set(tile['wo']),
                    f'Wo coverage changed {tile}')
        self.proof = dict(policy=policy, source=str(src), original_tasks=self.header[2], reordered=moved,
                          resolved=sorted(flags),
                          extra_projection_tasks=len(tasks)-self.header[2],
                          packed_gate_up=bool(self.config.get('ffn_packed_512')),
                          static_ffn_spills=len(self.skip_residency),
                          omitted_replicas=sorted(self.skip_exchanges),
                          final_writers_by_worker=distribution, removed_copy_tasks=sorted(origin[i] for i in removed),
                          validation_views=len(aliases), attention_tiles=len(tiles),
                          logical_checks=len(self.checks), original_tile_oracle_exact=True)
        self.manifest.update(tasks=len(self.tasks), validation_views=aliases)
        update_assignments(self.manifest, self.tasks, self.storage)
        self.config['static_prefill'] = policy

    def emit(self, path):
        self.manifest['dataflow'] = plan(self, path)
        if self.skip_residency:
            self.manifest['dataflow']['ffn_hbm'] = sorted(self.skip_residency)
        (path / 'manifest.json').write_text(json.dumps(self.manifest) + '\n')
        (path / 'original_task_ids.json').write_text(json.dumps(self.order) + '\n')
        self.proof.update(self.graph.export(path))
        (path / 'attention_tiles.json').write_text(json.dumps(self.tiles) + '\n')
        (path / 'compile.json').write_text(json.dumps(self.proof, indent=2) + '\n')

    def save(self, path):
        path.mkdir()
        self.emit(path)
        image = path / 'program.bin'
        initial = serialize(image, self.source, self.header, self.tasks)
        if self.layouts:
            packed_oracle(self.source, path, self.layouts)
        else:
            os.link(self.source / 'golden.bin', path / 'golden.bin')
        (path / 'initial.sha256').write_text(initial + '\n')
        return image

    def validate(self, path):
        import run
        validation = run.validate(path)
        require(validation['total_tensors'] == len(self.checks) and validation['cache_exact'],
                'Incomplete original oracle validation')
        return validation


def offline(work, shape, policy):
    from campaign import source, check_config, digest, plan_files
    src = source(shape, policy)
    model = Compiled(src, policy)
    check_config(model.config)
    path = work / 'plans' / f'{shape}-{policy}'
    path.mkdir(parents=True)
    model.emit(path)
    if policy == 'direct' or (shape, policy) == ('s1024', 'ffn'):
        require(model.tasks == read_tasks(src / 'program.bin')[1], 'Disabled task drift')
        require({p.name: digest(p) for p in plan_files(path)} ==
                {p.name: digest(p) for p in plan_files(src)}, 'Disabled plan drift')
    print(path.name, len(model.tasks), model.proof['edges'], len(model.tiles), 'tiles', flush=True)


if __name__ == '__main__':
    import argparse
    from campaign import run_config, SHAPES
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True,
                        help='New plans/ or images/ subdirectories will be created here.')
    parser.add_argument('--source', type=Path, help='Serialize from one compatible frozen pure Prefill graph.')
    parser.add_argument('--shapes', choices=SHAPES, nargs='+', default=SHAPES)
    parser.add_argument('--policies', nargs='+', default=['direct', 'spread', 'inline'])
    args = parser.parse_args()
    run_config()
    if args.source:
        from campaign import check_config
        for policy in args.policies:
            model = Compiled(args.source.resolve(), policy)
            check_config(model.config)
            target = args.workspace.resolve() / 'images' / policy
            target.parent.mkdir(parents=True, exist_ok=True)
            print(model.save(target))
        raise SystemExit(0)
    for shape in args.shapes:
        for policy in args.policies:
            offline(args.workspace.resolve(), shape, policy)
