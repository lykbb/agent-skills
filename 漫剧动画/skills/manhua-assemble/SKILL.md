---
name: manhua-assemble
description: 当用户要把已通过质检的镜头按剧本时长裁切、单镜插帧、叠化拼接成可播成片，或需要生成片尾字并校验总时长时使用。
---
# 漫剧 / 短片插帧拼接

把已经通过质检的镜头，按剧本时长裁切、统一尺寸、单镜插帧，再按分镜表叠化或加片尾，拼成可播成片。

只在裁切、插帧、叠化、片尾字、拼接和成片校验时用本 Skill。还没通过质检的镜头，先回到 [漫剧抽帧质检](../manhua-qc/SKILL.md)，不要在这里将就。

不要让用户挑选剪辑工具。剪辑、插帧、拼接一律用本 Skill 的 ffmpeg 命令或 `scripts/` 下的脚本，不要改插帧参数去「调速度」。

## 顺序（固定，不要对调）

**先按剧本时长裁切 → 统一缩放到成片尺寸 → 再对每一镜单独插帧到 48fps → 再按需要做叠化或片尾 → 最后按镜号拼接。** 不要先拼接再对整片插帧，切镜处会拖影。

输入：`03_执行分镜/shots.json` + `05_镜头/<id>.mp4`。工作目录：`07_剪辑/`。输出：`08_成片/`。默认成片规格：1280×720，48 fps，H.264、`yuv420p`；可加静音 AAC，方便播放器打开。以 `shots.json` 里的 `spec` 为准。

配套脚本在本 Skill 目录的 `scripts/` 下。加载本 Skill 后，用该目录的绝对路径调用，不要假设当前工作目录就是 Skill 目录。

## 一键组装（推荐）

```bash
python3 scripts/assemble_shots.py \
  --project projects/<slug> \
  --shots 03_执行分镜/shots.json \
  --src-dir 05_镜头 \
  --work-dir 07_剪辑 \
  --out 08_成片/<slug>_全片.mp4
```

脚本会：按每段 `trim_start` 与 `duration` 裁切；`scale` + `pad` 到 `spec.width`×`spec.height`（默认 1280×720）；单镜 `minterpolate` 到 `spec.fps`（默认 48）；处理 `fade-*` / `dissolve`；按 `endcard` 生成黑底字；拼接；加上静音音轨；用 ffprobe 校验。任一步失败就退出非零，并在 `07_剪辑/logs/` 留下该步日志。完整且时长正确的中间文件会复用；小于 1KB、无法探测或时长不对的中间文件会自动重做。要强制重做已经合格的中间件，加 `--force`。

叠化默认不吃故事时长：`dissolve_eats` 为 `none`（默认）时先给前一段片尾补 pad，再叠，两段剪后相加仍等于剧本之和。若叙事要求叠化发生在前一段动作的最后几秒内，设 `"dissolve_eats": "outgoing"`，接受总时长 = 两段之和 − 叠化时长。

## 单步命令（只修一镜或排查失败时）

统一尺寸用的滤镜：

```text
scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1
```

裁切（把 `START`、`DUR` 换成该镜的 `trim_start` 和 `duration`）。**若本步滤镜里有 `tpad`，输出侧不要再写一个比补帧后更短的 `-t`，否则 padding 会被裁掉。** 需要限制片源读取长度时，把 `-t` 放在 `-i` 前面作为输入选项，或让输出 `-t` 等于补帧后的时长。

```bash
ffmpeg -y -i 05_镜头/S02.mp4 -ss START -t DUR \
  -vf "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=24,format=yuv420p" \
  -an -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p \
  07_剪辑/trim/S02.mp4
```

单镜插到 48fps（对裁切后的文件做，不要对整片做）：

```bash
ffmpeg -y -i 07_剪辑/trim/S02.mp4 \
  -vf "minterpolate=fps=48:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,fps=48,format=yuv420p" \
  -an -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p \
  07_剪辑/interp/S02.mp4
```

`fade-out` / `fade-in` 写在该镜自己的滤镜里，时间以裁切后的秒为准，例如 6 秒镜末 0.5 秒淡出：`fade=t=out:st=5.5:d=0.5`。

