#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ball-out / tracking-loss rescue planner: split clips and switch camera without chattering.

Problem: the main (tracking) camera loses the ball (fast ball flight, header, zoom reset).
Naive "switch as soon as ball is missing" produces abrupt and frequent cuts. This planner
adds debounce, hysteresis, cooldown and limits, and marks mid-clip switches as soft 'fade'.

Input signals CSV (any fixed rate, typically 5 fps):
  t, main_ball, other_ball, other_valid
    main_ball   : visibility/confidence of the ball (or action) in the main camera, 0..1
    other_ball  : same for the other camera (informational; may stay low on wide shots)
    other_valid : 1 if the other camera currently covers the action area well (see references/00:
                  pitch_area_frac / goal ROI visible / not blurred or whipped), 0 otherwise

Rules inside each clip:
  * switch main -> other only if main loses the ball continuously >= --min-loss seconds
    AND other_valid stays >= 0.5 during that loss window.
  * switch back other -> main only after main has recovered continuously >= --min-recover seconds.
  * guard-rails: each camera segment >= --min-seg s, >= --cooldown s between switches,
    at most --max-switch switches per clip, and no switch if remaining clip < --min-seg.
  * mid-clip switches get transition='fade' (default --fade 0.15 s dip) instead of hard cut;
    clip boundaries stay 'cut'.

Output plan JSON:
  {"clips": [{"clip": 1, "segments": [{"t0":..,"t1":..,"cam":2,"transition":"cut","reason":"start"},
                                       {"t0":..,"t1":..,"cam":1,"transition":"fade","reason":"ball_out_main"}, ...]}]}

Usage:
  python rescue_switch_plan.py --signals sig.csv --clips clips.json --main-cam 2 --out plan.json
