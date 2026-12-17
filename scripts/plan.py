"""Image-based profiles and scene layout. Single-part plans follow solidworks-from-image v1."""

from __future__ import annotations
import ast
import hashlib
import json
import math
import operator
import re
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, Point, box
from shapely.ops import unary_union
from shapely import affinity
from PIL import Image, ImageDraw


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read_json(path):
    def unique(items):
        d = {}
        for k, v in items:
            require(k not in d, f"重复字段 {k}")
            d[k] = v
        return d

    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def write_json(path, obj):
    data = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
    with Path(path).open("x", encoding="utf-8") as dst:
        dst.write(data + "\n")


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fresh(path):
    p = Path(path).expanduser().resolve()
    if p.exists():
        require(p.is_dir() and not any(p.iterdir()), f"输出目录非空，请另选新目录 {p}")
    else:
        p.mkdir(parents=True)
    return p


def fields(data, keys, required=""):
    require(isinstance(data, dict), "需要 JSON 对象")
    extra = data.keys() - set(keys.split())
    missing = set(required.split()) - data.keys()
    require(not extra, f"不认识的字段 {sorted(extra)}")
    require(not missing, f"缺少字段 {sorted(missing)}")


def finite(v):
    require(type(v) in (int, float) and abs(v) <= 1e6 and math.isfinite(v), f"无效数值 {v!r}")
    return float(v)


