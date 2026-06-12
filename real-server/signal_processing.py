"""Pure signal-processing helpers for PPG/ECG.

These run on the raw samples the ESP32 streams, so they're fully unit-testable
with synthetic signals (no hardware). Accuracy is not the project goal — the
brief asks only for plausible pulse rate / SpO2 — so the methods are simple and
robust rather than clinical.
"""
import math
from collections import deque


class HrMonitor:
    """Stabilises a per-batch HR stream for display: keeps a time-windowed
    history and reports its MEDIAN (rejects occasional T-wave/noise double-counts),
    and throttles output to once per `update_sec`. Time advances via the `dt`
    (sample-seconds) passed to update(), so it's deterministic and clock-free."""

    def __init__(self, smooth_sec=5.0, update_sec=1.0):
        self.smooth_sec = float(smooth_sec)
        self.update_sec = float(update_sec)
        self._hist = deque()  # (t, hr)
        self._t = 0.0
        self._last_emit = None

    def update(self, hr, dt):
        self._t += dt
        if hr is not None:
            self._hist.append((self._t, hr))
        cutoff = self._t - self.smooth_sec
        while self._hist and self._hist[0][0] < cutoff:
            self._hist.popleft()

    def due(self):
        if not self._hist:
            return False
        return self._last_emit is None or (self._t - self._last_emit) >= self.update_sec

    def value(self):
        vals = sorted(h for _, h in self._hist)
        if not vals:
            return None
        return vals[len(vals) // 2]

    def emit(self):
        self._last_emit = self._t
        return self.value()


class _Biquad:
    """Single biquad IIR section (RBJ cookbook), Direct Form I, pure Python."""

    def __init__(self, b0, b1, b2, a0, a1, a2):
        self.b0 = b0 / a0
        self.b1 = b1 / a0
        self.b2 = b2 / a0
        self.a1 = a1 / a0
        self.a2 = a2 / a0
        self.x1 = self.x2 = self.y1 = self.y2 = 0.0

    def process(self, x):
        y = (self.b0 * x + self.b1 * self.x1 + self.b2 * self.x2
             - self.a1 * self.y1 - self.a2 * self.y2)
        self.x2, self.x1 = self.x1, x
        self.y2, self.y1 = self.y1, y
        return y


def _highpass(fs, f0, q=0.707):
    w0 = 2 * math.pi * f0 / fs
    c, s = math.cos(w0), math.sin(w0)
    alpha = s / (2 * q)
    return _Biquad((1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + alpha, -2 * c, 1 - alpha)


def _lowpass(fs, f0, q=0.707):
    w0 = 2 * math.pi * f0 / fs
    c, s = math.cos(w0), math.sin(w0)
    alpha = s / (2 * q)
    return _Biquad((1 - c) / 2, 1 - c, (1 - c) / 2, 1 + alpha, -2 * c, 1 - alpha)


def _notch(fs, f0, q=30.0):
    w0 = 2 * math.pi * f0 / fs
    c, s = math.cos(w0), math.sin(w0)
    alpha = s / (2 * q)
    return _Biquad(1.0, -2 * c, 1.0, 1 + alpha, -2 * c, 1 - alpha)


class EcgFilter:
    """Real-time ECG cleanup: cascaded biquads — high-pass (baseline wander),
    low-pass (muscle/high-freq noise), and a mains notch (50/60 Hz). Stateful
    across samples; pure Python (no numpy/scipy)."""

    def __init__(self, sample_rate_hz=240, notch_hz=60.0,
                 hp_hz=0.5, lp_hz=40.0, notch_q=30.0):
        self._sections = [
            _highpass(sample_rate_hz, hp_hz),
            _lowpass(sample_rate_hz, lp_hz),
            _notch(sample_rate_hz, notch_hz, notch_q),
        ]

    def process(self, x):
        y = float(x)
        for sec in self._sections:
            y = sec.process(y)
        return y

    def process_batch(self, samples):
        return [self.process(v) for v in samples]


def _detect_peaks(samples, min_distance):
    """Indices of local maxima above a DC-robust threshold, spaced >= min_distance."""
    n = len(samples)
    if n < 3:
        return []
    mean = sum(samples) / n
    hi = max(samples)
    threshold = mean + 0.25 * (hi - mean)  # ride above the DC level
    peaks = []
    last = -min_distance - 1
    for i in range(1, n - 1):
        if (
            samples[i] > samples[i - 1]
            and samples[i] >= samples[i + 1]
            and samples[i] > threshold
            and (i - last) >= min_distance
        ):
            peaks.append(i)
            last = i
    return peaks


def estimate_hr_bpm(samples, sample_rate_hz, min_bpm=40, max_bpm=200):
    """Heart rate (bpm) from a (PPG or ECG) waveform via peak intervals.

    Returns None when there isn't enough signal or the result is implausible.
    """
    if len(samples) < sample_rate_hz:  # need ~1 second of data
        return None
    min_distance = max(1, int(sample_rate_hz * 60 / max_bpm))
    peaks = _detect_peaks(samples, min_distance)
    if len(peaks) < 2:
        return None
    intervals = [peaks[i + 1] - peaks[i] for i in range(len(peaks) - 1)]
    intervals.sort()
    median = intervals[len(intervals) // 2]
    if median <= 0:
        return None
    bpm = 60.0 * sample_rate_hz / median
    if bpm < min_bpm or bpm > max_bpm:
        return None
    return round(bpm, 1)


def _ac_dc(samples):
    """(peak-to-peak AC, mean DC) of a sample window."""
    dc = sum(samples) / len(samples)
    ac = max(samples) - min(samples)
    return ac, dc


def compute_spo2(ir, red):
    """SpO2 (%) via the standard ratio-of-ratios, clamped to a plausible range.

    R = (AC_red/DC_red) / (AC_ir/DC_ir);  SpO2 ~= 110 - 25*R  (common empirical
    fit). Returns None for degenerate input.
    """
    if not ir or not red:
        return None
    ac_ir, dc_ir = _ac_dc(ir)
    ac_red, dc_red = _ac_dc(red)
    if dc_ir <= 0 or dc_red <= 0 or ac_ir <= 0:
        return None
    r = (ac_red / dc_red) / (ac_ir / dc_ir)
    spo2 = 110.0 - 25.0 * r
    spo2 = max(70.0, min(100.0, spo2))
    return round(spo2, 1)
