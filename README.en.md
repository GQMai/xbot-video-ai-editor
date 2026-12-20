# Xbot Video AI Editor

> An AI Agent Skill that turns full-match football recordings from Xbot / XbotGo cameras into highlight reels.
> **Supports both dual-camera and single-camera footage.** Dual-camera: independent per-camera detection → weighted cross-validation fusion. Single-camera: one visual model + quick-strike channel + hard event constraints. Output is always a single H.265 file.

[简体中文](README.md) | [English](README.en.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

## What is this

A battle-tested methodology plus reusable scripts for night amateur football with auto-tracking or fixed cameras, packaged as a general Agent Skill (drop it into `.trae/skills/`, `.claude/skills/`, etc.).

It is not about "tuning one model". It is about getting five things right:

0. **Scene understanding first** – Detect the pitch boundary, both goal / penalty-box / centre-circle regions, both teams' outfield colours and keeper colours, and each period's attacking direction; store them in a visually verified `scene.json`. Downstream features only count in-pitch people, use normalised progress, and base goal/replay/kickoff decisions on ROIs.
1. **Timeline alignment** – For dual-camera footage, map camera 2 onto camera 1's timeline with audio cross-correlation and verify at multiple visual points. Single-camera mode skips this step.
2. **Detection (dual: independent + cross-validation; single: one model + event channel)**
   - Dual-camera: each camera gets its own features and its own model/training, producing its own candidates and scores; scores are fused with weights and an agreement bonus.
   - Single-camera: train one visual model on that camera only, then smooth, calibrate and decode. Add a "quick-strike" channel (short burst after a dead ball + attacking line advance) to recover brief attacks, with anchors and human frame checks as safety nets.
3. **Goal / whistle / dead-ball rules** – A single whistle is only a *stoppage timestamp*; a goal must be confirmed visually (ball in net/goal line + keeper colour + centre-kickoff team colour). Confirmed goals become hard constraints (must be covered / must be excluded).
4. **Replay and output engineering** – Dual-camera replays are allowed only when the other camera actually captured the action; single-camera skips replays by default; camera switches happen only at clip boundaries by default, while **ball-out rescue switches** require debounce (loss ≥1.2s) / hysteresis (recovery ≥2.5s) / cooldown (≥8s) / at most 1 per clip and a 0.15s dip-to-fade mid-clip; final output is a single H.265 file (`hvc1`, `+faststart`).

## Repository layout

```
.
├── SKILL.md                         # Main skill: triggers, workflow, acceptance checks
├── README.md / README.en.md         # Chinese / English docs
├── references/
│   ├── 00-scene-understanding-and-pitch-calibration.md # Scene understanding: pitch / goals / team colours
│   ├── 01-setup-and-calibration.md  # Footage checks, dual-camera sync and calibration
│   ├── 02-highlight-detection.md    # Features, per-camera models, fusion, metrics, regression checks
│   ├── 03-goal-and-whistle-rules.md # Whistle audit, visual goal confirmation, goal_guard
│   ├── 04-multicam-editing-and-replays.md # Main camera / fallback / replay validity / overlay
│   ├── 05-rendering-and-encoding.md # H.265 rendering, clock overlay, concat, verification
│   ├── 06-lessons-learned.md        # Pitfalls and lessons
│   └── 07-single-camera-mode.md     # End-to-end single-camera workflow and caveats
├── scripts/
│   ├── scene_setup.py               # Scene-setup helper: pitch polygon / goal candidates / team hue clustering
│   ├── calibrate_offset.py          # Audio-based offset estimation for two cameras
│   ├── whistle_audit.py             # Whistle audit (single stoppage blasts vs clustered period-end blasts)
│   ├── dual_cam_fusion.py           # Single/dual-camera score fusion, target-duration calibration, decoding, evaluation
│   ├── rescue_switch_plan.py        # Ball-out / tracking-loss rescue switch planner (debounce/hysteresis/cooldown/limits)
│   ├── goal_guard.py                # Hard-constraint checker for confirmed goals
│   └── render_multicam_edl.py       # Generic multi/single-camera EDL renderer (libx265 / hvc1)
├── examples/
│   ├── edl.example.json             # Dual-camera EDL (with a replay window)
│   ├── edl_singlecam.example.json   # Single-camera EDL (all cam=1, no replays)
│   ├── edl_rescue.example.json      # Ball-out rescue: cam2 -> cam1 split with fade transition
│   ├── goal_guard.example.json
│   ├── scene.example.json           # Scene calibration example (pitch / goals / boxes / centre / colours / directions)
│   └── scores.example.csv
├── LICENSE
└── README.md
```

## Quick start (dual-camera)

```bash
# 0) Scene setup (per period per camera): reference frame -> pitch polygon / goal candidates / team hues,
#    then visually verify and write scene.json
python scripts/scene_setup.py --frame data/ref_p1_cam2.jpg --boxes out/boxes_p1_cam2.csv \
  --out out/scene_p1_cam2_raw.json

# 1) Inspect footage (resolution / fps / duration / audio)
ffprobe -v error -show_entries format=duration -show_entries stream=codec_name,width,height,r_frame_rate \
  -of default=nw=1 data/cam1.mp4 data/cam2.mp4

# 2) Extract 16 kHz mono audio and estimate the cam2 offset
ffmpeg -y -i data/cam1.mp4 -vn -ac 1 -ar 16000 data/cam1.wav
ffmpeg -y -i data/cam2.mp4 -vn -ac 1 -ar 16000 data/cam2.wav
python scripts/calibrate_offset.py --cam1-wav data/cam1.wav --cam2-wav data/cam2.wav

# 3) Whistle audit (once per period): single blast = stoppage; 2-3 blasts within 3 s = period end
python scripts/whistle_audit.py data/cam1.wav --out out/whistles.json

# 4) Independent per-camera detection -> two score tables (see references/02), then fuse + decode
python scripts/dual_cam_fusion.py \
  --cam1 out/scores_cam1.csv --cam2 out/scores_cam2.csv --offset 0 \
  --weights 0.80 0.20 0.00 --target-frac 0.23 --min-dur 6 --max-gap 2.5 \
  --out out/clips.json --eval-gt out/gt.json

# 5) Verify confirmed-goal constraints
python scripts/goal_guard.py --guard examples/goal_guard.example.json --clips out/clips.json

# 6) Build/render the H.265 multi-camera highlight
python scripts/render_multicam_edl.py \
  --edl examples/edl.example.json --cam1 data/cam1.mp4 --cam2 data/cam2.mp4 \
  --out out/highlight_h265.mp4 --crf 28 --workers 3
```

## Quick start (single-camera)

```bash
# 0) Scene setup (recommended for single-camera too): reference frame -> pitch boundary / goal ROIs /
#    team colours / attacking direction -> scene.json
python scripts/scene_setup.py --frame data/ref_p1_cam1.jpg --boxes out/boxes_p1_cam1.csv \
  --out out/scene_p1_cam1_raw.json

# 1) Extract audio + whistle audit (same as dual-camera; no offset needed)
ffmpeg -y -i data/cam1.mp4 -vn -ac 1 -ar 16000 data/cam1.wav
python scripts/whistle_audit.py data/cam1.wav --out out/whistles.json

# 2) Train/infer ONE model on this camera only and export a score CSV (t,score) - see references/07
# 3) Single-camera calibration + decoding (omit --cam2 to run in single-camera mode)
python scripts/dual_cam_fusion.py \
  --cam1 out/scores_cam1.csv --weights 1.0 0.0 0.0 \
  --target-frac 0.23 --min-dur 6 --max-gap 2.5 --out out/clips.json

# 4) Goal guard (unchanged)
python scripts/goal_guard.py --guard examples/goal_guard.example.json --clips out/clips.json

# 5) Single-camera EDL: all entries cam=1, no shot_windows; omit --cam2 when rendering
#    (renderer automatically enters single-camera mode and disables replays)
python scripts/render_multicam_edl.py \
  --edl examples/edl_singlecam.example.json --cam1 data/cam1.mp4 \
  --out out/highlight_h265.mp4 --crf 28 --workers 3
```

> All paths above are placeholders. Scripts are fully parameterised; adapt them to your own footage.

## Install as an Agent Skill

Copy this repository (or `SKILL.md` + `references/` + `scripts/`) into your agent's skills directory, for example:

- Trae: `.trae/skills/xbot-video-ai-editor/`
- Claude Code: `.claude/skills/xbot-video-ai-editor/`

The agent loads `SKILL.md` when you ask for "cut a football highlight reel", "pick attack clips", "re-cut period N", "single-camera or dual-camera replay", etc.

## Scope and limits

- **Works with**: single-camera (auto-tracking zoom or fixed wide) and dual-camera setups (XbotGo-style tracking camera + opposite camera); amateur 8-a-side / 11-a-side; night or floodlit pitches; no commentary and no scoreboard (commentary/scoreboard footage can use extra channels).
- **Single-camera caveat**: there is no cross-camera validation channel, so quality depends more on confirmed samples, anchors and manual frame checks; replays are skipped by default. See `references/07-single-camera-mode.md`.
- **Scene-setup caveat**: `scene_setup.py` only proposes initial pitch polygons, goal candidates and team hue centres; every ROI and colour must be visually verified before writing `scene.json`. See `references/00-scene-understanding-and-pitch-calibration.md`.
- **Data requirement**: you need confirmed examples from the match (even one manually edited period or ~20 labelled intervals) to calibrate thresholds/weights. Without them only conservative defaults are possible and quality drops noticeably.
- **Honest limits**: purely signal-based features (motion / pan / jersey colour / audio) reach frame-level AUC ≈ 0.68–0.78 for "attack highlights" and cannot replace visual confirmation. Always keep a human/frame review pass, especially for short quick strikes and set pieces.
- **Privacy**: this repository contains no real footage, team names, dates, venues, scores or local paths; all examples are anonymised placeholders.

## License

[MIT](LICENSE)
