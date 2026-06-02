"""Tests for server-side PPG/ECG signal processing (pure functions).

The firmware sends raw samples; HR (peak detection), SpO2 (ratio-of-ratios) and
R-peak HR are computed here so they can be verified with synthetic signals
without any hardware.
"""
import math

import signal_processing as sp


def sine(freq_hz, fs, seconds, dc=0.0, amp=1.0):
    n = int(fs * seconds)
    return [dc + amp * math.sin(2 * math.pi * freq_hz * i / fs) for i in range(n)]


class TestEstimateHrBpm:
    def test_detects_75_bpm_from_clean_sine(self):
        # 1.25 Hz == 75 bpm
        samples = sine(1.25, fs=100, seconds=6)
        hr = sp.estimate_hr_bpm(samples, sample_rate_hz=100)
        assert hr is not None
        assert 72 <= hr <= 78

    def test_detects_hr_with_dc_offset(self):
        # Real PPG rides a large DC component; peak detection must be DC-robust.
        samples = sine(1.0, fs=100, seconds=6, dc=50000.0, amp=300.0)  # 60 bpm
        hr = sp.estimate_hr_bpm(samples, sample_rate_hz=100)
        assert hr is not None
        assert 57 <= hr <= 63

    def test_too_few_samples_returns_none(self):
        assert sp.estimate_hr_bpm([0.0, 1.0, 0.0], sample_rate_hz=100) is None

    def test_flat_signal_returns_none(self):
        assert sp.estimate_hr_bpm([5.0] * 500, sample_rate_hz=100) is None


class TestComputeSpo2:
    def test_returns_plausible_value_for_known_ratio(self):
        # ir ac/dc = 20/100 = 0.2 ; red ac/dc = 10/100 = 0.1 ; R = 0.5
        # spo2 = 110 - 25*0.5 = 97.5
        ir = [90.0, 110.0] * 50    # dc 100, p2p 20
        red = [95.0, 105.0] * 50   # dc 100, p2p 10
        spo2 = sp.compute_spo2(ir, red)
        assert spo2 is not None
        assert 96.0 <= spo2 <= 99.0

    def test_clamps_to_100_max(self):
        # Very small R -> formula would exceed 100, must clamp.
        ir = [1000.0, 1400.0] * 50   # large ac/dc
        red = [1000.0, 1001.0] * 50  # tiny ac/dc -> tiny R
        spo2 = sp.compute_spo2(ir, red)
        assert spo2 is not None
        assert spo2 <= 100.0

    def test_zero_dc_returns_none(self):
        assert sp.compute_spo2([0.0] * 10, [0.0] * 10) is None

    def test_empty_returns_none(self):
        assert sp.compute_spo2([], []) is None
