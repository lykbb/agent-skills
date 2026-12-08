# 漫剧动画

从剧本做到可播连续动画成片的自包含流水线：分镜 → 运镜 → 母版 → 图生视频 → 抽帧质检 → 插帧拼接。本目录是 `agent-skills` 仓库的一个业务分类，入口即本 README。

这是可执行的制作流程，不是提示词合集。提示词包仍归 [漫剧提示词](../漫剧提示词/README.md)；那边目前只放分类说明，具体提示词包尚未上传。

总入口是 [漫剧制作流程](skills/manhua-workflow/SKILL.md)。只要其中一步，直接打开对应 Skill。步骤说明也见 [漫剧制作 README](漫剧制作-README.md)。

## 文件夹结构

```text
漫剧动画/
├── README.md
├── 漫剧制作-README.md
└── skills/
    ├── manhua-workflow/      总编排入口
    ├── manhua-storyboard/
    ├── manhua-camera/
    ├── manhua-masters/
    ├── manhua-i2v/
    ├── manhua-qc/            含 scripts/qc_frames.py
    └── manhua-assemble/      含 scripts/assemble_shots.py
```

`skills/manhua-workflow/scripts/` 里另有质检和拼接脚本的备用拷贝。安装或调用时以各专用 Skill 自己的 `scripts/` 为准。

## Skill 分工

| Skill | 用途 |
| --- | --- |
| `manhua-workflow` | 总流程：锁规格、按顺序调用下面六个 Skill，并做验收交接 |
| `manhua-storyboard` | 拆镜，对账故事镜 / 生成段 / 剪辑段，写出 `shots.json` |
| `manhua-camera` | 填写运镜合同，写成图生视频提示里的运镜句 |
| `manhua-masters` | 锁定人物定妆、场景底板、道具和风格参考 |
| `manhua-i2v` | 按合同逐镜生成连续动画 |
| `manhua-qc` | 抽首、中、尾帧验收，跑偏就重生 |
| `manhua-assemble` | 单镜插帧后按剧本时长拼接成片 |

## 推荐使用顺序

1. 从 [manhua-workflow](skills/manhua-workflow/SKILL.md) 进入，先锁画幅、时长和故事镜。
2. 分镜写出同源的执行分镜和 `shots.json`。
3. 运镜把每段写成可执行合同，再翻译成带方向、幅度、时间和落幅的提示句。
4. 母版锁定并验收后，才逐镜图生视频。每一镜回到原始母版取身份。
5. 每段生成后立刻抽帧质检。人物、动作、门或道具严重跑偏就重生，不凑合剪进去。
6. 全部通过后，先按剧本时长裁切并单镜插帧，再按分镜拼接，最后通看全片。

成片必须是生成出来的连续运动。母版只是素材，不要把母版做成缓动、Ken Burns 或幻灯片当影片。声音还没有单独的 Skill，后做，不改已经锁死的画面时长。

## 使用与安装

- 安装时拷完整叶子目录（含 `SKILL.md` 与 `scripts/`），不要只取 `SKILL.md`。
- 七个 Skill 可分别安装、分别调用。走完整流程时以 `manhua-workflow` 为入口，其余六个作为分工环节被引用。
- Skill 之间用同级相对路径互相引用（如 `../manhua-storyboard/SKILL.md`）。安装时保持这七个目录互为同级，不要拆散。
- 项目工作目录用相对约定 `projects/<slug>/`（`01_剧本` 到 `08_成片`）。参考图放在该项目目录里，由使用者自己提供。
- 依赖：Python 3（脚本为标准库）以及本机 `ffmpeg` / `ffprobe`。图生视频用使用者当前环境已经接好的模型；本包不附模型、账号或密钥。

## 公开范围

- 本分类只收录制作方法与质检、拼接脚本，不含成片、镜头素材、私有剧本或角色设定原件。
- 不含 API Key、账号配置、登录态或本机绝对路径。
- 真实剧本、母版图和成片留在本地，不要提交回本仓库。
