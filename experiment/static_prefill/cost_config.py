"""Isolated target-CPU experiment. No connection to the Prefill simulator."""
import os
from pathlib import Path
import sys

import sst

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prefill_guest_config import attach

sst.setProgramOption('timebase', '1ps')
sst.setStatisticLoadLevel(1)
sst.setStatisticOutput('sst.statOutputCSV', {'filepath': str(Path.cwd() / 'stats.csv')})
cpu = attach(None, os.environ['PREFILL_COST_GUEST'])
cpu.enableAllStatistics({'type': 'sst.AccumulatorStatistic'})
