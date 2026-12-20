#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generic single/dual-camera highlight renderer (H.265 / hvc1, single output file).

Reads an EDL JSON:
{
  "period": 1, "offset_s": 0.0,
  "edl": [
    {"idx": 1, "dur": 10.0, "cam": 2, "src0": 100.0, "a_src_cam1": 100.0, "b_src_cam1": 110.0, "note": "cam2 main"},
    {"idx": 1, "dur": 4.0, "cam": 1, "src0": 105.0, "a_src_cam1": 105.0, "b_src_cam1": 109.0,
     "transition": "fade", "fade_s": 0.15, "note": "ball-out rescue (soft dip)"},
    ...
  ],
  "shot_windows": {"1": ["shot", 104.0, 110.0]}   # optional replays (cam1 time, other camera used)
}

Modes:
  * Dual-camera: pass both --cam1 and --cam2; live clips use e['cam'], replays use the other camera.
  * Single-camera: pass ONLY --cam1 (omit --cam2) or add --single-cam. All clips are forced to
    cam1 (src0 = a_src_cam1), shot_windows are ignored and no replays are rendered.

For each live clip: video from the chosen camera, audio always from cam1.
For each shot_window: normal-speed single-angle replay from the OTHER camera.
Optional score bar PNG overlay and running match clock (cam1 source time).

Output: libx265 parts -> stream-copy concat -> <out> (hvc1, faststart). Temp parts removed.

Usage:
  dual:   python render_multicam_edl.py --edl edl.json --cam1 cam1.mp4 --cam2 cam2.mp4 --out out.mp4
  single: python render_multicam_edl.py --edl edl_single.json --cam1 cam1.mp4 --out out.mp4 [--no-replay]
  options: [--single-cam] [--ffmpeg ffmpeg] [--crf 28] [--preset medium] [--fps 30] [--workers 3]
           [--bar bar.png] [--bar-pos 32:24] [--clock-x 421] [--clock-y 54] [--clock-font font.ttc]
           [--period-start S] [--no-clock] [--no-replay]
