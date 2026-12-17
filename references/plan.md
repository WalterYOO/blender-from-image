# 参数与坐标

用 UTF-8 编写 `plan.json`。可直接运行的两份示例是[分件相机](camera.json)和[六孔法兰](flange.json)。单件沿用 `solidworks-from-image` 的 v1 轮廓格式。脚本独立运行，不需要安装同级技能。

## 先选坐标系

| 方案 | 几何与尺度 | 检查 |
|---|---|---|
| 根字段 `objects` | Blender 世界 X 向右、Z 向上，正面相机位于 −Y，Y 增大表示向后。适合产品和分件场景 | `checks.size` 是世界 XYZ 总包络，即宽、深、高 |
| 根字段 `features` | 单一零件，局部 XY 为图纸平面，局部 Z 朝观察者。脚本自动绕 X 转 +90°，映射为世界 `(x,-z,y)` | `checks.size` 是倒角前局部 XYZ 尺寸，即图宽、图高、厚度。可填 `checks.volume`，单位 mm³ |

二选一。两者成品的 `evidence.json → reopened.size_mm` 均为世界 XYZ，`reopened.objects[].size_mm` 为零件局部尺寸。例图宽 120、高 72、厚 8，单件方案填 `[120,72,8]`，在 Blender 重开后世界尺寸为 `[120,8,72]`。

## 公共字段

- 固定 `version: 1`、`units: "mm"`。角度用度。`name` 同时用作文件名，限 1–60 个汉字、字母、数字、连字符或下划线。
- `source.image` 填真实文件名或聊天附件描述，`source.view` 可写视图说明。可选 `source.direction` 为包围盒中心指向相机的世界向量，如 `[1,-2,0.6]`，会增加正交的 `reference.png`。再加 `source.lens_mm`（8–300）时用透视投影，按 36 mm 画幅宽度拟合。两项均用于匹配原图，不改变模型。
- `params` 按声明顺序计算。值填数字或以 `=` 开头的公式，仅支持已有参数名、括号、正负和四则运算。参数名需为标识符。`source` 分别用 `given` 用户提供、`drawing` 读到标注、`derived` 确定量推导、`estimated` 视觉估算、`assumed` 暂定。`note` 可记依据。避免把凭比例推测的尺寸写成图纸标注。
- `assumptions` 必填，`unknowns` 可选，均为说明数组。有估算、像素拟合、假设或未知项时用 `mode: "reference"`。仅当全部几何有依据、记录了尺寸参数且无待定项时用 `"dimensioned"`。检查器只能验证字段与内部一致性。
- `checks` 可省略，最好取独立已知量。几何和材质中的数值可以引用参数。未知字段会被拒绝，任务自定义内容放在独立文件。

## 分件建模

下面的立式面板将挖孔轮廓转到正面，按钮位于面板前方。复杂组合见 [camera.json](camera.json)。

```json
{
  "version":1, "units":"mm", "name":"Panel", "mode":"reference",
  "source":{"image":"正面照片", "direction":[0.6,-1,0.3]},
  "params":{
    "W":{"value":120, "source":"given"},
    "H":{"value":"=W*0.6", "source":"estimated", "note":"同平面宽高比"},
    "T":{"value":8, "source":"assumed"}
  },
  "assumptions":["面板厚度暂定，四孔按贯穿建模，按钮按圆柱近似"],
  "unknowns":["背面结构"],
  "objects":[
    {"name":"面板","type":"profile","location":[0,0,"=H/2"],"rotation":[90,0,0],
     "features":[
       {"op":"base","name":"底板","depth":"=T","profiles":[{"type":"rect","w":"=W","h":"=H","r":8}]},
       {"op":"cut","name":"安装孔","depth":"through","profiles":[
         {"type":"circle","d":10,"pattern":{"kind":"grid","nx":2,"ny":2,"dx":"=W-30","dy":"=H-28"}}]}
     ]},
    {"name":"按钮","type":"cylinder","d":24,"h":6,"location":[0,-3,"=H/2"],"rotation":[90,0,0],
     "bevel":1,"material":{"color":"#E48742","metallic":0.2,"roughness":0.36}}
  ],
  "checks":{"size":["=W","=T+6","=H"]}
}
```

`objects` 接受 1–256 个有唯一 `name` 的物体，名称不含空格且不超过 60 个 UTF-8 字节。`location` 为原点在世界中的位置，`rotation` 为 Blender XYZ 欧拉角，均默认 `[0,0,0]`。基础体以中心为原点，尺寸在旋转前定义。

| type | 必需参数 |
|---|---|
| `box` | `size` 为局部 XYZ 全长 |
| `cylinder` | `d` 直径，`h` 全高，轴沿局部 Z |
| `ellipsoid` | `size` 为三个全直径，等长即球，不加倒角 |
| `profile` | 用下节的 `features`，原点由轮廓坐标和深度决定。放入场景时无自动旋转，正面板用 `[90,0,0]` |

可选 `material` 包含 sRGB `color`（`#RRGGBB`）、`metallic` 和 `roughness`（0–1）。`bevel` 是非负倒角宽度，需小于最短包络边的一半，局部窄缝还会限制实际宽度。这两项写在各物体内，单件方案则写在根层。

## 轮廓与回转

每组 `features` 只建一个连续实体。特征 `name` 不重复。先确定局部原点，按以下两类选一种。

**平行拉伸**。第一项 `op: "base"` 用单一轮廓，随后按顺序用 `boss` 并入或 `cut` 切除。每项包含 `profiles` 和 `depth`。同一步的轮廓之间不能相切、嵌套或重叠。单步展开后至多 128 个轮廓。

- `base` 默认从 `-depth` 到 0，`boss` 默认从 0 到 `depth`。可用 `z` 覆盖起始面，均向局部 +Z 拉伸。
- `cut` 的 `depth` 为 `"through"` 时双向贯穿。正数深度表示从局部 Z=0 向 −Z 盲切，改用 `side: "+"` 时向 +Z。其他切削起始面或斜孔走[扩展建模](advanced.md)。
- 轮廓 `type` 可用 `circle`（直径 `d`）、`rect`（`w,h` 和可选圆角半径 `r`）、`slot`（含两端弧的总长 `length` 和 `width`，长轴默认水平）、`poly`（`points` 按边界顺序写 3–128 对坐标，不重复首点）。先绕局部原点逆时针转 `angle`，再移到 `x,y`，均默认零。
- 单个轮廓可含 `pattern`。`grid` 用 `nx,ny` 个数与 `dx,dy` 中心距，整体以 `x,y` 为中心。`polar` 用 `count,radius`，`start` 默认从 +X 起逆时针均布，`rotate: true` 让图形随之转动。一个孔组共用一个布尔工具，数量通过改参数重建。

**回转**。只放一个 `revolve`。绕局部 X 轴转一圈，`section` 为闭合半截面的 `[轴向位置,非负半径]`，不重复首点。下边贴轴得到实心，离轴可留内孔。例如带 Ø10 通孔的阶梯套筒可写为

```json
[{"name":"套筒","op":"revolve","section":[[-30,5],[-30,12],[-16,12],[-16,20],[30,20],[30,5]]}]
```
