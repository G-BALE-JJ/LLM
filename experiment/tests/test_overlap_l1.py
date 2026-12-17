from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'static_prefill'))
from overlap_l1 import advance_qk


def make_graph(kinds):
    tasks=[]
    for kind in kinds:
        t=[0]*40
        t[3],t[16]={'Q':(1,1),'V':(1,2),'S':(4,0),'A':(2,3),'C':(3,0)}[kind]
        tasks.append(t)
    return SimpleNamespace(tasks=tasks,edges=[{} for _ in tasks])


class OverlapTests(unittest.TestCase):
    def test_pull_preserves_pv_before_update(self):
        graph=make_graph('QQSSVVAAQQ')
        graph.edges[6]={4:{'RAW'}}
        graph.edges[7]={5:{'RAW'}}
        self.assertEqual(advance_qk(graph,1),[0,1,2,3,8,4,5,6,7,9])
        self.assertEqual(advance_qk(graph,2),[0,1,2,3,8,9,4,5,6,7])

    def test_real_dependency(self):
        graph=make_graph('QSV AQ'.replace(' ',''))
        graph.edges[4]={3:{'RAW'}}
        with self.assertRaisesRegex(ValueError,'Illegal order'):
            advance_qk(graph,1)

    def test_two_lane_fence(self):
        graph=make_graph('QSVACQ')
        self.assertEqual(advance_qk(graph,1),list(range(6)))

    def test_short_and_independent_workers(self):
        graph=make_graph('QSVQ')
        graph.tasks[-1][1]=1
        self.assertEqual(advance_qk(graph,1),list(range(4)))