"""
import argparse, json, os, shutil, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor


def build_sequence(edl_doc, offset, no_replay=False):
    edl = edl_doc.get('edl', [])
    shots = {int(k): tuple(v) for k, v in (edl_doc.get('shot_windows') or {}).items()}
    seq = []
    out_t = 0.0
    for e in edl:
        seq.append(dict(kind='live', clip=e.get('idx'), cam=int(e['cam']), src0=float(e['src0']), dur=float(e['dur']),
                        a_src_cam1=float(e['a_src_cam1']), b_src_cam1=float(e['b_src_cam1']),
                        out_start=round(out_t, 2), out_dur=round(float(e['dur']), 2), note=e.get('note', '')))
        out_t += float(e['dur'])
        idx = e.get('idx')
        if (not no_replay) and idx in shots:
            typ, w0, w1 = shots[idx]
            ocam = 3 - int(e['cam'])
            dur = round(float(w1) - float(w0), 2)
            seq.append(dict(kind='replay', clip=idx, event=typ, cam=ocam,
                            src0=round(float(w0) + (offset if ocam == 2 else 0.0), 2), dur=dur,
                            a_src_cam1=float(w0), b_src_cam1=float(w1), out_start=round(out_t, 2),
                            out_dur=dur, note='%s replay other-angle cam%d normal-speed' % (typ, ocam)))
            out_t += dur
    for i, e in enumerate(seq):
        e['seq'] = i
    return seq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--edl', required=True)
    ap.add_argument('--cam1', required=True)
    ap.add_argument('--cam2', default=None, help='second camera video; omit (or use --single-cam) for single-camera mode')
    ap.add_argument('--single-cam', action='store_true', help='force single-camera mode (all clips cam1, no replays)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--ffmpeg', default='ffmpeg')
    ap.add_argument('--crf', type=int, default=28)
    ap.add_argument('--preset', default='medium')
    ap.add_argument('--fps', type=int, default=30)
    ap.add_argument('--audio-bitrate', default='160k')
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--bar', default=None, help='optional score-bar PNG overlay')
    ap.add_argument('--bar-pos', default='32:24')
    ap.add_argument('--clock-x', type=int, default=421)
    ap.add_argument('--clock-y', type=int, default=54)
    ap.add_argument('--clock-font', default=None)
    ap.add_argument('--period-start', type=float, default=None,
                    help='cam1 source second of period start for clock display (default: first clip a_src_cam1)')
    ap.add_argument('--no-clock', action='store_true')
    ap.add_argument('--no-replay', action='store_true')
    a = ap.parse_args()

    edl_doc = json.load(open(a.edl, encoding='utf-8'))
    offset = float(edl_doc.get('offset_s', 0.0))
    single = a.single_cam or (not a.cam2)
    if single:
        for e in edl_doc.get('edl', []):
            e['cam'] = 1
            e['src0'] = float(e['a_src_cam1'])
            e['note'] = (e.get('note', '') + ' [single-cam]').strip()
        edl_doc['shot_windows'] = {}
        a.no_replay = True
        a.cam2 = a.cam1
        print('single-camera mode: all clips cam1, replays disabled', flush=True)
    seq = build_sequence(edl_doc, offset, a.no_replay)
    edl_doc['sequence'] = seq
    json.dump(edl_doc, open(os.path.splitext(a.edl)[0] + '_replay.json', 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    total = sum(e['dur'] for e in seq)
    print('sequence items %d, total %.1fs' % (len(seq), total), flush=True)

    out_abs = os.path.abspath(a.out)
    out_dir = os.path.dirname(out_abs) or '.'
    os.makedirs(out_dir, exist_ok=True)
    parts_dir = tempfile.mkdtemp(prefix='xbot_parts_', dir=out_dir)
    pstart = a.period_start if a.period_start is not None else seq[0]['a_src_cam1']

    hevc = ['-c:v', 'libx265', '-preset', a.preset, '-crf', str(a.crf), '-tag:v', 'hvc1',
            '-pix_fmt', 'yuv420p', '-x265-params', 'log-level=error', '-r', str(a.fps),
            '-c:a', 'aac', '-b:a', a.audio_bitrate, '-ac', '2']

    def render(i, e):
        out = os.path.join(parts_dir, 's%03d.mp4' % i)
        vsrc = a.cam2 if e['cam'] == 2 else a.cam1
        dur = e['out_dur']
        inputs = ['-ss', '%.2f' % e['src0'], '-t', '%.2f' % dur, '-i', vsrc]
        n_in = 1
        if a.bar:
            inputs += ['-i', a.bar]
            bg = '[0:v][1:v]overlay=%s[bg]' % a.bar_pos
            n_in = 2
        else:
            bg = '[0:v]null[bg]'
        inputs += ['-ss', '%.2f' % e['a_src_cam1'], '-t', '%.2f' % dur, '-i', a.cam1]
        audio_idx = n_in
        vf = [bg]
        cur = '[bg]'
        if not a.no_clock:
            off = e['a_src_cam1'] - pstart
            txt = "%%{eif\\:(t+%.1f)/60\\:d\\:2}\\:%%{eif\\:mod(t+%.1f\\,60)\\:d\\:2}" % (off, off)
            font = ('fontfile=%s:' % a.clock_font) if a.clock_font else ''
            vf.append("[bg]drawtext=%sfontsize=30:fontcolor=0xFFDC78:x=%d:y=%d:text='%s'[vclk]"
                      % (font, a.clock_x, a.clock_y, txt))
            cur = '[vclk]'
        if e.get('transition') == 'fade':
            fs = float(e.get('fade_s', 0.15))
            fs = min(fs, max(0.0, dur / 2.0))
            vf.append("%sfade=t=in:st=0:d=%.2f,fade=t=out:st=%.2f:d=%.2f[vfin]" % (cur, fs, max(0.0, dur - fs), fs))
            cur = '[vfin]'
        vmap = cur
        af = 'afade=t=in:st=0:d=0.25,afade=t=out:st=%.2f:d=0.4' % max(0.0, dur - 0.45)
        cmd = [a.ffmpeg, '-y'] + inputs + ['-filter_complex', ';'.join(vf), '-map', vmap,
               '-map', '%d:a' % audio_idx, '-af', af, '-t', '%.2f' % dur] + hevc + [out]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if r.returncode != 0:
            raise RuntimeError('part %d failed: %s' % (i, r.stderr.decode('utf-8', 'ignore')[-800:]))
        print('  done %03d %-6s clip%s cam%d %.1fs' % (i, e['kind'], e['clip'], e['cam'], dur), flush=True)
        return out

    try:
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            parts = list(ex.map(lambda ip: render(ip[0], ip[1]), list(enumerate(seq))))
        lst = os.path.join(parts_dir, 'list.txt')
        with open(lst, 'w', encoding='utf-8') as fh:
            for p in parts:
                fh.write("file '%s'\n" % os.path.basename(p))
        r = subprocess.run([a.ffmpeg, '-y', '-f', 'concat', '-safe', '0', '-i', 'list.txt', '-c', 'copy',
                            '-movflags', '+faststart', out_abs], cwd=parts_dir,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode('utf-8', 'ignore')[-800:])
        print('concat ok -> %s (%.1fs expected)' % (a.out, total), flush=True)
    finally:
        shutil.rmtree(parts_dir, ignore_errors=True)


if __name__ == '__main__':
    main()
