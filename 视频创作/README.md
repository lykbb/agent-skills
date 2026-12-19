# 视频创作

把参考视频中值得复用的镜头做成分镜卡，再为新口播挑选合适的画面。两套 Skill 可以分开使用。只做拆解时，无需准备 Remotion 工程。

| 任务 | 使用入口 | 交付内容 |
| --- | --- | --- |
| 从参考视频里选镜 | [拆视频成分镜卡](skills/extract-video-layout-cards/SKILL.md) | 先出版式、动效、风格总览。有多种排法时另出变体总览 |
| 把选中的镜头做成卡 | [第 6 版分镜卡模板](skills/extract-video-layout-cards/templates/_分镜卡模板.md) | Markdown 分镜卡、静音参考 MP4、浏览 GIF 和构图灰模 |
| 给口播选卡、按卡制作或验收 | [Remotion B-roll 动效](skills/create-remotion-broll/SKILL.md) | 可以只选卡、只出方案或只评审。制作和渲染按请求执行 |

## 从哪里开始

把所需的整个 Skill 文件夹放入 Agent 使用的技能目录，保留其中的脚本、模板和参考文件。也可以在仓库中直接读取相应的 `SKILL.md`。下列示例可以直接发给 Agent。

**先挑镜头**

> 用 $extract-video-layout-cards 拆我提供的参考视频。优先看 B-roll，A-roll 只挑值得复用的少量代表镜头。先给我看总览。

**再选具体排法**

> 从总览中找到我点名的版式和排法。核对原片的完整进出场，再做分镜卡和灰模，先不用写 Remotion 代码。

**为新口播选卡**

> 用 $create-remotion-broll 在我指定的分镜库里为这段口播挑卡，写清命中原因、所需素材和不适合的地方。先只选卡。

## 如何读编号

V5 按主体、信息结构和阅读路径确定基础版式。例如讲者身边出现信息卡时，单侧、双侧和叠放可归在同一版式下。主图只占一格，变体图并排展示不同排法。

| 示例 | 含义 |
| --- | --- |
| `02` | 一个基础版式 |
| `02A`、`02B` | 同一版式的主排法与另一种排法，各有自己的固定区域 |
| `E03` | 原片里的一段实际使用记录，可回查时间与具体搭配 |
| `M01`、`F01` | 动效和风格的独立编号 |

编号只在同一来源和版本中有效。扫描负责提供候选，Agent 或复核人需对照稳定画面决定取舍。保留拆解目录下的 `.过程/shots.json`、`动效.json` 和 `风格.json`，后续查找片段和制卡需要它们。

## 运行条件

- 拆解和检索脚本使用 Python 3.9 或更高版本。抽帧和转码需要 `ffmpeg`、`ffprobe`，制卡还需支持 libx264 与 `-fps_mode`。绘图需要支持无头模式的 Chrome、Edge 或 Chromium。可用 `VIDEO_LAYOUT_BROWSER` 指定浏览器可执行文件。
- 在项目根目录用 `export VIDEO_LAYOUT_ROOT="$PWD/分镜素材"` 指定素材目录。原片放在该目录的 `待拆视频/`，拆解输出放在 `01_拆解/`，分镜卡放在 `02_分镜库/<分组>/<卡名>/`。默认灰模按 16:9 横屏绘制。
- [分镜卡检索](skills/create-remotion-broll/references/storyboard-matching.md) 只读取指定目录中的卡头。使用 `--library` 指向分镜库。检索无需安装 Remotion，实际制作时使用自己的 Node.js 与 Remotion 工程。
- 分镜卡草稿需补测位置、关键帧、触发和收尾条件。按 [复刻说明](skills/create-remotion-broll/references/storyboard-reproduction.md) 制作后，用 [验收清单](skills/create-remotion-broll/references/reproduction-qc.md) 检查构图、时序和可读性。

## 检查脚本入口

在本目录下运行，查看可用子命令和参数。

```sh
python3 -B skills/extract-video-layout-cards/scripts/find_layouts.py --help
python3 -B skills/create-remotion-broll/scripts/match_storyboards.py --help
```

包内只含通用方法、脚本和模板。请使用有权处理的参考素材，发布前核对画面、人物、商标、字体与音乐的使用范围。
