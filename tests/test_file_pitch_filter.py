"""Test the real Harvest filter path without loading a voice model."""
import unittest
from unittest.mock import patch
import numpy as np
from scipy import signal
from infer.modules.vc import pipeline


class PitchFilterTests(unittest.TestCase):
    def test_four_levels_apply_distinct_median_windows(self):
        engine=pipeline.Pipeline.__new__(pipeline.Pipeline)
        engine.sr=16000;engine.window=160
        source=np.full(60,200.0)
        source[10]=400;source[20:22]=400;source[35:38]=400
        results=[]
        for width in (0,3,5,7):
            with patch.object(pipeline,'cache_harvest_f0',return_value=source.copy()):
                _,actual=engine.get_f0('test-filter',np.zeros(9600),60,0,'harvest',width)
            expected=source if width==0 else signal.medfilt(source,width)
            np.testing.assert_array_equal(actual,expected)
            results.append(actual)
        self.assertEqual(len({tuple(value) for value in results}),4)
        pipeline.input_audio_path2wav.pop('test-filter',None)
