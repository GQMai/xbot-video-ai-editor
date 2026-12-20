# Xbot Video AI Editor

> 从 Xbot / XbotGo 整场足球录像，自动剪出高光集锦的 AI Agent Skill。
> **支持双机位与单机位**：双机位 = 独立识别 → 交叉验证加权融合；单机位 = 单路模型 + 快攻通道 + 事件硬约束。全流程 H.265 成片。

[简体中文](README.md) | [English](README.en.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

## 这是什么

一套面向「夜间业余足球 / 自动跟拍或固定机位」的实战剪辑方法论 + 可复用脚本，打包为通用 Skill（可直接放到 `.trae/skills/`、`.claude/skills/` 等 Agent 技能目录使用）。

核心不是「调一个模型」，而是把五件事做对：

0. **场景理解前置**：先识别球场边界、双方球门/禁区/中圈位置、两队场上色与门将色、每节攻防方向，落盘 `scene.json` 并目视复核；后续特征只统计场内人员、阵线用归一化进度、进球/回放/开球判定都有 ROI 依据。
1. **时间轴对齐**：双机位先用音频互相关 + 画面多点复核把机位 2 映射到机位 1；单机位跳过这一步。
2. **识别（双机位：独立 + 交叉验证；单机位：单路 + 事件通道）**：
   - 双机位：每台机位只用自己画面的特征各自训练/推理，得到各自候选与分数，再按权重融合（含一致性加分）；
   - 单机位：只对该机位训练视觉模型，输出逐帧分数 + 迟滞解码；额外用「停顿后短窗爆发 + 进攻方阵线前推」快攻通道补漏，锚点与人工抽帧兜底。
3. **进球/哨声/死球事件规则**：哨声只当「死球时间戳」，进球必须视觉确认；已确认进球写成硬约束（必须覆盖 / 必须剔除）。
4. **回放与输出工程化**：双机位只回放「另一机位确实拍到动作」的片段；单机位默认不做回放；正片默认只在片段边界换机位，**球出画救援切换**需去抖（丢球≥1.2s）/滞回（恢复≥2.5s）/冷却（≥8s）/每片段≤1 次，中段用 0.15s 淡出淡入；全流程单文件 H.265（hvc1 + faststart）。

## 目录结构

```
.
├── SKILL.md                         # Skill 主文件：触发条件、工作流、验收标准
├── README.md / README.en.md         # 中/英文说明
├── references/
│   ├── 00-scene-understanding-and-pitch-calibration.md # 场景理解前置：球场边界/球门/队色标定
│   ├── 01-setup-and-calibration.md  # 素材检查、双机位同步与校准
│   ├── 02-highlight-detection.md    # 单机位特征/模型、双机位融合、指标与回归校验
│   ├── 03-goal-and-whistle-rules.md # 哨声审计、视觉确认进球、goal_guard 硬约束
│   ├── 04-multicam-editing-and-replays.md # 主机位/回退/回放有效性与剪辑规则
│   ├── 05-rendering-and-encoding.md # H.265 渲染、时钟条、concat 与验片
│   ├── 06-lessons-learned.md        # 踩坑清单与经验教训
│   └── 07-single-camera-mode.md     # 单机位完整流程与注意事项
├── scripts/
│   ├── scene_setup.py               # 场景理解初值：球场多边形/球门候选/队色聚类
│   ├── calibrate_offset.py          # 双机位音频偏移估计
│   ├── whistle_audit.py             # 哨声审计（单声死球哨 vs 成簇终场哨）
│   ├── dual_cam_fusion.py           # 单/双机位分数融合、阈值校准、候选片段解码与评估
│   ├── rescue_switch_plan.py        # 球出画/跟踪丢失救援切换规划（去抖/滞回/冷却/上限）
│   ├── goal_guard.py                # 进球硬约束校验
│   └── render_multicam_edl.py       # 通用多机位/单机位 EDL 渲染器（libx265 / hvc1）
├── examples/
│   ├── edl.example.json             # 双机位 EDL（含回放窗口）
│   ├── edl_singlecam.example.json   # 单机位 EDL（全部 cam=1，无回放）
│   ├── edl_rescue.example.json      # 球出画救援：cam2→cam1 拆段 + fade 软过渡
│   ├── goal_guard.example.json
│   ├── scene.example.json           # 场景标定示例（球场/球门/禁区/中圈/队色/攻防方向）
│   └── scores.example.csv
├── LICENSE
└── README.md
```

## 快速开始（双机位）

```bash
# 0) 场景理解（每节每机位）：参考帧 -> 球场多边形/球门候选/队色中心，再目视复核写入 scene.json
python scripts/scene_setup.py --frame data/ref_p1_cam2.jpg --boxes out/boxes_p1_cam2.csv \
  --out out/scene_p1_cam2_raw.json

# 1) 检查素材（分辨率/帧率/时长/音轨）
ffprobe -v error -show_entries format=duration -show_entries stream=codec_name,width,height,r_frame_rate \
  -of default=nw=1 data/cam1.mp4 data/cam2.mp4

# 2) 抽取单声道 16k 音频并估计双机位偏移
ffmpeg -y -i data/cam1.mp4 -vn -ac 1 -ar 16000 data/cam1.wav
ffmpeg -y -i data/cam2.mp4 -vn -ac 1 -ar 16000 data/cam2.wav
python scripts/calibrate_offset.py --cam1-wav data/cam1.wav --cam2-wav data/cam2.wav

# 3) 哨声审计（每节一次）：单声哨=死球，3 秒内 2–3 声成簇=节末/终场
python scripts/whistle_audit.py data/cam1.wav --out out/whistles.json

# 4) 双机位独立识别得到两个分数表（见 references/02），再融合 + 解码
python scripts/dual_cam_fusion.py \
  --cam1 out/scores_cam1.csv --cam2 out/scores_cam2.csv --offset 0 \
  --weights 0.80 0.20 0.00 --target-frac 0.23 --min-dur 6 --max-gap 2.5 \
  --out out/clips.json --eval-gt out/gt.json

# 5) 用已确认进球校验硬约束
python scripts/goal_guard.py --guard examples/goal_guard.example.json --clips out/clips.json

# 6) 生成 EDL 并渲染 H.265 多机位成片
python scripts/render_multicam_edl.py \
  --edl examples/edl.example.json --cam1 data/cam1.mp4 --cam2 data/cam2.mp4 \
  --out out/highlight_h265.mp4 --crf 28 --workers 3
```

## 快速开始（单机位）

```bash
# 0) 场景理解（单机位同样推荐）：参考帧 -> 球场边界/球门 ROI/队色/攻防方向，写入 scene.json
python scripts/scene_setup.py --frame data/ref_p1_cam1.jpg --boxes out/boxes_p1_cam1.csv \
  --out out/scene_p1_cam1_raw.json

# 1) 抽取音频 + 哨声审计（同双机位，无需 offset）
ffmpeg -y -i data/cam1.mp4 -vn -ac 1 -ar 16000 data/cam1.wav
python scripts/whistle_audit.py data/cam1.wav --out out/whistles.json

# 2) 只对这台机位训练/推理一个模型，输出单列分数 CSV（t,score），见 references/07
# 3) 单路校准阈值 + 解码（不传 --cam2 即单机位模式）
python scripts/dual_cam_fusion.py \
  --cam1 out/scores_cam1.csv --weights 1.0 0.0 0.0 \
  --target-frac 0.23 --min-dur 6 --max-gap 2.5 --out out/clips.json

# 4) 进球硬约束校验（同双机位）
python scripts/goal_guard.py --guard examples/goal_guard.example.json --clips out/clips.json

# 5) 单机位 EDL：全部条目 cam=1、无 shot_windows；渲染时不传 --cam2（自动单机位、跳过回放）
python scripts/render_multicam_edl.py \
  --edl examples/edl_singlecam.example.json --cam1 data/cam1.mp4 \
  --out out/highlight_h265.mp4 --crf 28 --workers 3
```

> 输入/输出仅为示例占位路径，脚本全部参数化，运行前请按自己的素材修改。

## 作为 Agent Skill 安装

把整个仓库（或复制 `SKILL.md` + `references/` + `scripts/`）放进你的 Agent 技能目录，例如：

- Trae：`.trae/skills/xbot-video-ai-editor/`
- Claude Code：`.claude/skills/xbot-video-ai-editor/`

Agent 会在你提出「剪辑 Xbot 足球集锦 / 选高光片段 / 重剪某一节 / 单机位或双机位回放」等需求时加载 `SKILL.md` 并按其工作流执行。

## 适用与限制

- **适用**：单机位（跟踪自动变焦 / 固定广角）或双机位（如 XbotGo 类自动跟踪相机 + 对面机位）、业余 8 人/11 人制、夜间或灯光球场、无解说无记分牌；也适用于有解说/记分牌素材（可额外利用）。
- **单机位说明**：没有交叉验证通道，质量更依赖已确认样本、锚点与人工抽帧复核；默认不做回放；详见 `references/07-single-camera-mode.md`。
- **场景理解说明**：`scene_setup.py` 只提供球场/球门/队色初值，任何 ROI 与队色都必须目视复核后写入 `scene.json` 再用；详见 `references/00-scene-understanding-and-pitch-calibration.md`。
- **数据依赖**：需要本场人工确认样本（哪怕一节人工集锦或 20 段手标区间）来做阈值与权重校准；没有样本时只能给保守默认值，质量会明显下降。
- **诚实限制**：纯视觉/音频信号模型对"进攻集锦"的帧级 AUC 上限约 0.68–0.78，不能替代视觉确认；每节务必保留人工/视觉抽查环节，尤其是短促快攻与定位球。
- **隐私**：本仓库不含任何真实比赛素材、队名、日期、场地、比分或个人路径；示例均为脱敏占位数据。

## License

[MIT](LICENSE)
