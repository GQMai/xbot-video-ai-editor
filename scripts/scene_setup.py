#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage-0 scene understanding helper: pitch boundary, goal candidates, team jersey hues.

Runs on ONE reference frame (pick a wide/high view frame, ideally near a kickoff or goal kick).
It is an assistant, not an oracle: ALWAYS visually verify the proposed pitch polygon, both
goal boxes and the two team hue centres on 2-3 frames before writing scene.json.

Outputs a JSON skeleton:
  pitch: HSV grass mask -> largest contour -> polygon (normalized 0..1), area_frac, bbox
  white: white-line pixel ratio and candidate white structures (goal posts / lines) to verify
  team_hues: circular 2-means of vivid torso pixels from optional person boxes CSV
             (columns: x1,y1,x2,y2) -> two hue centres in OpenCV units (0-179) + shares
  camera: pitch_area_frac useful to judge wide vs zoomed and replay validity

Usage:
  python scene_setup.py --frame ref.jpg --out scene.json [--boxes boxes.csv] [--debug-masks out/]
"""
import argparse, json, os
import numpy as np
import cv2


def pitch_region(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    mask = ((H >= 35) & (H <= 90) & (S >= 40) & (V >= 35)).astype(np.uint8) * 255
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k)
    cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return np.zeros_like(mask), None, None
    c = max(cnts, key=cv2.contourArea)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, [c], -1, 255, -1)
    eps = 0.01 * cv2.arcLength(c, True)
    poly = cv2.approxPolyDP(c, eps, True).reshape(-1, 2)
    return filled, c, poly


def white_structures(img, pitch_mask):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    S, V = hsv[..., 1], hsv[..., 2]
    wm = ((S < 55) & (V > 165) & (pitch_mask > 0)).astype(np.uint8) * 255
    wm = cv2.morphologyEx(wm, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    h, w = img.shape[:2]
    n, lab, stats, cent = cv2.connectedComponentsWithStats(wm, 8)
    cands = []
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        if area < 0.0004 * h * w:
            continue
        # goal-ish: tall or wide white frame near the upper half / boundary
        ar = bh / max(bw, 1)
        if (ar >= 1.4 and bh >= 0.06 * h) or (bw >= 0.12 * w and y <= 0.45 * h):
            cands.append(dict(bbox=[round(x / w, 3), round(y / h, 3), round((x + bw) / w, 3), round((y + bh) / h, 3)],
                              aspect=round(float(ar), 2), area_frac=round(float(area) / (h * w), 4),
                              kind='vertical' if ar >= 1.4 else 'horizontal'))
    cands.sort(key=lambda z: -z['area_frac'])
    return wm, cands


def circ_mean(h, rad):
    return float(np.degrees(np.arctan2((np.sin(rad)).mean(), (np.cos(rad)).mean())) % 360.0)


def circ_dist(a, b):
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def team_hues(img, boxes, k=2):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0].astype(np.float32), hsv[..., 1], hsv[..., 2]
    h, w = img.shape[:2]
    hues = []
    for x1, y1, x2, y2 in boxes:
        x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)
        bw, bh = x2 - x1, y2 - y1
        tx1, tx2 = max(0, x1 + int(bw * 0.15)), min(w, x2 - int(bw * 0.15))
        ty1, ty2 = max(0, y1 + int(bh * 0.10)), min(h, y1 + int(bh * 0.58))
        if tx2 - tx1 < 3 or ty2 - ty1 < 3:
            continue
        hh, ss, vv = H[ty1:ty2, tx1:tx2], S[ty1:ty2, tx1:tx2], V[ty1:ty2, tx1:tx2]
        m = (ss >= 80) & (vv >= 70)
        if m.sum() >= 15:
            hues.append(hh[m] * 2.0)  # OpenCV H(0..179) -> degrees(0..360)
    if not hues:
        return None
    hd = np.concatenate(hues)
    hist, _ = np.histogram(hd, bins=72, range=(0, 360))
    hist_s = np.convolve(np.r_[hist[-2:], hist, hist[:2]], np.ones(5) / 5, 'same')[2:-2]
    c1 = (int(np.argmax(hist_s)) + 0.5) * 5.0
    cand = [(c, hist_s[int(c // 5) % 72]) for c in np.arange(0, 360, 5.0) if circ_dist(c, c1) >= 30]
    if not cand:
        return None
    c2 = max(cand, key=lambda z: z[1])[0]
    cs = np.array([c1, c2], np.float64)
    for _ in range(15):
        rad = np.radians(hd)
        # circular distance to centres in degrees
        d0 = np.minimum(np.abs(hd - cs[0]) % 360, 360 - np.abs(hd - cs[0]) % 360)
        d1 = np.minimum(np.abs(hd - cs[1]) % 360, 360 - np.abs(hd - cs[1]) % 360)
        m0 = d0 <= d1
        if m0.sum() == 0 or (~m0).sum() == 0:
            break
        cs[0] = circ_mean(hd[m0], rad[m0]); cs[1] = circ_mean(hd[~m0], rad[~m0])
    d0 = np.minimum(np.abs(hd - cs[0]) % 360, 360 - np.abs(hd - cs[0]) % 360)
    d1 = np.minimum(np.abs(hd - cs[1]) % 360, 360 - np.abs(hd - cs[1]) % 360)
    share = float((d0 <= d1).mean())
    return dict(hue_deg_openCV=[round(cs[0] / 2.0, 1), round(cs[1] / 2.0, 1)],
                hue_deg_360=[round(float(cs[0]), 1), round(float(cs[1]), 1)],
                share=[round(share, 3), round(1 - share, 3)], npix=int(len(hd)), nboxes=len(boxes),
                note='OpenCV H = deg/2; exclude goalkeepers/referee before relying on shares')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--frame', required=True)
    ap.add_argument('--boxes', default=None, help='CSV with x1,y1,x2,y2 person boxes on this frame')
    ap.add_argument('--out', default=None)
    ap.add_argument('--debug-masks', default=None)
    a = ap.parse_args()
    img = cv2.imread(a.frame)
    if img is None:
        raise SystemExit('cannot read %s' % a.frame)
    h, w = img.shape[:2]
    pmask, cnt, poly = pitch_region(img)
    area_frac = float((pmask > 0).mean())
    out = dict(frame=os.path.basename(a.frame), image_size=[w, h],
               pitch=dict(area_frac=round(area_frac, 3),
                          polygon_norm=[] if poly is None else [[round(float(x) / w, 3), round(float(y) / h, 3)] for x, y in poly],
                          bbox_norm=None if cnt is None else [round(v, 3) for v in cv2.boundingRect(cnt)]),
               camera=dict(pitch_area_frac=round(area_frac, 3),
                           hint='wide/fixed if pitch_area_frac high (>0.35); zoomed/tracking if low'),
               white={}, team_hues=None,
               todo=['verify pitch polygon', 'add goal_left / goal_right ROIs (normalized polygons)',
                     'assign home/away colours + GK colours', 'record attack direction per team per period'])
    wm, cands = white_structures(img, pmask)
    out['white'] = dict(ratio=round(float((wm > 0).mean()), 4), goal_candidates=cands[:8])
    if a.boxes:
        import csv
        boxes = []
        with open(a.boxes, newline='') as fh:
            rd = csv.reader(fh)
            hdr = next(rd, None)
            for row in rd:
                if len(row) < 4:
                    continue
                try:
                    if hdr is not None and any(ch.isalpha() for ch in row[0]):
                        continue
                    boxes.append([float(row[0]), float(row[1]), float(row[2]), float(row[3])])
                except ValueError:
                    continue
        out['team_hues'] = team_hues(img, boxes)
    if a.debug_masks:
        os.makedirs(a.debug_masks, exist_ok=True)
        cv2.imwrite(os.path.join(a.debug_masks, 'pitch_mask.png'), pmask)
        cv2.imwrite(os.path.join(a.debug_masks, 'white_mask.png'), wm)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if a.out:
        json.dump(out, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
