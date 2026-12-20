#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dual-camera cross-validation fusion, threshold calibration and clip decoding.

Inputs: two per-camera score tables (CSV with columns: t,score) produced by your own
independent per-camera models (see references/02). cam2 times are mapped to cam1 time by
t1 = t2 - offset. Both scores are smoothed (centered rolling mean, default 15 frames = 3 s
at 5 fps) and fused:

    S = wA * s_cam1 + wB * s_cam2 + wAgree * min(s_cam1, s_cam2)

Thresholds are calibrated by binary search so decoded clip duration / span ~= target_frac,
then hysteresis decoding: core >= hi, extend while >= lo (lo = hi - band), merge gaps
<= max_gap, drop clips < min_dur.

Single-camera mode: omit --cam2 (and/or pass --weights 1.0 0.0 0.0) to run calibration
and decoding on a single score stream from that camera only.

Also supports --eval-gt gt.json ([ [a,b], ... ] in cam1 seconds) to print recall /
coverage / precision / F1 / matches / boundary errors.

Usage:
  python dual_cam_fusion.py --cam1 s1.csv --cam2 s2.csv --offset 0 \
      --weights 0.80 0.20 0.00 --target-frac 0.23 --out clips.json [--eval-gt gt.json]
"""
import argparse, json
import numpy as np
import pandas as pd


def load_scores(path):
    df = pd.read_csv(path)
    if 't' not in df.columns or 'score' not in df.columns:
        raise SystemExit('%s must have columns: t,score' % path)
    return df[['t', 'score']].sort_values('t').reset_index(drop=True)


def smooth(y, w=15):
    return pd.Series(y).rolling(w, center=True, min_periods=1).mean().values


def align_cam2(t_cam1, t2, score2, offset):
    t1 = t2 - offset
    o = np.argsort(t1)
    return np.interp(t_cam1, t1[o], score2[o])


def decode(tv, ps, hi, lo, min_dur=6.0, max_gap=2.5):
    on = ps >= hi; sup = ps >= lo
    segs = []; i = 0; n = len(ps)
    while i < n:
        if on[i]:
            a = i
            while a > 0 and sup[a - 1]:
                a -= 1
            b = i
            while b + 1 < n and sup[b + 1]:
                b += 1
            if segs and tv[a] - segs[-1][1] <= max_gap:
                segs[-1][1] = tv[b]
            else:
                segs.append([tv[a], tv[b]])
            i = b + 1
        else:
            i += 1
    return [(float(a), float(b)) for a, b in segs if b - a >= min_dur]


def calib_decode(tv, ps, target_frac, band=0.10, min_dur=6.0, max_gap=2.5):
    a, b = 0.02, 1.0
    hi = 0.5
    for _ in range(28):
        hi = (a + b) / 2
        lo = max(0.0, hi - band)
        segs = decode(tv, ps, hi, lo, min_dur, max_gap)
        cad = sum(y - x for x, y in segs) / max(tv[-1] - tv[0], 1e-6)
        if abs(cad - target_frac) < 0.003:
            break
        if cad > target_frac:
            a = hi
        else:
            b = hi
    lo = max(0.0, hi - band)
    return hi, lo, decode(tv, ps, hi, lo, min_dur, max_gap)


def eval_segs(segs, gt):
    cad = sum(b - a for a, b in segs)
    cov = []; matched = []
    for a, b in gt:
        ov = sum(max(0, min(b, dd) - max(a, cc)) for cc, dd in segs)
        cov.append(ov / max(b - a, 1e-6))
        best = max(segs, key=lambda s: max(0, min(b, s[1]) - max(a, s[0])), default=(0, 0))
        if max(0, min(b, best[1]) - max(a, best[0])) >= min(1.0, 0.3 * (b - a)):
            matched.append((a, b, best[0], best[1]))
    ingt = sum(sum(max(0, min(dd, b) - max(cc, a)) for a, b in gt) for cc, dd in segs)
    rec = float(np.mean([1.0 if v >= 0.5 else 0.0 for v in cov]))
    prec = ingt / max(cad, 1e-6)
    f1 = 2 * rec * prec / max(rec + prec, 1e-9)
    return dict(nseg=len(segs), dur=round(cad, 1), rec=round(rec, 3), cover=round(float(np.mean(cov)), 3),
                prec=round(float(prec), 3), f1=round(float(f1), 3), nmatch=len(matched), ngt=len(gt),
                dS=round(float(np.mean([m[2] - m[0] for m in matched])), 1) if matched else None,
                dE=round(float(np.mean([m[3] - m[1] for m in matched])), 1) if matched else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cam1', required=True, help='CSV: t,score (cam1 seconds)')
    ap.add_argument('--cam2', default=None, help='CSV: t,score (cam2 seconds)')
    ap.add_argument('--offset', type=float, default=0.0, help='t_cam2 = t_cam1 + offset')
    ap.add_argument('--weights', nargs=3, type=float, default=[0.80, 0.20, 0.0], metavar=('WA', 'WB', 'WAGREE'))
    ap.add_argument('--smooth', type=int, default=15)
    ap.add_argument('--target-frac', type=float, default=0.23)
    ap.add_argument('--band', type=float, default=0.10)
    ap.add_argument('--min-dur', type=float, default=6.0)
    ap.add_argument('--max-gap', type=float, default=2.5)
    ap.add_argument('--out', default=None)
    ap.add_argument('--eval-gt', default=None, help='JSON list of [t0,t1] in cam1 seconds')
    a = ap.parse_args()
    f1 = load_scores(a.cam1)
    tv = f1.t.values.astype(float)
    s1 = smooth(f1.score.values.astype(float), a.smooth)
    wA, wB, wAg = a.weights
    if a.cam2 and wB != 0:
        f2 = load_scores(a.cam2)
        s2 = smooth(f2.score.values.astype(float), a.smooth)
        s2a = align_cam2(tv, f2.t.values.astype(float), s2, a.offset)
        fused = wA * s1 + wB * s2a + wAg * np.minimum(s1, s2a)
    else:
        s2a = np.zeros_like(s1)
        fused = (wA + wAg) * s1
    hi, lo, segs = calib_decode(tv, fused, a.target_frac, a.band, a.min_dur, a.max_gap)
    out = dict(weights=dict(wA=wA, wB=wB, wAgree=wAg), offset=a.offset, target_frac=a.target_frac,
               hi=round(float(hi), 4), lo=round(float(lo), 4), n=len(segs),
               total_dur=round(sum(b - a for a, b in segs), 1),
               clips=[[round(x, 1), round(y, 1)] for x, y in segs])
    if a.eval_gt:
        gt = [tuple(x) for x in json.load(open(a.eval_gt))]
        m = eval_segs(segs, gt)
        out['metrics'] = m
        print('eval: n=%d dur=%.1fs rec=%.0f%% cover=%.0f%% prec=%.0f%% F1=%.2f match=%d/%d dS=%s dE=%s' % (
            m['nseg'], m['dur'], 100 * m['rec'], 100 * m['cover'], 100 * m['prec'], m['f1'],
            m['nmatch'], m['ngt'], m['dS'], m['dE']))
    print('thresholds hi=%.3f lo=%.3f -> %d clips, %.1fs' % (hi, lo, len(segs), out['total_dur']))
    if a.out:
        json.dump(out, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print('saved', a.out)


if __name__ == '__main__':
    main()
