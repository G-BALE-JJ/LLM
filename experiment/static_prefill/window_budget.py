"""Single-reader FFN window budget under the graph's expected release order.

This is a compile-time capacity test. Segment placement, loans, outstanding
ACKs and any actual grant still belong to the existing allocator.
"""
from collections import defaultdict
from graph import words, take, require
from lifetimes import readers


def residual_budget(path, tasks, storage, page):
    data = words(path/'ltcm_resident_groups.bin')
    require(next(data)==2, 'Need grouped residual plan')
    groups = {}
    for _ in range(next(data)):
        next(data)  # earliest reader
        members = take(data)
        for i in members:
            require(i not in groups, 'Duplicate resident group member')
            groups[i] = tuple(members)
    require(next(data,None) is None, 'Trailing resident groups')
    sizes = defaultdict(int)
    entries = defaultdict(set)
    for (i,addr),(users,size) in readers(path).items():
        if storage.name(addr) not in ('prefill.l0.rms2','prefill.l0.residual1'):
            continue
        w = tasks[i][1]
        require(size % page == 0 and all(tasks[j][1]==w for j in users),
                'Unexpected residual view')
        sizes[w] += size//page
        entries[w].add(groups.get(i,(i,)))
    return {w:(sizes[w],len(entries[w])) for w in entries}


def budget(config, leader, gate, up, long_lived, down, producer):
    """Account for Up scratch still closing in the first check cycle."""
    page = config['ltcm_page_bytes']
    ltcm = config['ltcm']
    frames = ltcm['gm_sram']['bytes']//page
    private = ltcm['te_partial_c_sram']['bytes']
    require(page==4096 and frames==512 and private==65536 and config['ltcm_down_private_c']
            and config['ltcm_protect_dma_window'] and config['ltcm_prefill_defer_window_c']
            and down[7:10]==[64,2048,8192] and producer[7:10]==[64,512,2048],
            'Unexpected window resources')
    pair_bytes = producer[7]*producer[8]*2
    # One private B ring each for the current producer and the future Down.
    # The leader separately serves its two four-slot distribution rings.
    ring = 4*64*64*2//page
    consumer_a = 32*down[7]*64*2//page
    live = dict(retained_a=producer[7]*producer[9]*2//page, first_window=consumer_a,
                private_b=2*ring, closing_c=4*producer[7]*64*4//page,
                shared_b=int(leader)*2*ring, long_lived=long_lived[0],
                active_outputs=(int(gate)+int(up))*pair_bytes//page)
    protected = (down[7]*down[8]*4-private)//page
    # Retained A + first window + two B + Up C + protected Down C; add
    # distribution slots, residual handles and selected outputs.
    directory = 6 + 2*int(leader) + long_lived[1] + int(gate)+int(up)
    free = frames-protected-sum(live.values())
    entries = config['ltcm_directory_entries']-directory
    dma = 16
    return dict(**live, protected_c=protected, predicted_free=free, predicted_entries=entries,
                predicted_required=consumer_a+dma, predicted_required_entries=1+dma,
                eligible=int(free>=consumer_a+dma and entries>=1+dma))


def compare_budget(path, tasks, storage, manifest, fifth):
    cfg = manifest['config']
    residents = set(manifest['dataflow']['resident_tasks'])
    long_lived = residual_budget(path,tasks,storage,cfg['ltcm_page_bytes'])
    results = []
    for row in fifth:
        w = row['worker']
        prediction = budget(cfg,w==row['leader'],row['gate'] in residents,row['up'] in residents,
                            long_lived[w],tasks[row['down']],tasks[row['gate']])
        require(prediction['predicted_required']==row['required'] and
                prediction['predicted_required_entries']==row['required_entries'],
                'Hardware threshold mismatch')
        results.append(dict(case=path.name,worker=w,**prediction,
                       actual_free=row['free'], actual_entries=row['entries'],
                       free_error=prediction['predicted_free']-row['free'],
                       entry_error=prediction['predicted_entries']-row['entries'],
                       actual_protected=row['protected'], actual_grant=int(bool(row['early_grant']))))
    return results
