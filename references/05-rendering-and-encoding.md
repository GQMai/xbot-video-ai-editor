# 05 · 渲染与编码（H.265 单文件）

## 1. 输出规范

- 视频：`libx265`，`-preset medium -crf 28`，`-tag:v hvc1`（Apple/QuickTime 兼容），`-pix_fmt yuv420p`，`-r 30`。
- 音频：`aac -b:a 160k -ac 2`（源为 44.1k 立体声时）。
- 封装：逐段编码为 mp4 → 用 concat demuxer `-c copy` 拼接 → `-movflags +faststart`。
- 只保留最终单文件 H.265，不保留 x264 中间版/两套输出；临时 `parts/` 渲染完删除。

## 2. 单段渲染滤镜

```
[0:v][1:v]overlay=32:24[bg];
[bg]drawtext=fontfile=<clock_font>:fontsize=30:fontcolor=0xFFDC78:
    x=<CLOCK_X>:y=54:text='%{eif:(t+OFF)/60:d:2}:%{eif:mod(t+OFF,60):d:2}'[vout]
```

- `0:v`：正片/回放视频源（cam1 或 cam2，`-ss src0 -t dur` 输入定位）；
- `1:v`：计分条 PNG（可省略；省略时去掉 overlay 分支）；
- `2:a`：始终是机位1 音轨（`-ss a_src_cam1 -t dur`）；
- 音频滤镜：`afade=t=in:st=0:d=0.25,afade=t=out:st=<dur-0.45>:d=0.4`。

## 3. 渲染器用法

```bash
# 双机位
python scripts/render_multicam_edl.py \
  --edl out/edl_1.json --cam1 data/cam1.mp4 --cam2 data/cam2.mp4 \
  --out out/period1_h265.mp4 --crf 28 --workers 3 --fps 30 \
  [--bar out/bar.png] [--no-clock] [--clock-font /path/to/font.ttc] [--no-replay]

# 单机位：省略 --cam2（或加 --single-cam）→ 全部片段 cam=1、忽略 shot_windows、无回放
python scripts/render_multicam_edl.py \
  --edl out/edl_single.json --cam1 data/cam1.mp4 \
  --out out/period1_h265.mp4 --crf 28 --workers 3 \
  [--bar out/bar.png] [--no-clock] [--clock-font /path/to/font.ttc]
```

行为：
- 读取 `edl` 与 `shot_windows`，生成 `*_replay.json` 序列（每条含 `kind, clip, cam, src0, dur, a_src_cam1, b_src_cam1, out_start`）；
- 并发逐段编码（默认 3 线程），全部成功后 concat；任一失败抛错并打印 stderr 末尾；
- 完成后删除临时 parts。

## 4. 验片（必做）

```bash
ffprobe -v error -show_entries format=duration,size \
  -show_entries stream=codec_name,codec_tag_string,width,height,r_frame_rate \
  -of default=nw=1 out/period1_h265.mp4
```

检查清单：
- [ ] 时长 ≈ 各段 `dur` 之和（偏差 < 1%，主要是帧率取整/重采样所致）；
- [ ] `Video: hevc (Main) (hvc1 ...)`、`Audio: aac`；
- [ ] 抽帧：首段、末段、每个进球/锚点片段起止 ±1s 均能正常解码且内容正确；
- [ ] 末段不是赛后散步/握手；对方进球不在任何片段中；
- [ ] 文件大小合理（夜晚 1080p30、大量草地画面 CRF28 约 3 Mbps 量级）。

## 5. 常见坑

- `ffmpeg` 版本过旧可能导致 `libx265` 参数差异；先 `ffmpeg -encoders | grep 265` 确认。
- `-ss` 放在 `-i` 前是快速定位（关键帧 seek），对本流程足够精确（±0.1s）；若遇到首帧黑屏可改用 `-i` 后再 `-ss`。
- 并发渲染不要让所有任务同时写同一临时文件；每个片段独立文件名。
- 用 Windows 路径时注意反斜杠转义；脚本内统一用 `os.path` 与绝对路径。
- 若需计分条上的队名/颜色，属于素材隐私，请本地生成、不要提交到公开仓库。
