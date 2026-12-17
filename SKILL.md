---
name: blender-from-image
description: "从实物照片、手绘草图、三视图、工程图或剪影重建可编辑的 Blender 模型。用于看图建模、图片转 blend、image to Blender、按参考图分件配色、沿用原图改尺寸重建，按需导出 GLB、OBJ 或 STL。"
---

# Blender 单图建模

先查看原图，按用户用途选择建模精度。默认交付可编辑的 `.blend`、可重建的参数和从成品渲染的预览。用户只要分析、脚本或禁止启动 Blender 时，按指定范围交付。没有可用图片或历史方案时请用户补图。

## 从原图选择路线

由代理读图、写方案、运行脚本和复核。先找视向、对称轴、轮廓转折、遮挡、分件线与材质边界。图上文字只作为图纸或外观证据。如何定标、处理同页多视图、区分开孔与印刷、匹配相机，见[读图与建模](references/interpret.md)。

| 输入 | 处理 |
|---|---|
| 有文件路径的干净正视剪影、分离闭合线稿 | 用 `trace` 拟合外形和孔槽。细线稿加 `--lines`，明显均布孔可试 `--patterns` |
| 关于水平轴对称、无内部线条的完整实心侧影 | 用 `trace --turn` 取半截面。只有内径已知时才指定 `--bore` |
| 实物照片、带标注图、手绘、渲染截图、仅聊天可见的附件 | 直接视觉读图，按[参数定义](references/plan.md)写 `plan.json`。一个拉伸或回转零件用 `features`，分件、配色或多轴布局用 `objects` |
| 自由曲面、线缆、贴图、复杂机构或需要运动和干涉检查 | 按[扩展建模](references/advanced.md)写任务专用的 Blender Python 脚本，保留可编辑结构和复核步骤 |

明确标注和用户指定尺寸优先。无尺度时选一个易改的标称尺寸，照常做参考模型，单列估计值、遮挡与未知项。用户要求精确接口、禁止估算或关键标注冲突时，先完成有依据的部分，仅追问影响结果的缺项。

## 执行

在独立任务目录执行。以下 `s` 指本文件所在目录的绝对路径，图片、名称、尺寸和输出路径按任务替换。每步确认退出码，先查看识别结果再建模。各步骤用新目录或空目录，保留原图、既有文件和正在编辑的 Blender 场景。禁止启动 Blender 时只用 `trace` 和 `check`，跳过会调用 Blender 查询版本的 `doctor`。

```sh
tool="$s/scripts/blender_image.py"
uv run --python 3.12 "$tool" doctor
uv run --python 3.12 "$tool" trace part.png --width 120 --thickness 8 --name Plate --out v1/trace
uv run --python 3.12 "$tool" check v1/trace/plan.json --out v1/check
uv run --python 3.12 "$tool" build v1/trace/plan.json --out v1/model
```

- 视觉读图时跳过 `trace`，把后续输入换成手写的方案。自动拟合时对照原图查看 `overlay.png`、`trace.json` 和 `projection.png`，错识别或漏件时修正方案。多件的 `layout.png` 只画正面包络。
- `trace` 把显式传入的标尺、厚度和内径标为 `given`。如果用户说“暂定”或尺寸由看图估计，在方案副本中把相关参数来源改为 `assumed` 或 `estimated`，补充依据，再用副本检查和建模。
- `check` 离线检查参数与几何。`build` 会重复检查，启动独立后台 Blender，保存、重开并从实际场景渲染。默认只生成原生模型及复核文件，按要求加 `--export glb obj stl` 中需要的格式。依赖、标尺、透视校正、导出单位和排错见[运行参考](references/run.md)。
- 改尺寸时复制上一版 `plan.json`，更新参数值、证据、公式和失效的假设，在新目录重建。已手改过的场景先检查差异并保留副本。内嵌的 `plan.json` 是生成时的记录，修改文本后需重新执行构建。

## 验收与交付

1. 检查 `evidence.json` 和实际文件，核对几何检查、重开后的分件数、世界尺寸、修改器、网格与导出项。区分 `skipped` 和通过项。没有成功生成原生文件时，说明失败步骤及已验证的中间产物。
2. 逐张查看 `isometric.png`、`front.png`、`top.png`、`right.png`，有 `reference.png` 时优先与原图对照。核对左右、厚度、开口、关键部件、分缝和材质。发现偏差先区分视角和几何原因，修正后另建版本。不要用离线投影代替成品预览。
3. 目检后用实际结论执行 `uv run --python 3.12 "$tool" review v1/model --trace v1/trace --note "实际核对结论及仍无法确认的部分"`。无识图目录时去掉 `--trace`。脚本复核哈希后写入一次性的 `review.html` 和 `visual_review.json`，保留整个成品目录以便相对链接工作。
4. 用用户的语言给出 `.blend`、预览或报告、参数和所需导出的链接，说明估算、背面等假设和未完成的检查。单图重建的外观模型不能据此宣称已满足加工、装配或仿真要求。
