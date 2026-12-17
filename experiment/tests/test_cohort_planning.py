"""Small deterministic checks for offline L1 accounting and decisions."""
from copy import deepcopy
from pathlib import Path
from random import Random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'static_prefill'))
from ffn_planner import benefit, evaluate, exhaustive, solve
from group_timing import eligibility, peer_ready
from lm_columns import assignment, apply, page_count
from lm_transport import logical
from pipeline_trace import lm_metrics
from window_budget import budget


class Readiness(unittest.TestCase):
    def test_streaming_can_precede_task_retirement(self):
        self.assertEqual(eligibility(110,105,98),(98,'peer'))
        self.assertEqual(eligibility(110,105,None),(105,'tiles'))
        self.assertEqual(eligibility(110),(110,'dag'))
        self.assertEqual(eligibility(90,91,92),(90,'dag'))

    def test_all_receivers_and_externals(self):
        # Two local stripes. Retiring internal SFU dependencies are not
        # prerequisites to streaming launch. Both actual tile ACKs are.
        deps = [[], [], [0], [1,2], [2,3], [2,3]]
        args = ((4,5), {2,3}, deps, [10,23,100,103,200,205])
        self.assertEqual(peer_ready(*args,{4:12,5:17}),(23,23,17,2))
        self.assertEqual(peer_ready(*args,{4:12,5:30}),(30,23,30,2))
        with self.assertRaises(KeyError):
            peer_ready(*args,{4:12})

    def test_lm_cycles_close(self):
        jobs = [dict(worker=w,wave=k,dispatch=100+(k-1)*40,retire=100+k*40+w,
                     last_mac_done=90+k*40,write_to_end=5,mac_span=24,end_after_mac=10)
                for w in (0,1) for k in (1,2)]
        perf = dict(request_start_cycle=1,token_ready_cycles=[195],ttft_cycles=194)
        got = lm_metrics(jobs,perf)
        self.assertEqual([got[k] for k in ('pre_lm','lm_span','post_lm')],[99,81,14])
        self.assertEqual([got[k] for k in ('critical_output','critical_mac','critical_other')],[20,48,13])
        with self.assertRaisesRegex(ValueError,'TTFT'):
            lm_metrics(jobs,dict(perf,ttft_cycles=195))


class Window(unittest.TestCase):
    def budget_case(self,leader,gate):
        cfg=dict(ltcm_page_bytes=4096,ltcm_directory_entries=72,ltcm_down_private_c=True,
                 ltcm=dict(gm_sram=dict(bytes=2**21),te_partial_c_sram=dict(bytes=65536)),
                 ltcm_protect_dma_window=True,ltcm_prefill_defer_window_c=True)
        return budget(cfg,leader,gate,True,(128,8),[0]*7+[64,2048,8192],[0]*7+[64,512,2048])

    def test_distributor_extra_rings(self):
        for leader,gate,free,entries,ok in [(True,True,64,54,0),(True,False,80,55,1),
                                           (False,True,80,56,1),(False,False,96,57,1)]:
            with self.subTest(leader=leader,gate=gate):
                got=self.budget_case(leader,gate)
                self.assertEqual(got['protected_c'],112)
                self.assertEqual(got['predicted_required'],80)
                self.assertEqual(got['predicted_required_entries'],17)
                self.assertEqual((got['predicted_free'],got['predicted_entries'],got['eligible']),
                                 (free,entries,ok))


class Planner(unittest.TestCase):
    def test_partner_changes_amortized_choice(self):
        left=[dict(end=100,saving=20),dict(end=100,saving=18)]
        right=[dict(end=150,saving=5),dict(end=100,saving=16)]
        solo=solve([left,right],1,False)
        joint=solve([left,right],1,True)
        self.assertEqual(solo['selected'],[[0],[1]])
        self.assertEqual(joint['selected'],[[1],[1]])
        self.assertEqual(joint['score'],16)
        self.assertEqual(evaluate([left,right],solo['selected']),0)
        self.assertEqual(solo['transitions'],joint['transitions'])
        self.assertEqual(solve([left,right[::-1]],1,False)['selected'][0],[0])

    def test_dp_matches_exhaustive_small_graph(self):
        rng=Random(662)
        for length in range(2,8):
            for limit in range(min(length,3)+1):
                costs=[[dict(end=rng.randrange(80,111),saving=rng.randrange(-3,21))
                        for _ in range(length)] for _ in range(2)]
                joint=solve(costs,limit,True)
                self.assertEqual(joint['score'],exhaustive(costs,limit)[0])
                self.assertEqual(joint['score'],evaluate(costs,joint['selected']))
                chosen=solve(costs,limit,False)['selected']
                for side,ids in zip(costs,chosen,strict=True):
                    self.assertEqual(ids,sorted(sorted(range(length),
                                     key=lambda i:-side[i]['saving'])[:limit]))

    def test_budget_and_determinism(self):
        seq=[dict(end=40,saving=5)]*4
        self.assertEqual(solve([seq,seq],2,True)['selected'],[[0,1],[0,1]])
        with self.assertRaises(ValueError):
            solve([seq,seq],5,True)
        with self.assertRaises(ValueError):
            solve([seq[1:],seq],2,False)
        self.assertEqual(benefit(seq[0],seq[0],1,0,True),0)


class Columns(unittest.TestCase):
    def test_node_mapping(self):
        for addr in [0,31,4095,4096,16383,1532145664]:
            page,r = divmod(addr,4096)
            self.assertEqual(logical(page%4,page//4*4096+r),addr)
        self.assertEqual(page_count(0,8192),2)
        self.assertEqual(page_count(2048,8192),3)

    def test_first_wave_aligns_without_moving_output_semantics(self):
        widths=[8192]*16+[7936]*4+[7808]*12
        result=assignment(widths,2048,{0,16})
        self.assertEqual((result['first_pages_before'],result['first_pages']),(45,30))
        self.assertEqual(result['prefix'],6)
        tasks=[[0]*40 for _ in widths]
        for i,w in enumerate(widths):
            tasks[i][8],tasks[i][13]=w//2,4096
        before=deepcopy(tasks)
        plan=dict(result,jobs=list(range(len(widths))),widths=widths,output=2048,weights=1024)
        apply(tasks,plan)
        cursor=2048
        for t in sorted(tasks,key=lambda t:t[6]):
            self.assertEqual(t[6],cursor)
            self.assertEqual(t[5],1024+(t[6]-2048)//2*4096)
            cursor+=t[8]*2
        self.assertEqual(cursor-2048,128256*2)
        for t,old in zip(tasks,before,strict=True):
            self.assertEqual(t[:5]+t[7:],old[:5]+old[7:])
        plan['starts'][0]+=128
        with self.assertRaises(ValueError):
            apply(tasks,plan)

    def test_zero_gain_is_noop(self):
        widths=[8192]*16+[7936]*4+[7808]*12
        for base in (0,64,1984):
            result=assignment(widths,base,{0,16})
            self.assertEqual(result['prefix'],0)
            self.assertEqual(result['starts'],[base+sum(widths[:i]) for i in range(len(widths))])
        with self.assertRaises(ValueError):
            assignment([8192,7809],0,set())


if __name__=='__main__':
    unittest.main()