短叠化（默认不吃掉前一段的动作时长：先给前一段片尾克隆补足叠化秒数，再叠）：

```bash
# 例：A 剧本 2s，先 tpad 0.5s 变成 2.5s；与 B（4s）做 0.5s 叠化
# offset = 2.5 - 0.5 = 2.0；输出时长 = 2.5 + 4 - 0.5 = 6.0，等于两段剧本之和
ffmpeg -y -i 07_剪辑/interp/S16A.mp4 -i 07_剪辑/interp/S16B.mp4 \
  -filter_complex "[0:v][1:v]xfade=transition=fade:duration=0.5:offset=2.0,format=yuv420p[v]" \
  -map "[v]" -an -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p \
  07_剪辑/interp/S16AB.mp4
```

片尾字幕（两行错开淡入的例子，5 秒黑底）。不要让生视频模型写字：

```bash
FONT=/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc
ffmpeg -y -f lavfi -i color=c=black:s=1280x720:d=5:r=48 \
  -vf "drawtext=fontfile=${FONT}:font='Noto Sans CJK SC':text='第一行':fontsize=40:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2-36:alpha='if(lt(t,0.35),t/0.35,1)',drawtext=fontfile=${FONT}:font='Noto Sans CJK SC':text='第二行':fontsize=40:fontcolor=white:x=(w-text_w)/2:y=(h-text_h)/2+36:alpha='if(lt(t,2),0,if(lt(t,2.4),(t-2)/0.4,1))'" \
  -t 5 -c:v libx264 -preset veryfast -crf 18 -pix_fmt yuv420p -an \
  07_剪辑/interp/T99.mp4
```

找不到该字体时，改用系统里已有的中文字体（`fc-list :lang=zh`）。

拼接并加上静音音轨：

```bash
# concat.txt 每行：file '/绝对或相对路径/S01.mp4'
ffmpeg -y -f concat -safe 0 -i 07_剪辑/trim/concat.txt -c copy 07_剪辑/interp/_concat_raw.mp4
# 若 copy 失败（时间基不一致），改为重新编码拼接，不要当成功
ffmpeg -y -i 07_剪辑/interp/_concat_raw.mp4 -f lavfi -i anullsrc=r=48000:cl=stereo \
  -shortest -c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p -r 48 \
  -c:a aac -b:a 128k -ac 2 -movflags +faststart \
  08_成片/<slug>_全片.mp4
```

## 失败怎么处理

| 现象 | 处理 |
|---|---|
| 某镜 trim/插帧非零退出 | 读 `07_剪辑/logs/` 对应日志；先单独重跑该镜，不要整片接着拼 |
| concat `-c copy` 失败 | 改为重新编码拼接；仍失败则检查是否有镜未统一到 1280×720 / 48fps |
| 叠化后总时长短了一截 | 检查是否用输出 `-t` 裁掉了 `tpad`，或 `offset` 与两段时长不一致 |
| 成片时长与分镜表不符 | 列出每段探测时长，对账叠化规则后，只重做对不上的段 |
| 切镜处出现拖影 | 几乎一定是整片插帧了；拆开按镜单独插帧再拼接 |
| 个别镜头差几像素拼不上 | 不要手改分辨率；重新走 scale+pad |

## 成片校验

```bash
ffprobe -v error -show_entries format=duration,size \
  -show_entries stream=codec_name,width,height,r_frame_rate,pix_fmt,nb_frames,sample_rate,channels \
  -of json 08_成片/<slug>_全片.mp4
ffmpeg -v error -i 08_成片/<slug>_全片.mp4 -f null -
```

必须同时满足：总时长与分镜表一致（允许 ±0.1 秒封装误差）；画面 1280×720；恒定 48 fps；`yuv420p`；有可播放的音轨（无声片用静音 AAC 即可）。然后用正常速度通看全片，检查卡顿、跳切、走样、门和道具变状态。只修最早出问题的那一镜，再重拼受影响的衔接，不要无范围重做。

## 不要做的事

- 不要先拼接再对整片插帧
- 不要改 `minterpolate` 参数去「调速度」
- 不要让模型生成片尾或字幕，用黑底 `drawtext`
- 不要把未通过质检的镜头拼进去
