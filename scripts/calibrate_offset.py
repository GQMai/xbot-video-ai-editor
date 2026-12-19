#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Estimate cam2-to-cam1 time offset from two mono 16 kHz wav files.

Convention: t_cam2 = t_cam1 + offset   (positive offset => cam2 timeline is later)

Method: envelope (10 ms RMS) cross-correlation via FFT on the first --window seconds
(default 300 s). Robust to codec noise / slight loudness differences. Verify with >= 10
visual points (burned-in clock, kickoff, whistle) before cutting.

Usage:
  python calibrate_offset.py --cam1-wav cam1.wav --cam2-wav cam2.wav [--window 300] [--out offset.json]
"""
import argparse, json, wave
import numpy as np


def read_wav(path):
    wf = wave.open(path, 'rb')
    sr = wf.getframerate(); n = wf.getnframes(); ch = wf.getnchannels()
    x = np.frombuffer(wf.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    wf.close()
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def envelope(x, sr, hop_ms=10.0):
    hop = max(1, int(sr * hop_ms / 1000.0))
    n = len(x) // hop
    if n < 1:
        return np.zeros(1, np.float32), 1000.0 / hop_ms
    e = np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    return e.astype(np.float64), 1000.0 / hop_ms


def estimate(x1, x2, sr, window_s=300.0, max_lag_s=60.0):
    n = int(min(len(x1), len(x2), window_s * sr))
    e1, fs = envelope(x1[:n], sr)
    e2, _ = envelope(x2[:n], sr)
    e1 = e1 - e1.mean(); e2 = e2 - e2.mean()
    L = 1
    while L < len(e1) + len(e2):
        L *= 2
    F = np.fft.rfft(e1, L) * np.conj(np.fft.rfft(e2, L))
    cc = np.fft.irfft(F, L)
    # lag k > 0 means e2 is delayed relative to e1 => offset = k / fs
    kmax = int(max_lag_s * fs)
    lags = np.concatenate([np.arange(0, kmax + 1), np.arange(-kmax, 0)])
    vals = np.concatenate([cc[:kmax + 1], cc[-kmax:]])
    i = int(np.argmax(vals))
    k = int(lags[i])
    # parabolic refinement around peak
    kk = (k + L) % L
    y0, y1, y2 = cc[(kk - 1) % L], cc[kk], cc[(kk + 1) % L]
    denom = (y0 - 2 * y1 + y2)
    delta = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
    offset = -(k + delta) / fs
    # normalized peak score
    score = float(vals[i] / (np.std(e1) * np.std(e2) * len(e1) + 1e-9))
    return float(offset), score


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cam1-wav', required=True)
    ap.add_argument('--cam2-wav', required=True)
    ap.add_argument('--window', type=float, default=300.0, help='seconds of audio used for correlation')
    ap.add_argument('--max-lag', type=float, default=60.0)
    ap.add_argument('--out', default=None)
    a = ap.parse_args()
    x1, sr1 = read_wav(a.cam1_wav)
    x2, sr2 = read_wav(a.cam2_wav)
    if sr1 != sr2:
        raise SystemExit('sample rates differ (%d vs %d); resample both to 16000 first' % (sr1, sr2))
    off, score = estimate(x1, x2, sr1, a.window, a.max_lag)
    res = dict(offset_s=round(off, 3), score=round(score, 4), sample_rate=sr1, window_s=a.window)
    print(json.dumps(res, ensure_ascii=False))
    if a.out:
        json.dump(res, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
