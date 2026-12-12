"""Tests for stock_analyzer/followed_signal.py (the shared followed_signal reader)."""
import numpy as np
import pandas as pd
import pytest

from stock_analyzer.followed_signal import normalise

pytestmark = pytest.mark.fast


@pytest.mark.parametrize("v, want", [
    (True, True), (False, False),
    (np.True_, True), (np.False_, False),
    ("yes", True), ("YES", True), ("  Yes ", True),
    ("no", False), ("No", False), (" NO\n", False),
    ("discretionary", None), ("Discretionary", None),
    ("", None), ("   ", None), (None, None),
    (float("nan"), None), (pd.NA, None), (pd.NaT, None),
    ("true", None), ("y", None), ("maybe", None),
    (1, None), (0, None), (1.0, None),
])
def test_normalise(v, want):
    assert normalise(v) is want
