#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Referee whistle audit: single-blast stoppages vs clustered period-end signals.

Detects narrow-band tonal frames in the whistle band (default 3.0-4.3 kHz) with
peak concentration >= 0.35 and >= 14 dB lift over a 15 s local median, groups frames
(gap <= 60 ms) into blasts, and reports:
  - every blast: start, dur (envelope incl. reverb tail), lift, freq, conc
  - clusters: 2+ strong blasts (lift >= 30, dur >= 0.5 s) within 3 s  -> period end / full time
Key empirical facts (see references/03):
  * a single blast core is only ~0.2-0.4 s; 0.8-1.5 s readings are reverb tails
  * single blasts are used for fouls, throw-ins, offside, injury, penalty award, goals
  * ONLY repeated blasts (2-3 within ~3 s) mark the end of a period (usually unique per period)

Usage:
  python whistle_audit.py cam1.wav --out whistles.json [--lo 3000 --hi 4300 --lift 14 --conc 0.35]
Requires a mono 16-bit wav (extract with: ffmpeg -i cam.mp4 -vn -ac 1 -ar 16000 cam.wav).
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


def audit(x, sr, lo=3000.0, hi=4300.0, lift_thr=14.0, conc_thr=0.35, min_dur=0.18,
          win=1024, hop_s=0.01, local_half_s=7.5, cluster_gap=3.0):
    hop = int(round(sr * hop_s))
    f = np.fft.rfftfreq(win, 1.0 / sr)
    mb = (f >= lo) & (f <= hi)
    fb = f[mb]
    nf = (len(x) - win) // hop
    ts = np.arange(nf) * hop / sr + win / 2.0 / sr
    tot = np.zeros(nf, np.float32); pkf = np.zeros(nf, np.float32); conc = np.zeros(nf, np.float32)
    hann = np.hanning(win)
    CH = 20000
    for s in range(0, nf, CH):
        e = min(nf, s + CH)
        idx = np.arange(s, e)[:, None] * hop + np.arange(win)[None, :]
        sp = np.abs(np.fft.rfft(x[idx] * hann, axis=1)) ** 2
        band = sp[:, mb]
        k = band.argmax(1)
        pk = fb[k]
        width = np.abs(fb[None, :] - pk[:, None]) <= 140
        tot[s:e] = 10 * np.log10(band.sum(1) + 1e-9)
        pkf[s:e] = pk
        conc[s:e] = (band * width).sum(1) / (band.sum(1) + 1e-12)
    # local median lift (step 0.5 s)
    step = max(1, int(0.5 / hop_s))
    grid = np.arange(0, nf, step)
    half = int(local_half_s / hop_s)
    medv = np.array([np.median(tot[max(0, g - half):min(nf, g + half)]) for g in grid], np.float32)
    med = np.interp(np.arange(nf), grid, medv)
    lift = tot - med
    act = (pkf >= lo) & (pkf <= hi) & (conc >= conc_thr) & (lift >= lift_thr)
    segs = []
    i = 0
    while i < nf:
        if act[i]:
            j = i
            while j + 1 < nf and (act[j + 1] or (j + 7 < nf and act[j + 1:j + 8].any())):
                j += 1
            dur = ts[j] - ts[i] + hop / sr
            if dur >= min_dur:
                segs.append(dict(start=round(float(ts[i]), 2), dur=round(float(dur), 2),
                                 lift=round(float(lift[i:j + 1].max()), 1),
                                 freq=int(np.median(pkf[i:j + 1])),
                                 conc=round(float(np.median(conc[i:j + 1])), 2)))
            i = j + 1
        else:
            i += 1
    strong = sorted([s for s in segs if s['lift'] >= 30 and s['dur'] >= 0.5], key=lambda z: z['start'])
    clusters = []
    for s in strong:
        if clusters and s['start'] - clusters[-1][-1]['start'] <= cluster_gap:
            clusters[-1].append(s)
        else:
            clusters.append([s])
    clusters = [dict(t0=c[0]['start'], t1=round(c[-1]['start'] + c[-1]['dur'], 2), n=len(c),
                     starts=[x['start'] for x in c]) for c in clusters if len(c) >= 2]
    return segs, clusters


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('wav')
    ap.add_argument('--out', default=None)
    ap.add_argument('--lo', type=float, default=3000.0)
    ap.add_argument('--hi', type=float, default=4300.0)
    ap.add_argument('--lift', type=float, default=14.0)
    ap.add_argument('--conc', type=float, default=0.35)
    ap.add_argument('--min-dur', type=float, default=0.18)
    ap.add_argument('--cluster-gap', type=float, default=3.0)
    a = ap.parse_args()
    x, sr = read_wav(a.wav)
    segs, clusters = audit(x, sr, a.lo, a.hi, a.lift, a.conc, a.min_dur, cluster_gap=a.cluster_gap)
    print('blasts %d | period-end clusters (2+ strong blasts within %.1fs): %s' % (
        len(segs), a.cluster_gap, [(c['t0'], c['n']) for c in clusters]))
    if a.out:
        json.dump(dict(wav=a.wav, sample_rate=sr, params=dict(lo=a.lo, hi=a.hi, lift=a.lift, conc=a.conc,
                                                               cluster_gap=a.cluster_gap),
                       blasts=segs, period_end_clusters=clusters),
                  open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
