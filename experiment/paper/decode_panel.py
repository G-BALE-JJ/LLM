"""Prove Decode panel grouping on a sealed task graph before runtime lowering."""
from collections import defaultdict
import re


SCORE = re.compile(r'decode(\d+)\.l(\d+)\.head(\d+)\.q0\.k(\d+)\.score')


def describe(tasks, manifest, dependencies, group_size):
    """Return read-only panel metadata without changing the task graph or oracle."""
    from graph import Storage

    cfg = manifest['config']
    heads, kv_heads = cfg['heads'], cfg['kv_heads']
    ratio, remainder = divmod(heads,kv_heads)
    if remainder or group_size not in (1,ratio) or group_size>4 or len(tasks)!=len(dependencies):
        raise ValueError('Unsupported Decode panel geometry')
    storage = Storage(manifest['checks'])
    caches = {(r['layer'],r['head']):r for r in manifest['cache']}
    commits = {}
    softmax = {}
    value_products = {}
    for i, task in enumerate(tasks):
        if task[2]!=1:
            continue
        if task[3]==8:
            commits[task[30],task[20],task[21]]=i
        elif task[3]==4:
            softmax[task[4]]=i
        elif task[3]==1 and task[16]==2:
            value_products[task[4]]=i

    groups = defaultdict(list)
    for i, qk in enumerate(tasks):
        if (qk[2],qk[3],qk[16])!=(1,1,1):
            continue
        label = storage.name(qk[6])
        match = SCORE.fullmatch(label)
        if not match:
            raise ValueError(f'No Decode head label for QK task {i}')
        step,layer,head,tile = map(int,match.groups())
        sf = softmax[qk[6]]
        s = tasks[sf]
        pv = value_products[s[6]]
        v = tasks[pv]
        kv_head = head//ratio
        cache = caches[layer,kv_head]
        commit = commits[step,layer,kv_head]
        pos = cfg['prompt']+step-1
        first = tile*64
        rows = min(64,pos+1-first)
        stride = cache['dim']*2
        k_addr, v_addr = (cache[key]+first*stride for key in ('k_address','v_address'))
        if not (0<rows<=64 and pos<cache['capacity'] and head<heads
                and qk[30]==s[30]==v[30]==step and qk[7]==s[7]==v[7]==1
                and qk[8]==s[8]==v[9]==rows and qk[9]==v[8]==s[20]==cache['dim']
                and s[21]==tile and s[22]==(pos+64)//64 and (s[24],s[25])==(first,pos)
                and (qk[5],qk[12],qk[13])==(k_addr,2,stride)
                and (v[5],v[12],v[13])==(v_addr,stride,2)
                and i in dependencies[sf] and sf in dependencies[pv]
                and commit in dependencies[i] and commit in dependencies[pv]):
            raise ValueError(f'Decode panel dependency, shape or mask differs at QK task {i}')
        groups[step,layer,kv_head,head//group_size,tile].append(dict(
            head=head, online_job=s[23], query_address=qk[4], qk_task=i, softmax_task=sf,
            pv_task=pv, score_address=qk[6], p_address=s[6], scale_address=s[27],
            pv_output_address=v[6], qk_dependencies=dependencies[i], pv_dependencies=dependencies[pv],
            position=pos, valid_rows=rows, k=k_addr, v=v_addr, stride=stride, commit=commit))

    records = []
    for (step,layer,kv_head,group,tile), members in sorted(groups.items()):
        members.sort(key=lambda row:row['head'])
        shared = ('position','valid_rows','k','v','stride','commit')
        panel = {key:members[0][key] for key in shared}
        if (len(members)!=group_size or [m['head'] for m in members]!=list(range(
                group*group_size,(group+1)*group_size))
                or any({key:row[key] for key in shared}!=panel for row in members)):
            raise ValueError('Decode panel members disagree on the authoritative K/V view')
        for row in members:
            for key in shared:
                del row[key]
        records.append(dict(step=step,layer=layer,kv_head=kv_head,group=group,tile=tile,
                            **panel,readers=members))
    expected_tiles = sum((cfg['prompt']+step+63)//64 for step in range(1,cfg['decode']+1))
    if len(records)!=cfg['layers']*(heads//group_size)*expected_tiles:
        raise ValueError('Decode panel coverage is incomplete')
    return dict(version=1, group_size=group_size, tile_rows=64, panels=records)


def lower(tasks, manifest, sidecar, size):
    """Fuse only QK and PV. Row views keep each SFU request and oracle independent."""
    from graph import Storage

    storage = Storage(manifest['checks'])
    writers = {t[6]:i for i,t in enumerate(tasks) if t[2]==1 and t[6]}
    views = []
    rewrites = {}
    panels = defaultdict(list)
    consumed = set()

    def packed(name, fields, members, cols, elem):
        nonlocal size
        size = (size+63)//64*64
        stride = cols*elem
        base = size
        size += 4*stride
        views.append(dict(name=name,address=base,rows=4,cols=cols,rs=stride,cs=elem,elem=elem))
        for row, member in enumerate(members):
            source = member[fields]
            view = {'address':base+row*stride,'rs':stride,'cs':elem}
            rewrites[source] = view
            manifest.setdefault('validation_views',{})[storage.name(source)] = view
        return base,stride

    for identity,panel in enumerate(sidecar['panels'],1):
        step,layer,group,tile = (panel[key] for key in ('step','layer','group','tile'))
        members = panel['readers']
        if len(members)!=4:
            raise ValueError('Only four-row GEMM panels are lowered')
        worker = group*2
        dim = tasks[members[0]['softmax_task']][20]
        valid = panel['valid_rows']
        prefix=f'decode{step}.l{layer}.panel{group}.k{tile}'
        score,score_rs=packed(prefix+'.score','score_address',members,valid,4)
        prob,prob_rs=packed(prefix+'.p','p_address',members,valid,2)
        output,output_rs=packed(prefix+'.pv','pv_output_address',members,dim,2)
        qk = tasks[members[0]['qk_task']].copy()
        pv = tasks[members[0]['pv_task']].copy()
        if [r['query_address'] for r in members]!=[qk[4]+row*dim*2 for row in range(4)]:
            raise ValueError('Decode Q heads do not form an in-place contiguous view')
        qk[1],qk[6],qk[7],qk[10],qk[14],qk[29] = worker,score,4,dim*2,score_rs,identity
        pv[1],pv[4],pv[6],pv[7],pv[10],pv[14],pv[29] = worker,prob,output,4,prob_rs,output_rs,identity
        sfus, updates = [], []
        for member in members:
            sfu = member['softmax_task']
            label = storage.name(member['score_address']).removesuffix('.score')
            old,out = (writers[storage.by_name[label+'.'+role]['address']] for role in ('old','out'))
            indices = {member['qk_task'],sfu,member['pv_task'],old,out}
            if consumed & indices:
                raise ValueError('One Decode task belongs to several panels')
            consumed.update(indices)
            sfu_task = tasks[sfu].copy()
            sfu_task[1],sfu_task[29] = worker,identity
            sfus.append(sfu_task)
            updates.extend((old,out))
        panels[step,layer].append((min(r['qk_task'] for r in members),qk,sfus,pv,updates))

    blocks = {}
    for group in panels.values():
        rows = []
        for _,qk,sfus,pv,updates in group:
            rows.extend((qk,*sfus,pv,*updates))
        blocks[min(p[0] for p in group)] = rows

    lowered = []
    for i, task in enumerate(tasks):
        for x in blocks.get(i,()):
            if isinstance(x,int):
                row = tasks[x].copy()
                head = int(storage.name(row[6]).split('.head')[1].split('.')[0])
                row[1] = head//4*2
            else:
                row = x
            lowered.append(row)
        if i not in consumed:
            row = task.copy()
            if row[2]==1 and row[3]==3:
                name=storage.name(row[4])
                head = re.search(r'\.head(\d+)(?:\.|$)',name)
                if head:
                    row[1]=int(head[1])//4*2
            lowered.append(row)

    stride_fields = ((4,10,11),(5,12,13),(6,14,15))
    for row in lowered:
        if not row[2]:
            continue
        for addr,rs,cs in stride_fields:
            view = rewrites.get(row[addr])
            if view is not None:
                row[addr],row[rs],row[cs] = (view[key] for key in ('address','rs','cs'))
    # Wave labels identify dispatch records in exact dependency mode.
    boundary = next(i for i,t in enumerate(lowered) if t[3]==7)
    first_wave = 1+max(t[0] for t in lowered[:boundary])
    for i in range(boundary,len(lowered)):
        lowered[i][0] = first_wave+i-boundary
    manifest['decode_panel_storage_views']=views
    manifest['decode_panel_hbm_size']=size
    return lowered
