#!/usr/bin/env python3
"""Convert a recorded raw session (.jsonl from recorder.py) into analysis CSVs.

Usage:
    python tools/jsonl_to_csv.py recordings/session_YYYYmmdd_HHMMSS.jsonl

Writes, next to the input:
    <name>.ecg.csv    columns: t_sec, value          (sample-time at 240 Hz)
    <name>.ppg.csv    columns: t_sec, ir, red         (sample-time at 100 Hz)
    <name>.temp.csv   columns: recv_t, value          (epoch seconds, ~1 Hz)

t_sec is a continuous per-signal sample-time (index / sample_rate), handy for
plotting and for re-running the HR algorithm offline.
"""
import csv
import json
import os
import sys

ECG_SR = 240
PPG_SR = 100


def main(path):
    base = path[:-6] if path.endswith(".jsonl") else path
    ecg_rows, ppg_rows, temp_rows = [], [], []
    ecg_i = ppg_i = 0

    with open(path, encoding="utf-8") as f:
        for raw in f:
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
                msg = json.loads(rec["line"])
            except (json.JSONDecodeError, KeyError, TypeError):
                continue  # boot noise / malformed
            mtype = msg.get("type")
            if mtype == "ecg":
                for v in msg.get("raw", []):
                    ecg_rows.append((round(ecg_i / ECG_SR, 4), v))
                    ecg_i += 1
            elif mtype == "ppg":
                ir, red = msg.get("ir", []), msg.get("red", [])
                for j in range(min(len(ir), len(red))):
                    ppg_rows.append((round(ppg_i / PPG_SR, 4), ir[j], red[j]))
                    ppg_i += 1
            elif mtype == "temp":
                temp_rows.append((rec.get("t"), msg.get("value")))

    def write(name, header, rows):
        if not rows:
            return
        out = base + name
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        print(f"  {out}  ({len(rows)} rows)")

    print(f"Converting {path} ...")
    write(".ecg.csv", ["t_sec", "value"], ecg_rows)
    write(".ppg.csv", ["t_sec", "ir", "red"], ppg_rows)
    write(".temp.csv", ["recv_t", "value"], temp_rows)
    if not (ecg_rows or ppg_rows or temp_rows):
        print("  (no ecg/ppg/temp samples found)")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python tools/jsonl_to_csv.py <recording.jsonl>")
    if not os.path.exists(sys.argv[1]):
        sys.exit(f"file not found: {sys.argv[1]}")
    main(sys.argv[1])
