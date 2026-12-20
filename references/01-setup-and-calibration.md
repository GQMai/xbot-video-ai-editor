# 01 · 素材准备与双机位同步校准

> 推荐先做 `00-scene-understanding-and-pitch-calibration.md` 的场景理解（球场/球门/队色/攻防方向），再做本文件的体检与校准。
> 单机位素材：跳过第 2 节的 `offset` 估计（没有第二机位），但仍需完成第 1 节体检与第 3 节方向/队色校准；其余单机位流程见 `07-single-camera-mode.md`。

## 1. 素材体检

开机位检查，记录到 `_work/meta.json`：

```bash
ffprobe -v error -select_streams v:0 -show_entries stream=codec_name,width,height,r_frame_rate,avg_frame_rate \
  -show_entries format=duration -of json data/cam1.mp4
```

要点：
- 机位1 一般是 **跟踪/自动变焦机位**（画质略低、有全部现场音、会跟随球甩镜）；机位2 是 **对面/侧高机位**（画质更好、视角相反且左右镜像、会大幅变焦摇摄）。
- 记录两机位真实帧率（常见 29.94 / 29.97 / 30），后面渲染重采样会用到。
- 原始素材一律只读；中间文件统一放 `_work/`（或任意临时目录），输出放 `out/`。

## 2. 偏移估计（仅双机位；单机位跳过）

关系式：

```
t_cam2 = t_cam1 + offset
```

步骤：
1. 分别抽 16k 单声道 wav：
   ```bash
   ffmpeg -y -i data/cam1.mp4 -vn -ac 1 -ar 16000 data/cam1.wav
   ffmpeg -y -i data/cam2.mp4 -vn -ac 1 -ar 16000 data/cam2.wav
   ```
2. 互相关估计：
   ```bash
   python scripts/calibrate_offset.py --cam1-wav data/cam1.wav --cam2-wav data/cam2.wav --window 300
   ```
3. **多点复核（至少 10 个点）**：
   - 画面里可读的烧录时钟（若两机位都有）：同一时刻读数差；
   - 同一事件（长哨、开球、进球庆祝第一帧）在两机位的手动定位差；
   - 跨节重复上面步骤，确认 `offset` 为常数且漂移 < 0.3s。若发现跨节偏差 > 1s，不要继续剪辑，先排查帧率/丢帧/录制分段。

## 3. 方向与队色校准

- 找一段明确的"进攻—射门/进球"回合，分别看两机位：确认哪队穿什么颜色、进攻方向在各自画面里是左→右还是右→左（机位2 通常与机位1 镜像）。
- 把队色 HSV 区间（例如红/品红/紫 与 黄）写入配置；`x_team` 统一成"进攻方向为正"的语义（必要时用 `画面宽度*2 - (x1+x2)` 做镜像变换）。
- 门将颜色常与场上队员不同，必须单独记录：**门将颜色 + 中圈开球方颜色**是后续判定进球归属的关键证据。

## 4. 帧率与累计漂移（渲染时注意）

- 源 29.94fps 编码成 `-r 30` 时，每 1 秒源内容会被拉长到约 1.002 秒；10 分钟成片会出现 0.6–1.0 秒累计漂移。
- 后果：JSON 里的 `out_start` 与实际成片时间有 <1s 偏差；抽帧验证时以"片段源秒"为准，不要按成片秒去卡关键帧。
- 若必须精确，可在渲染后用成片首尾帧回查，或在滤镜里用 `setpts=N/(30*TB)` 保持时长一致（会轻微重复/丢帧，通常无感）。

## 5. 目录建议

```
data/          原始素材（gitignore，不入库）
_work/         中间特征、分数、EDL、parts（可清理）
out/           成片与最终 JSON
out/validation.json
```
