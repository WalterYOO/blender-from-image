# 本机运行与核对

## 环境

入口是本技能的 `scripts/blender_image.py`。下文使用 shell，`s` 为技能的实际绝对路径。在当前项目的 `skills` 目录可用下面的命令检查。模型输出目录换成任务专用的新路径。

```sh
s="$PWD/blender-from-image"
tool="$s/scripts/blender_image.py"
uv run --python 3.12 "$tool" doctor
uv run --python 3.12 "$tool" selftest
uv run --python 3.12 "$tool" selftest --native
```

- 入口声明了 Python 3.11+、NumPy、Shapely 2、Pillow、OpenCV 依赖。`uv run` 使用隔离环境，首次解析可能需要获取依赖。已有缓存时可加 `--offline`。已有合适环境时直接用 `python "$tool"` 代替 `uv run --python 3.12 "$tool"`。Windows 可在 PowerShell 中把 `$tool` 设为脚本的完整路径。
- `doctor` 查看依赖并调用 Blender 的 `--version`，不会创建模型。默认依次检查 `BLENDER_BIN`、PATH、macOS 的系统或用户 Applications 目录及 Windows 的 Blender Foundation 目录。自定义路径请将 `BLENDER_BIN` 指向可执行文件，如 `/Applications/Blender.app/Contents/MacOS/Blender`。
- `selftest` 只用临时目录检查识图、公式、几何、坐标和防覆盖。`--native` 另启独立后台 Blender，测试保存、重开、渲染、导出与报告。本技能已在 Python 3.12 和 macOS Blender 5.0.1 上测试。Blender 内部只使用随附的 Python 模块。
- 缺 Blender 时仍能执行 `trace` 与 `check`。只做离线检查或禁止启动软件时可略过 `doctor`。用户图片不上传到外部服务。

## 提取轮廓

```sh
uv run --python 3.12 "$tool" trace plate.png --name Plate --width 120 --thickness 8 --patterns --out v1/trace
uv run --python 3.12 "$tool" trace outline.png --lines --span 110 80 560 80 90 --out v2/trace
uv run --python 3.12 "$tool" trace shaft.png --turn --width 100 --bore 10 --out v3/trace
uv run --python 3.12 "$tool" trace photo.png --quad 140 96 995 165 935 690 84 632 --face-size 120 72 --out v4/trace
```

坐标均相对 EXIF 校正后的原图，左上为原点，右和下为正。先看原图，再按实际读数替换示例。

| 选项 | 选择依据 |
|---|---|
| `--width L` 或 `--span x1 y1 x2 y2 L` | 图中水平外接宽度或同平面两点已知间距，单位 mm。两点至少相距 10 px |
| `--quad` 与 `--face-size W H` | 按左上、右上、右下、左下指定已知矩形像素角点和实际宽高。与上述标尺、裁剪互斥 |
| `--crop x y w h` | 分离单件并留出背景边缘。标尺仍在原图坐标中 |
| `--threshold`、`--min-area`、`--tolerance` | 默认用 Otsu 阈值、40 px² 最小孔面积和 1.8 px 拟合容差。先看叠图再决定是否调节 |
| `--lines` | 独立闭合细线。连着引线、尺寸或中心线时直接读图。默认提取亮底或暗底实心掩膜 |
| `--patterns` | 尝试拟合单组同径四角孔或圆周孔。对比 `trace.json` 的 `raw_px`、叠图编号、圆心和首孔角，未匹配时保留原孔位 |
| `--turn` 与可选 `--bore` | 水平轴回转侧影和有依据的通孔直径。不能同时指定线稿、阵列或板厚 |
| `--snap 0.5` | 把拟合长度按 0.5 mm 取整。默认保留拟合值。取整后检查窄槽和孔距 |

无标尺时水平宽度暂定 100 mm，等厚件未给厚度时暂定 5 mm。改变 `Ref` 调整平面尺寸或回转外形，`T` 和 `Bore` 独立控制板厚和轴孔。像素估算始终保留 `reference` 标记。背面台阶、沉孔或漏件在参数中单独修正。

## 检查、生成与改版

```sh
uv run --python 3.12 "$tool" check "$s/references/flange.json" --out demo/check
uv run --python 3.12 "$tool" build "$s/references/camera.json" --out demo/camera --resolution 640 --export glb
uv run --python 3.12 "$tool" build v1/trace/plan.json --out v1/model --export obj stl
```

- `check` 和 `build` 都保存原始方案、解析后的 `resolved.json` 和几何示意。单件的 `projection.png` 是正面投影或回转剖面。多件的 `layout.png` 使用每件的正面凸包和中心深度粗排，省略孔洞和倒角。多件含倒角时，最终包络检查留到 Blender 重开后。
- `build` 使用工厂启动配置并关闭自动执行。只有 `Model` 集合里的成品参与导出。`Boolean tools` 中的工具跟随主体并默认隐藏，在大纲视图中显示相应对象可修改孔位。倒角、布尔修改器和材质保留在 `.blend` 中。`Studio` 存放灯光与相机。渲染默认 640 px，可设 128–4096。
- Blender 世界坐标按米存储，界面显示毫米。GLB 采用米和 glTF 的 Y 向上约定，OBJ 输出 Z 向上、米数值并附同名 MTL，STL 输出 Z 向上、毫米数值。后两者的接收端需按相同单位导入。STL 无材质，多个部件导出到同一文件仍可有多个壳。
- 对比 `resolved.json` 与 `evidence.json`。倒角前逐件检查局部尺寸和体积，分别允许 0.1% 或 0.02 mm、0.15% 或 0.001 mm³ 中较大者。检查修改器求值后的非流形边、相邻面方向、正体积及保存重开的一致性。曲线在成品中离散为网格，阈值用于发现建模差错。多件总体积为逐件求和，重叠部分可能重复计入。
- 目检后按入口说明执行 `review`。它核对原生文件、导出、参数和实际渲染的 SHA-256。加 `--trace` 时会比对原图哈希并将识图叠图嵌入报告。自动记录中的 `visual_review: pending` 保持原样，实际结论另存于 `visual_review.json`。

## 排错

- 多主体、边界截断或套圈不确定时，裁剪单一视图或人工建参数。不要靠提高面积阈值隐藏重要细节。
- 遇到布尔无效、分离、非流形或体积不符，查每一层的起止面、截面方向、共边相切和细小间隙。可在任务副本中临时去掉倒角或后续操作，定位出错特征后恢复并重新验证。
- `doctor` 能读版本但 Blender 在执行脚本前退出时，查看崩溃栈。macOS 受限进程可能在 Metal 设备探测时失败，CPU 渲染设置在此之后才生效。改用获准访问设备的本地后台进程。失败目录只作排错，下一次运行换新目录。
