"""Pure signal-processing helpers for PPG/ECG.

These run on the raw samples the ESP32 streams, so they're fully unit-testable
with synthetic signals (no hardware). Accuracy is not the project goal — the
brief asks only for plausible pulse rate / SpO2 — so the methods are simple and
robust rather than clinical.
"""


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
