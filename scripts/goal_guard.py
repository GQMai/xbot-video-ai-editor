#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify goal constraints against selected clips.

goal_guard.json format:
  {"1": [{"t": 123.4, "team": "home"}, {"t": 456.7, "team": "away"}], "2": [...]}
teams: "home" (our team) or "away" (opponent).

Rules:
  * home (our) confirmed goal: must be fully covered by a live clip:
      clip.start <= goal.t - cover_lead (default 10 s)  and  clip.end >= goal.t + cover_tail (default 0 s)
  * away (opponent) confirmed goal: must NOT fall inside any live clip (with optional pad).

clips JSON accepted:
  * {"clips": [[t0,t1], ...]}
  * {"edl": [{"a_src_cam1":..., "b_src_cam1":...}, ...]}
  * {"period": N, "final": [{"t0":..., "t1":...}, ...]}

Usage:
  python goal_guard.py --guard goal_guard.json --clips s3_clips_v40.json --period 3
Exit code 0 = PASS, 1 = FAIL.
"""
import argparse, json


def load_clips(path):
    d = json.load(open(path, encoding='utf-8'))
    out = []
    if isinstance(d, list):
        out = [(float(x[0]), float(x[1])) for x in d]
    elif isinstance(d, dict):
        if 'edl' in d:
            out = [(float(e['a_src_cam1']), float(e['b_src_cam1'])) for e in d['edl']]
        elif 'clips' in d:
            for c in d['clips']:
                if isinstance(c, dict):
                    out.append((float(c.get('t0', c.get('start'))), float(c.get('t1', c.get('end')))))
                else:
                    out.append((float(c[0]), float(c[1])))
        elif 'final' in d:
            out = [(float(c['t0']), float(c['t1'])) for c in d['final'] if 't0' in c]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--guard', required=True)
    ap.add_argument('--clips', required=True)
    ap.add_argument('--period', default=None, help='key in goal_guard.json (default: all keys)')
    ap.add_argument('--cover-lead', type=float, default=10.0)
    ap.add_argument('--cover-tail', type=float, default=0.0)
    ap.add_argument('--away-pad', type=float, default=0.0)
    a = ap.parse_args()
    guard = json.load(open(a.guard, encoding='utf-8'))
    clips = load_clips(a.clips)
    keys = [a.period] if a.period else list(guard.keys())
    ok = True
    for k in keys:
        print('--- period %s: %d clips ---' % (k, len(clips)))
        for g in guard.get(k, []):
            t = float(g['t']); team = g.get('team', 'home')
            inside = [i + 1 for i, (x, y) in enumerate(clips) if x <= t <= y]
            if team == 'home':
                cov = [i + 1 for i, (x, y) in enumerate(clips) if x <= t - a.cover_lead and y >= t + a.cover_tail]
                status = 'PASS' if cov else 'FAIL'
                if not cov:
                    ok = False
                print('  home goal %.1f  inside=%s  fully_covered_by=%s  -> %s' % (t, inside, cov, status))
            else:
                bad = [i + 1 for i, (x, y) in enumerate(clips) if x <= t + a.away_pad and y >= t - a.away_pad]
                status = 'PASS' if not bad else 'FAIL'
                if bad:
                    ok = False
                print('  away goal %.1f  inside=%s  -> %s' % (t, bad, status))
    print('GOAL GUARD:', 'PASS' if ok else 'FAIL')
    raise SystemExit(0 if ok else 1)


if __name__ == '__main__':
    main()
