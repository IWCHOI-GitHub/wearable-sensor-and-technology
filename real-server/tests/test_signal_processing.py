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


def _p2p(xs):
    return max(xs) - min(xs)


class TestEstimateHrEcg:
    """Pan-Tompkins-style QRS detector: must ignore T-waves (which the simple
    peak detector double-counts) and recover the true rate."""

    def test_recovers_72_bpm_with_t_waves_and_mains(self):
        fs, bpm = 240, 72
        period = int(fs * 60 / bpm)  # 200
        raw = []
        for i in range(fs * 8):
            ph = i % period
            d = min(ph, period - ph)
            qrs = math.exp(-(d * d) / (2 * 2.0 * 2.0))            # sharp R
            dt = ph - int(0.33 * fs)
            twave = 0.45 * math.exp(-(dt * dt) / (2 * 9.0 * 9.0))  # broad T (would fool simple detector)
            mains = 0.2 * math.sin(2 * math.pi * 60.0 * i / fs)
            raw.append(1.0 + qrs + twave + mains)
        hr = sp.estimate_hr_ecg(raw, fs)
        assert hr is not None and 69 <= hr <= 75

    def test_too_short_returns_none(self):
        assert sp.estimate_hr_ecg([0.0] * 100, 240) is None


class TestEstimateHrPpg:
    """PPG HR via a pulse-band filter: must ignore the dicrotic notch (secondary
    bump) that makes the raw peak detector report ~2x."""

    def test_recovers_72_bpm_despite_dicrotic_notch(self):
        fs, bpm = 100, 72
        period = int(fs * 60 / bpm)
        raw = []
        for i in range(fs * 8):
            ph = (i % period) / period
            main = math.exp(-((ph - 0.15) ** 2) / (2 * 0.05 ** 2))
            dicrotic = 0.5 * math.exp(-((ph - 0.45) ** 2) / (2 * 0.06 ** 2))
            raw.append(50000 + 800 * (main + dicrotic) + 40 * math.sin(2 * math.pi * 6 * i / fs))
        hr = sp.estimate_hr_ppg(raw, fs)
        assert hr is not None and 69 <= hr <= 75

    def test_too_short_returns_none(self):
        assert sp.estimate_hr_ppg([0.0] * 50, 100) is None


class TestHrMonitor:
    """Smooths per-batch HR (median over a window) + throttles emission.
    Time is fed as sample-seconds (dt) so it's deterministic without a clock."""

    def test_median_rejects_outlier(self):
        m = sp.HrMonitor(smooth_sec=10.0, update_sec=0.0)
        for hr in [72, 72, 144, 71, 73]:  # 144 = T-wave double-count
            m.update(hr, dt=0.1)
        assert m.value() == 72

    def test_value_none_when_empty(self):
        assert sp.HrMonitor().value() is None

    def test_drops_estimates_older_than_window(self):
        m = sp.HrMonitor(smooth_sec=1.0, update_sec=0.0)
        m.update(200, dt=0.0)            # stale outlier at t=0
        for _ in range(20):              # advance ~2s of 70 bpm
            m.update(70, dt=0.1)
        assert 68 <= m.value() <= 72     # the t=0 outlier fell out of the window

    def test_throttle_emits_at_update_interval(self):
        m = sp.HrMonitor(smooth_sec=10.0, update_sec=1.0)
        m.update(72, dt=0.1)
        assert m.due() is True           # first reading available promptly
        m.emit()
        m.update(72, dt=0.1)
        assert m.due() is False          # <1s since last emit
        for _ in range(10):
            m.update(72, dt=0.1)         # +1s
        assert m.due() is True


class TestEcgFilter:
    """Real-time ECG cleanup: HPF ~0.5Hz (baseline) + LPF ~40Hz + 60Hz notch."""

    def test_attenuates_60hz_mains(self):
        fs = 240
        f = sp.EcgFilter(sample_rate_hz=fs, notch_hz=60.0)
        x = sine(60.0, fs=fs, seconds=2.0, amp=1.0)
        y = [f.process(v) for v in x]
        tail = y[fs:]  # after warmup (>=1s)
        # 60 Hz should be strongly suppressed by the notch.
        assert _p2p(tail) < 0.3 * _p2p(x)

    def test_passes_heart_rate_band(self):
        fs = 240
        f = sp.EcgFilter(sample_rate_hz=fs, notch_hz=60.0)
        x = sine(1.2, fs=fs, seconds=4.0, amp=1.0)  # ~72 bpm, in-band
        y = [f.process(v) for v in x]
        tail = y[fs:]
        assert _p2p(tail) > 0.5 * _p2p(x)  # mostly preserved

    def test_removes_dc_offset(self):
        fs = 240
        f = sp.EcgFilter(sample_rate_hz=fs, notch_hz=60.0)
        x = sine(1.2, fs=fs, seconds=4.0, dc=2000.0, amp=50.0)
        y = f.process_batch(x)
        tail = y[2 * fs:]  # after ~2s the 0.5Hz high-pass transient has settled
        assert abs(sum(tail) / len(tail)) < 20.0  # DC (2000) removed

    def test_output_is_finite(self):
        fs = 240
        f = sp.EcgFilter(sample_rate_hz=fs, notch_hz=60.0)
        for v in sine(1.2, fs=fs, seconds=2.0, dc=1500.0, amp=80.0):
            y = f.process(v)
            assert math.isfinite(y)

    def test_hr_recovered_from_noisy_ecg_after_filter(self):
        fs = 240
        bpm = 72
        period = int(fs * 60 / bpm)  # 200 samples
        # realistic narrow QRS (Gaussian, not a 1-sample impulse) + 60Hz mains + DC
        raw = []
        for i in range(fs * 6):
            phase = i % period
            d = min(phase, period - phase)  # samples to nearest beat
            qrs = math.exp(-(d * d) / (2 * 3.0 * 3.0))
            mains = 0.4 * math.sin(2 * math.pi * 60.0 * i / fs)
            raw.append(2000.0 + qrs + mains)
        f = sp.EcgFilter(sample_rate_hz=fs, notch_hz=60.0)
        filtered = f.process_batch(raw)
        hr = sp.estimate_hr_bpm(filtered[fs:], sample_rate_hz=fs)  # skip warmup
        assert hr is not None and 66 <= hr <= 78

    def test_lower_lowpass_filters_more_strongly(self):
        # The lp_hz knob must actually change strength: a 20 Hz cutoff should
        # attenuate a 35 Hz component more than the default 40 Hz cutoff.
        fs = 240
        x = sine(35.0, fs=fs, seconds=2.0, amp=1.0)
        default = sp.EcgFilter(sample_rate_hz=fs, lp_hz=40.0)
        strong = sp.EcgFilter(sample_rate_hz=fs, lp_hz=20.0)
        yd = default.process_batch(x)[fs:]
        ys = strong.process_batch(x)[fs:]
        assert _p2p(ys) < _p2p(yd)

    def test_process_batch_matches_process(self):
        fs = 240
        x = sine(1.2, fs=fs, seconds=1.0, amp=1.0)
        a = sp.EcgFilter(sample_rate_hz=fs)
        b = sp.EcgFilter(sample_rate_hz=fs)
        seq = [a.process(v) for v in x]
        batch = b.process_batch(x)
        assert seq == batch
