# Xbot Video AI Editor

> 从 Xbot / XbotGo 双机位整场足球录像，自动剪出多机位高光集锦的 AI Agent Skill。
> 双机位独立识别 → 交叉验证加权融合 → 事件硬约束 → 回放有效性 → H.265 成片。

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

## 这是什么

一套面向「夜间业余足球 / 自动跟拍机位」的实战剪辑方法论 + 可复用脚本，打包为通用 Skill（可直接放到 `.trae/skills/`、`.claude/skills/` 等 Agent 技能目录使用）。

核心不是「调一个模型」，而是把四件事做对：

1. **双机位同步校准**：用音频/画面把机位 2 映射到机位 1 时间轴，并多点复核漂移。
2. **双机位各自独立识别，再做交叉验证**：每台机位只用自己画面的特征、各自训练/推理，得到各自的候选集与分数；再按权重融合（含一致性加分）。不拿一个机位的判断直接覆盖另一个。
3. **进球/哨声/死球事件规则**：哨声只当「死球时间戳」，进球必须视觉确认；已确认进球写成硬约束（必须覆盖 / 必须剔除）。
4. **回放与输出工程化**：只回放「另一机位确实拍到动作」的片段；正片只换机位不中途硬切；全流程单文件 H.265（hvc1 + faststart）。

## 目录结构

```
.
├── SKILL.md                         # Skill 主文件：触发条件、工作流、验收标准
├── references/
│   ├── 01-setup-and-calibration.md  # 素材检查、双机位同步与校准
│   ├── 02-highlight-detection.md    # 单机位特征/模型、双机位融合、指标与回归校验
│   ├── 03-goal-and-whistle-rules.md # 哨声审计、视觉确认进球、goal_guard 硬约束
│   ├── 04-multicam-editing-and-replays.md # 主机位/回退/回放有效性与剪辑规则
│   ├── 05-rendering-and-encoding.md # H.265 渲染、时钟条、concat 与验片
│   └── 06-lessons-learned.md        # 踩坑清单与经验教训
├── scripts/
│   ├── calibrate_offset.py          # 双机位音频偏移估计
│   ├── whistle_audit.py             # 哨声审计（区分单声死球哨与成簇终场哨）
│   ├── dual_cam_fusion.py           # 双机位分数融合、阈值校准、候选片段解码与评估
│   ├── goal_guard.py                # 进球硬约束校验
│   └── render_multicam_edl.py       # 通用多机位 EDL 渲染器（libx265 / hvc1）
├── examples/
│   ├── edl.example.json
│   ├── goal_guard.example.json
│   └── scores.example.csv
├── LICENSE
└── README.md
```

## 快速开始

```bash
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

> 输入/输出仅为示例占位路径，脚本全部参数化，运行前请按自己的素材修改。

## 作为 Agent Skill 安装

把整个仓库（或复制 `SKILL.md` + `references/` + `scripts/`）放进你的 Agent 技能目录，例如：

- Trae：`.trae/skills/xbot-video-ai-editor/`
- Claude Code：`.claude/skills/xbot-video-ai-editor/`

Agent 会在你提出「剪辑 Xbot 足球集锦 / 选高光片段 / 重剪某一节 / 双机位回放」等需求时加载 `SKILL.md` 并按其工作流执行。

## 适用与限制

- **适用**：固定/跟拍双机位（如 XbotGo 类自动跟踪相机）、业余 8 人/11 人制、夜间或灯光球场、无解说无记分牌；也适用于有解说/记分牌素材（可额外利用）。
- **数据依赖**：需要本场人工确认样本（哪怕只是一节人工集锦或 20 段手标区间）来做阈值与权重校准；没有样本时只能给保守默认值，质量会明显下降。
- **诚实限制**：纯视觉/音频信号模型对"进攻集锦"的帧级 AUC 上限约 0.68–0.78，不能替代视觉确认；每节务必保留人工/视觉抽查环节，尤其是短促快攻与定位球。
- **隐私**：本仓库不含任何真实比赛素材、队名、日期、场地、比分或个人路径；示例均为脱敏占位数据。

## License

[MIT](LICENSE)
