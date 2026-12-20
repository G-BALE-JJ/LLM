import argparse
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ltcm_geometry import add_arguments, select_config


class CommitTests(unittest.TestCase):
    def config(self, *argv):
        parser = argparse.ArgumentParser()
        add_arguments(parser)
        return select_config(parser, parser.parse_args(argv), True)

    def test_stream_and_split(self):
        for mode in ('stream', 'split'):
            for flag in ('--single-page-commit', '--no-single-page-commit'):
                cfg = self.config('--manager-mode', mode, flag)
                self.assertEqual(cfg['ltcm_single_page_commit'], flag == '--single-page-commit')
                self.assertEqual(cfg['ltcm_rtl_stream'], mode == 'stream')
                self.assertEqual(cfg['ltcm_rtl_split'], mode == 'split')
                self.assertFalse(cfg['ltcm_rtl_direct'])

    def test_compatibility(self):
        self.assertTrue(self.config('--manager-mode', 'direct')['ltcm_single_page_commit'])
        self.assertFalse(self.config('--manager-mode', 'direct', '--no-single-page-commit')['ltcm_single_page_commit'])
        self.assertTrue(self.config('--single-page-commit')['ltcm_rtl_stream'])
        self.assertFalse(self.config('--rtl-timing')['ltcm_single_page_commit'])