"""
import argparse, json
import numpy as np
import pandas as pd


def load_clips(path):
    d = json.load(open(path, encoding='utf-8'))
    out = []
    if isinstance(d, list):
        if d and isinstance(d[0], dict):
            for c in d:
                out.append((float(c.get('t0', c.get('start'))), float(c.get('t1', c.get('end')))))
        else:
            out = [(float(x[0]), float(x[1])) for x in d]
    elif isinstance(d, dict):
        if 'clips' in d:
            for c in d['clips']:
                out.append((float(c[0]), float(c[1])) if not isinstance(c, dict) else
                           (float(c.get('t0', c.get('start'))), float(c.get('t1', c.get('end')))))
        elif 'detail' in d:
            out = [(float(c['t0']), float(c['t1'])) for c in d['detail']]
        elif 'edl' in d:
            out = [(float(e['a_src_cam1']), float(e['b_src_cam1'])) for e in d['edl']]
    return out


def run_length_before(is_bad, i):
    """number of consecutive bad samples ending at index i"""
    n = 0
    j = i
    while j >= 0 and is_bad[j]:
        n += 1
        j -= 1
    return n


def plan_clip(t, main_b, other_v, a, b, main_cam, min_loss, min_recover, min_seg, cooldown, max_switch,
              fade):
    m = (t >= a - 1e-6) & (t <= b + 1e-6)
    tt = t[m]; mb = main_b[m]; ov = other_v[m]
    if len(tt) < 2:
        return [dict(t0=a, t1=b, cam=main_cam, transition='cut', reason='short clip')]
    dt = float(np.median(np.diff(tt)))
    bad = mb < 0.5
    valid_other = ov >= 0.5
    other_cam = (3 - main_cam) if main_cam in (1, 2) else main_cam
    segs = []
    cur = main_cam
    seg_start = a
    switches = 0
    last_sw = -1e9
    i = 0
    N = len(tt)
    while i < N:
        if cur == main_cam:
            if switches < max_switch and bad[i] and valid_other[i]:
                # start of current bad run
                j = i
                while j - 1 >= 0 and bad[j - 1]:
                    j -= 1
                if (i - j + 1) * dt >= min_loss - 1e-9:
                    sw_t = max(float(tt[j]), a + min_seg)
                    if sw_t - last_sw >= cooldown - 1e-9 and b - sw_t >= min_seg - 1e-9:
                        if sw_t - seg_start >= 0.05:
                            segs.append(dict(t0=round(seg_start, 2), t1=round(sw_t, 2), cam=cur,
                                             transition='cut' if not segs else 'fade',
                                             reason='start' if not segs else 'main'))
                        cur = other_cam
                        seg_start = sw_t
                        last_sw = sw_t
                        switches += 1
                        segs.append(dict(t0=round(seg_start, 2), t1=None, cam=cur,
                                         transition='fade', reason='ball_out_main'))
                        i = int(np.searchsorted(tt, sw_t, side='right'))
                        continue
        else:
            if not bad[i]:
                # how long has main been continuously recovered from here?
                j = i
                while j + 1 < N and not bad[j + 1]:
                    j += 1
                if (j - i + 1) * dt >= min_recover - 1e-9:
                    back_t = float(tt[i])
                    if back_t - last_sw >= cooldown - 1e-9 and b - back_t >= min_seg - 1e-9 and back_t - seg_start >= 0.05:
                        segs[-1]['t1'] = round(back_t, 2)
                        cur = main_cam
                        seg_start = back_t
                        last_sw = back_t
                        switches += 1
                        segs.append(dict(t0=round(seg_start, 2), t1=None, cam=cur,
                                         transition='fade', reason='main_recovered'))
                        i = j + 1
                        continue
        i += 1
    if segs:
        segs[-1]['t1'] = round(b, 2)
    else:
        segs = [dict(t0=round(a, 2), t1=round(b, 2), cam=main_cam, transition='cut', reason='start')]
    out = [s for s in segs if s['t1'] - s['t0'] >= 0.05]
    if out:
        out[0]['t0'] = round(a, 2); out[0]['transition'] = 'cut'
        out[-1]['t1'] = round(b, 2)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--signals', required=True, help='CSV: t,main_ball,other_ball,other_valid')
    ap.add_argument('--clips', required=True, help='clip list JSON ([[t0,t1],...] or dict with clips/detail/edl)')
    ap.add_argument('--main-cam', type=int, default=2, help='main camera id (1 or 2)')
    ap.add_argument('--min-loss', type=float, default=1.2, help='seconds of continuous main loss before switching')
    ap.add_argument('--min-recover', type=float, default=2.5, help='seconds of continuous recovery before switching back')
    ap.add_argument('--min-seg', type=float, default=3.0, help='minimum duration on each camera per segment')
    ap.add_argument('--cooldown', type=float, default=8.0, help='minimum seconds between two switches')
    ap.add_argument('--max-switch', type=int, default=1, help='max switches per clip')
    ap.add_argument('--fade', type=float, default=0.15, help='dip/fade duration for mid-clip switches')
    ap.add_argument('--out', default=None)
    a = ap.parse_args()
    df = pd.read_csv(a.signals)
    for c in ('t', 'main_ball', 'other_ball', 'other_valid'):
        if c not in df.columns:
            raise SystemExit('signals CSV missing column: %s' % c)
    df = df.sort_values('t').reset_index(drop=True)
    t = df.t.values.astype(float); mb = df.main_ball.values.astype(float)
    ov = df.other_valid.values.astype(float)
    clips = load_clips(a.clips)
    res = []
    for k, (x0, x1) in enumerate(clips):
        segs = plan_clip(t, mb, ov, x0, x1, a.main_cam, a.min_loss, a.min_recover, a.min_seg, a.cooldown,
                         a.max_switch, a.fade)
        for s in segs:
            if s['transition'] == 'fade':
                s['fade_s'] = a.fade
        res.append(dict(clip=k + 1, t0=x0, t1=x1, segments=segs))
    out = dict(main_cam=a.main_cam, params=dict(min_loss=a.min_loss, min_recover=a.min_recover, min_seg=a.min_seg,
                                                cooldown=a.cooldown, max_switch=a.max_switch, fade=a.fade),
               n_clips=len(res), n_segments=sum(len(c['segments']) for c in res),
               n_rescue=sum(1 for c in res for s in c['segments'] if s.get('reason') == 'ball_out_main'),
               clips=res)
    print('clips %d segments %d rescue %d' % (out['n_clips'], out['n_segments'], out['n_rescue']))
    for c in res:
        if len(c['segments']) > 1:
            print(' clip%d: %s' % (c['clip'], [(s['t0'], s['t1'], 'cam%d' % s['cam'], s['transition'], s['reason']) for s in c['segments']]))
    if a.out:
        json.dump(out, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
