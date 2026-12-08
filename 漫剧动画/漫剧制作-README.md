# 漫剧制作 Skill（可执行流水线）

从剧本做到可播连续动画成片。按实际跑通《以后》的流程拆开，可单独调用，也可走总流程。分类入口见 [README](README.md)。本文件不收录该片剧本或成片。

七个 Skill 都在 `skills/` 下，彼此同级。

## Skill 列表

| 目录 | 做什么 |
| --- | --- |
| `skills/manhua-storyboard/` | 拆镜、对账，写出 `shots.json` |
| `skills/manhua-camera/` | 填运镜合同，写成图生视频提示句 |
| `skills/manhua-masters/` | 锁定定妆、场景、道具和风格参考 |
| `skills/manhua-i2v/` | 按合同逐镜生成连续动画 |
| `skills/manhua-qc/` | 抽首中尾帧验收，跑偏就重生 |
| `skills/manhua-assemble/` | 单镜插帧后按剧本拼成片 |
| `skills/manhua-workflow/` | 总流程，只负责按顺序调用上面这些 |

入口一般先看 `skills/manhua-workflow/SKILL.md`。只要其中一步，直接打开对应目录的 `SKILL.md`。各 Skill 正文里的交叉引用使用同级相对路径，例如 `../manhua-storyboard/SKILL.md`。

## 说明

- 成片必须是生成出来的连续运动，禁止把母版做成 Ken Burns / 幻灯片当影片。
- 声音步骤还没实跑过，所以没有单独的声音 Skill。
- `skills/manhua-qc/scripts/qc_frames.py`、`skills/manhua-assemble/scripts/assemble_shots.py` 是配套脚本；`skills/manhua-workflow/scripts/` 里有一份备用拷贝。安装时拷完整叶子目录，不要只取 `SKILL.md`。
- 本目录不含成片、私有剧本、API Key、本机路径或账号配置。项目文件放在使用者自己的 `projects/<slug>/` 下。