def number(v, params):
    if not isinstance(v, str):
        return finite(v)
    require(v.startswith("=") and 1 < len(v) <= 100, f"公式必须以 = 开头且不超过 100 字符 {v}")
    ops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}

    def parse(n):
        if isinstance(n, ast.Constant):
            return finite(n.value)
        if isinstance(n, ast.Name) and n.id in params:
            return params[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            return (-1 if isinstance(n.op, ast.USub) else 1) * parse(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in ops:
            return finite(ops[type(n.op)](parse(n.left), parse(n.right)))
        raise ValueError(f"只允许已定义参数、括号与四则运算 {v}")

    return parse(ast.parse(v[1:].strip(), mode="eval").body)


def rotate(x, y, deg):
    a = math.radians(deg)
    return (x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a))


def transform(s, point):
    a, b = rotate(*point, s["angle"])
    return (round(s["x"] + a, 9), round(s["y"] + b, 9))


def expand(raw, params):
    def num(v):
        return number(v, params)

    def count(v):
        v = num(v)
        require(1 <= v <= 128 and v.is_integer(), "阵列数量须为 1 到 128 的整数")
        return int(v)

    allowed = {"circle": "d", "rect": "w h r", "slot": "length width", "poly": "points"}
    k = raw["type"]
    require(k in allowed, f"不支持的轮廓 {k}")
    fields(raw, "type x y angle pattern " + allowed[k])
    s = dict(type=k, **{q: num(raw.get(q, 0)) for q in ("x", "y", "angle")})
    if k == "poly":
        require(isinstance(raw["points"], list) and 3 <= len(raw["points"]) <= 128, "多边形需 3 到 128 个点")
        pts = [[num(x), num(y)] for x, y in raw["points"]]
        require(
            min(math.dist(a, b) for a, b in zip(pts, pts[1:] + pts[:1])) >= 0.001,
            "多边形有重复点或短边，结尾不重复首点",
        )
        poly = Polygon(pts)
        require(poly.is_valid and poly.area > 1e-6, "多边形自交或退化")
        s["points"] = pts
    elif k == "circle":
        s["d"] = num(raw["d"])
        require(s["d"] > 0.001, "圆的直径必须为正")
    elif k == "rect":
        s.update(w=num(raw["w"]), h=num(raw["h"]), r=num(raw.get("r", 0)))
        require(
            min(s["w"], s["h"]) > 0.001 and 0 <= 2 * s["r"] < min(s["w"], s["h"]),
            "矩形尺寸无效，圆角直径需小于短边，半圆端用 slot",
        )
    else:
        s.update(length=num(raw["length"]), width=num(raw["width"]))
        require(s["length"] > s["width"] > 0.001, "槽总长须大于槽宽，圆孔用 circle")
    if "pattern" not in raw:
        return [s]
    p = raw["pattern"]
    if p["kind"] == "grid":
        fields(p, "kind nx ny dx dy")
        nx, ny = count(p.get("nx", 1)), count(p.get("ny", 1))
        dx, dy = num(p.get("dx", 0)), num(p.get("dy", 0))
        require(nx * ny <= 128 and (nx == 1 or dx > 0) and (ny == 1 or dy > 0), "检查阵列节距与总数")
        return [
            dict(s, x=s["x"] + (i - (nx - 1) / 2) * dx, y=s["y"] + (j - (ny - 1) / 2) * dy)
            for j in range(ny)
            for i in range(nx)
        ]
    require(p["kind"] == "polar", "pattern.kind 仅支持 grid / polar")
    fields(p, "kind count radius start rotate")
    n, r = count(p["count"]), num(p["radius"])
    require(r > 0 and type(p.get("rotate", False)) is bool, "检查阵列半径和 rotate")
    out = []
    for i in range(n):
        a = num(p.get("start", 0)) + i * 360 / n
        dx, dy = rotate(r, 0, a)
        out.append(dict(s, x=s["x"] + dx, y=s["y"] + dy, angle=s["angle"] + (a if p.get("rotate") else 0)))
    return out


def outline(s, segments=128):
    """Planar profiles. The dry run uses finer arcs than the final mesh."""
    k = s["type"]
    if k == "circle":
        return Point(s["x"], s["y"]).buffer(s["d"] / 2, quad_segs=segments)
    if k == "poly":
        return Polygon([transform(s, p) for p in s["points"]])
    if k == "slot":
        from shapely.geometry import LineString

        a = (s["length"] - s["width"]) / 2
        geom = LineString([(-a, 0), (a, 0)]).buffer(s["width"] / 2, quad_segs=segments)
    else:
        r = s["r"]
        a, b = s["w"] / 2 - r, s["h"] / 2 - r
        geom = box(-a, -b, a, b)
        if r:
            geom = geom.buffer(r, quad_segs=segments)
    return affinity.translate(affinity.rotate(geom, s["angle"], origin=(0, 0)), s["x"], s["y"])


def compile_plan(plan):
    fields(
        plan,
        "version name units mode source params assumptions unknowns features objects checks material bevel",
        "version name units mode source assumptions",
    )
    require(("features" in plan) != ("objects" in plan), "在 features 和 objects 之间选一种建模方式")
    require(
        type(plan["version"]) is int and plan["version"] == 1 and plan["units"] == "mm",
        "只接受 version=1，单位 mm",
    )
    require(
        re.fullmatch(r"[\w-]{1,60}", plan["name"])
        and not re.fullmatch(r"(?i:con|prn|aux|nul|com\d|lpt\d)", plan["name"]),
        "文件名限 1 到 60 个汉字、字母、数字、连字符或下划线",
    )
    require(plan["mode"] in ("reference", "dimensioned"), "mode 应为 reference 或 dimensioned")
    require(
        isinstance(plan["source"], dict)
        and isinstance(plan["source"].get("image"), str)
        and plan["source"]["image"].strip(),
        "source.image 写图片文件名或对话附件描述",
    )
    for key in ("assumptions", "unknowns"):
        require(
            isinstance(plan.get(key, []), list)
            and all(isinstance(q, str) and q.strip() for q in plan.get(key, [])),
            f"{key} 应为说明列表",
        )
    params = {}
    inferred = []
    for name, entry in plan.get("params", {}).items():
        require(name.isidentifier(), f"参数名无效 {name}")
        fields(entry, "value source note", "value source")
        require(
            entry["source"] in ("given", "drawing", "derived", "estimated", "assumed"), f"{name} 来源不明"
        )
        if entry["source"] in ("estimated", "assumed"):
            inferred.append(name)
        params[name] = number(entry["value"], params)
    if plan["mode"] == "dimensioned":
        require(
            params
            and not inferred
            and not plan["assumptions"]
            and not plan.get("unknowns")
            and not plan["source"].get("pixel_fit"),
            "尺寸存在假设、像素拟合或待定项，先按 reference 建模",
        )

    def n(value):
        return number(value, params)

    checks = plan.get("checks", {})
    fields(checks, "size volume" if "features" in plan else "size")
    expected = {}
    if "size" in checks:
        expected["size"] = vector(checks["size"], params)
        require(min(expected["size"]) > 0, "预期尺寸应为正")
    if "volume" in checks:
        expected["volume"] = n(checks["volume"])
    job = dict(name=plan["name"], mode=plan["mode"], params=params, inferred=inferred, checks=expected)
    src = plan["source"]
    if "direction" in src:
        direction = vector(src["direction"], params)
        require(math.hypot(*direction) > 1e-6, "参考相机方向不能为零")
        job["direction"] = direction
    if "lens_mm" in src:
        lens = n(src["lens_mm"])
        require("direction" in src and 8 <= lens <= 300, "透视参考相机需 direction 和 8 至 300 mm 焦距")
        job["lens_mm"] = lens
    if "features" in plan:
        job["features"] = compile_features(plan["features"], params)
        job.update(finish(plan, params))
    else:
        require("material" not in plan and "bevel" not in plan, "多物体请将 material 和 bevel 写在对应物体内")
        objects = plan["objects"]
        require(isinstance(objects, list) and 1 <= len(objects) <= 256, "需要 1 至 256 个物体")
        job["objects"] = [compile_object(obj, params) for obj in objects]
        names = {obj["name"].casefold() for obj in job["objects"]}
        require(len(names) == len(objects), "物体名不能重复")
    return job


def vector(values, params):
    require(isinstance(values, list) and len(values) == 3, "按 X Y Z 顺序填写三个数")
    return [number(v, params) for v in values]


def finish(obj, params):
    mat = obj.get("material", {})
    fields(mat, "color metallic roughness")
    color = mat.get("color", "#325E7B")
    require(re.fullmatch("#[0-9a-fA-F]{6}", color), "material.color 应为 #RRGGBB")
    metallic = number(mat.get("metallic", 0.1), params)
    roughness = number(mat.get("roughness", 0.38), params)
    bevel = number(obj.get("bevel", 0), params)
    require(0 <= metallic <= 1 and 0 <= roughness <= 1 and bevel >= 0, "材质参数限 0 到 1，倒角宽度非负")
    return dict(material=dict(color=color, metallic=metallic, roughness=roughness), bevel=bevel)


def compile_object(obj, params):
    kind = obj["type"]
    keys = {"box": "size", "cylinder": "d h", "ellipsoid": "size", "profile": "features"}
    require(kind in keys, f"不支持的物体类型 {kind}")
    fields(obj, "name type location rotation material bevel " + keys[kind], "name type " + keys[kind])
    name = obj["name"]
    require(
        re.fullmatch(r"[\w-]+", name) and len(name.encode("utf8")) <= 60, f"物体名限 60 字节且不含空格 {name}"
    )
    part = dict(
        name=name,
        type=kind,
        location=vector(obj.get("location", [0, 0, 0]), params),
        rotation=vector(obj.get("rotation", [0, 0, 0]), params),
        **finish(obj, params),
    )
    if kind == "profile":
        part["features"] = compile_features(obj["features"], params)
    else:
        if kind == "cylinder":
            d = number(obj["d"], params)
            size = [d, d, number(obj["h"], params)]
        else:
            size = vector(obj["size"], params)
        require(min(size) > 0.001, f"{name} 的尺寸太小")
        part["size_mm"] = size
        if kind == "ellipsoid":
            require(part["bevel"] == 0, "椭球不使用倒角")
    return part


def compile_features(raw, params):
    def n(value):
        return number(value, params)

    features = []
    require(isinstance(raw, list) and 1 <= len(raw) <= 64, "需要 1 至 64 个特征")
    for index, f in enumerate(raw):
        turn = f.get("op") == "revolve"
        if turn:
            fields(f, "name op section", "name op section")
        else:
            fields(f, "name op depth z side profiles", "name op depth profiles")
        label = f["name"]
        require(
            re.fullmatch(r"[\w-]{1,50}", label)
            and label.casefold() not in [ff["name"].casefold() for ff in features],
            "特征名必须唯一，1 至 50 个汉字、字母、数字、连字符或下划线",
        )
        op = f["op"]
        if turn:
            require(len(raw) == 1, "回转截面模式只用一个 revolve 特征")
            profile = expand({"type": "poly", "points": f["section"]}, params)[0]
            require(min(y for x, y in profile["points"]) >= 0, "截面不可跨过 X 轴，第二坐标填非负半径")
            features.append(dict(name=label, op=op, profiles=[profile]))
            continue
        require(
            op in (("base",) if not index else ("boss", "cut")), "第一个特征须为 base，后续用 boss 或 cut"
        )
        through = f["depth"] == "through"
        require(not through or op == "cut", "仅切除能使用 through")
        depth = 0 if through else n(f["depth"])
        require(through or depth > 0.001, f"{label} 深度过小")
        if op == "cut":
            require(
                "z" not in f and f.get("side", "-") in ("+", "-") and not (through and "side" in f),
                "盲切从 z=0 开始，用 side 指定方向。贯穿不填 side",
            )
            lo, hi = (None, None) if through else ((0, depth) if f.get("side") == "+" else (-depth, 0))
        else:
            require("side" not in f, "凸台用 z 指定起点")
            lo = n(f.get("z", -depth if op == "base" else 0))
            hi = lo + depth
        require(isinstance(f["profiles"], list) and 1 <= len(f["profiles"]) <= 128, f"{label} 轮廓数无效")
        shapes = [s for item in f["profiles"] for s in expand(item, params)]
        require(
            len(shapes) <= 128 and (op != "base" or len(shapes) == 1),
            "单个基体只允许一个外轮廓，每步至多 128 个轮廓",
        )
        features.append(dict(name=label, op=op, depth=depth, lo=lo, hi=hi, profiles=shapes))
    require(sum(len(f["profiles"]) for f in features) <= 512, "轮廓过多，请分组或改用原生阵列")
    return features


def connected(layers):
    """Cross-section islands must join across a positive-area patch, not just a point."""
    parent = []

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    previous = []
    for layer in layers:
        current = []
        for g in getattr(layer, "geoms", [layer]):
            if g.area < 1e-9:
                continue
            i = len(parent)
            parent.append(i)
            for j, h in previous:
                if g.equals(h) or (g.intersects(h) and g.intersection(h).area > 1e-9):
                    parent[root(i)] = root(j)
            current.append((i, g))
        previous = current
    return len({root(i) for i in range(len(parent))}) == 1


def analyze_profile(job):
    """Integrate Boolean cross sections between every pair of axial limits."""
    fs = job["features"]
    if fs[0]["op"] == "revolve":
        section = outline(fs[0]["profiles"][0])
        x0, _, x1, r = section.bounds
        volume = math.tau * section.area * section.centroid.y
        size = [x1 - x0, 2 * r, 2 * r]
        if "size" in job["checks"]:
            require(
                all(math.isclose(a, b, abs_tol=0.005) for a, b in zip(size, job["checks"]["size"])),
                f"回转包络与预期不符 {size}",
            )
        if "volume" in job["checks"]:
            require(
                math.isclose(volume, job["checks"]["volume"], abs_tol=0.005, rel_tol=0.0005),
                "回转体积与预期不符",
            )
        job.update(size_mm=size, volumes_mm3=[volume])
        # Show material on both sides of the axis, including a bore when present.
        return [(section, 0, r), (affinity.scale(section, xfact=1, yfact=-1, origin=(0, 0)), 0, r)]
    limits = sorted({round(q, 9) for f in fs for q in (f["lo"], f["hi"]) if q is not None})
    intervals = list(zip(limits, limits[1:]))
    slabs = [Polygon() for _ in intervals]
    volumes = []
    for f in fs:
        geoms = [outline(s) for s in f["profiles"]]
        for i, g in enumerate(geoms):
            require(
                not any(g.intersects(prev) for prev in geoms[:i]),
                f"{f['name']} 同组轮廓重叠、相切或嵌套，分为独立特征",
            )
        mask = unary_union(geoms)
        cut = f["op"] == "cut"
        changed = [False] * len(geoms)
        for i, (lo, hi) in enumerate(intervals):
            if f["lo"] is not None and not (f["lo"] < (lo + hi) / 2 < f["hi"]):
                continue
            old = slabs[i]
            for j, g in enumerate(geoms):
                if not changed[j] and (g.intersection(old) if cut else g.difference(old)).area > 1e-7:
                    changed[j] = True
            slabs[i] = old.difference(mask) if cut else old.union(mask)
        require(all(changed), f"{f['name']} 有轮廓未改变实体，请检查位置、方向或深度")
        vol = sum(s.area * (b - a) for s, (a, b) in zip(slabs, intervals))
        require(vol > 1e-6, f"{f['name']} 切空了整个零件")
        require(connected(slabs), f"{f['name']} 后出现分离实体，请核对接合面、偏移或切除范围")
        volumes.append(vol)
    live = [(s, a, b) for s, (a, b) in zip(slabs, intervals) if s.area > 1e-8]
    proj = unary_union([s for s, a, b in live])
    x0, y0, x1, y1 = proj.bounds
    size = [x1 - x0, y1 - y0, live[-1][2] - live[0][1]]
    checks = job["checks"]
    if "size" in checks:
        require(
            all(math.isclose(a, b, abs_tol=0.005, rel_tol=0.0001) for a, b in zip(size, checks["size"])),
            f"尺寸自检不符，计算值 {size}，目标 {checks['size']}",
        )
    if "volume" in checks:
        require(
            math.isclose(vol, checks["volume"], abs_tol=0.005, rel_tol=0.0005), f"体积自检不符，计算值 {vol}"
        )
    job.update(size_mm=size, volumes_mm3=volumes)
    return live


def plot(live, path):
    """Orthographic plan, lighter surfaces are nearer the viewer."""
    bounds = unary_union([s for s, a, b in live]).bounds
    x0, y0, x1, y1 = bounds
    scale = min(1460 / (x1 - x0), 960 / (y1 - y0))
    w, h = int((x1 - x0) * scale) + 140, int((y1 - y0) * scale) + 140
    im = Image.new("RGB", (w, h), "#f5f7fa")

    def points(line):
        return [((x - x0) * scale + 70, (y1 - y) * scale + 70) for x, y in line.coords]

    for j, (geom, a, b) in enumerate(live):
        k = int(75 * (j + 1) / len(live))
        for poly in getattr(geom, "geoms", [geom]):
            if poly.geom_type != "Polygon":
                continue
            mask = Image.new("L", im.size)
            draw = ImageDraw.Draw(mask)
            draw.polygon(points(poly.exterior), fill=255)
            for ring in poly.interiors:
                draw.polygon(points(ring), fill=0)
            im.paste((42 + k, 91 + k, 127 + k), (0, 0, w, h), mask)
            for ring in [poly.exterior, *poly.interiors]:
                ImageDraw.Draw(im).line(points(ring), fill="#163347", width=3)
    im.save(path)


def analyze(job):
    if "objects" not in job:
        profile = analyze_profile(job)
        check_bevel(job)
        return profile
    # Show each part's projected envelope. Only Blender evaluates the modifier stack.
    from shapely.geometry import MultiPoint

    projections, bounds = [], []
    for part in job["objects"]:
        ax, ay, az = np.radians(part["rotation"])
        sx, sy, sz = np.sin([ax, ay, az])
        cx, cy, cz = np.cos([ax, ay, az])
        rot = (
            np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
            @ np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
            @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
        )
        kind = part["type"]
        if kind == "profile":
            part["checks"] = {}
            layers = analyze_profile(part)
            if part["features"][0]["op"] == "revolve":
                angles = np.linspace(0, math.tau, 256, endpoint=False)
                points = [
                    (x, r * math.cos(a), r * math.sin(a))
                    for x, r in layers[0][0].exterior.coords
                    for a in angles
                ]
            else:
                points = [
                    (x, y, z)
                    for geom, lo, hi in layers
                    for poly in getattr(geom, "geoms", [geom])
                    for x, y in poly.convex_hull.exterior.coords
                    for z in (lo, hi)
                ]
        else:
            x, y, z = np.array(part["size_mm"]) / 2
            if kind == "box":
                points = [(i * x, j * y, k * z) for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)]
                vol = 8 * x * y * z
            elif kind == "cylinder":
                points = [
                    (x * math.cos(a), y * math.sin(a), h)
                    for a in np.linspace(0, math.tau, 256, endpoint=False)
                    for h in (-z, z)
                ]
                vol = 2 * math.pi * x * y * z
            else:
                # Support points in the three world axes and in the front projection.
                a = np.linspace(0, math.tau, 128, endpoint=False)
                dirs = np.vstack((np.eye(3), -np.eye(3), np.column_stack((np.sin(a), 0 * a, np.cos(a)))))
                normals = (dirs @ rot) * [x, y, z]
                points = normals / np.linalg.norm(normals, axis=1)[:, None] * [x, y, z]
                vol = 4 * math.pi * x * y * z / 3
            part["volumes_mm3"] = [float(vol)]
        check_bevel(part)
        world = np.asarray(points) @ rot.T + part["location"]
        bounds.append((world.min(axis=0), world.max(axis=0)))
        projections.append((MultiPoint(world[:, [0, 2]]).convex_hull, 0, -part["location"][1]))
    size = np.min([lo for lo, hi in bounds], axis=0)
    job["size_mm"] = (np.max([hi for lo, hi in bounds], axis=0) - size).tolist()
    if "size" in job["checks"] and not any(p["bevel"] for p in job["objects"]):
        require(
            np.allclose(job["size_mm"], job["checks"]["size"], atol=0.03, rtol=0.001),
            f"场景包络与目标不符，计算值 {job['size_mm']}",
        )
    return sorted(projections, key=lambda item: item[2])


def check_bevel(part):
    require(2 * part["bevel"] < min(part["size_mm"]), f"{part['name']} 的倒角须小于最短边一半")


def prepare(plan, dest):
    job = compile_plan(plan)
    live = analyze(job)
    dest = fresh(dest)
    write_json(dest / "plan.json", plan)
    write_json(dest / "resolved.json", job)
    plot(live, dest / ("layout.png" if "objects" in job else "projection.png"))
    return job, dest


def recipe(job):
    """Pass only numeric mesh inputs to Blender, which need not have Shapely or OpenCV."""
    from copy import deepcopy
    from shapely.geometry.polygon import orient

    if "objects" in job:
        parts = deepcopy(job["objects"])
    else:
        # X/right, Y/up in the input becomes X/right, Z/up in Blender's front view.
        part = deepcopy(job)
        part.update(type="profile", location=[0, 0, 0], rotation=[90, 0, 0])
        parts = [part]
    for part in parts:
        for feat in part.get("features", []):
            if feat["op"] == "revolve":
                feat["section"] = feat.pop("profiles")[0]["points"]
            else:
                feat["loops"] = [
                    list(orient(outline(s, segments=48)).exterior.coords)[:-1] for s in feat.pop("profiles")
                ]
    return parts
