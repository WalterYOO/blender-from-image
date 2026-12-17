"""Blender-only backend. Coordinates in plans are mm; the .blend uses meters and Z up."""

import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

MM = 0.001
STEPS = 192
VIEWS = {"isometric": (1, -1, 1), "front": (0, -1, 0), "top": (0, 0, 1), "right": (1, 0, 0)}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def collection(name):
    group = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(group)
    return group


def link(group, name, data):
    obj = bpy.data.objects.new(name, data)
    group.objects.link(obj)
    return obj


def mesh_data(name, verts, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x * MM, y * MM, z * MM) for x, y, z in verts], [], faces)
    mesh.update()
    require(not mesh.validate(), f"{name} 含无效网格元素")
    return mesh


def extrude(name, loops, lo, hi):
    """One closed shell per disjoint counterclockwise loop."""
    verts, faces = [], []
    for loop in loops:
        a, n = len(verts), len(loop)
        verts.extend((x, y, z) for z in (lo, hi) for x, y in loop)
        faces.extend((tuple(reversed(range(a, a + n))), tuple(range(a + n, a + 2 * n))))
        for k in range(n):
            i, j = a + k, a + (k + 1) % n
            faces.append((i, j, j + n, i + n))
    return mesh_data(name, verts, faces)


def revolve(name, section):
    """Clockwise (axial position, radius) loop. Weld each pole to a single vertex."""
    area = sum(x * v - u * y for (x, y), (u, v) in zip(section, section[1:] + section[:1]))
    verts, faces, rings = [], [], []
    for x, r in reversed(section) if area > 0 else section:
        start = len(verts)
        if r == 0:
            verts.append((x, 0, 0))
            rings.append([start] * STEPS)
        else:
            for k in range(STEPS):
                angle = math.tau * k / STEPS
                verts.append((x, r * math.cos(angle), r * math.sin(angle)))
            rings.append(list(range(start, start + STEPS)))
    for a, b in zip(rings, rings[1:] + rings[:1]):
        for i in range(STEPS):
            j = (i + 1) % STEPS
            face = tuple(dict.fromkeys((a[i], a[j], b[j], b[i])))
            if len(face) >= 3:
                faces.append(face)
    mesh = mesh_data(name, verts, faces)
    for poly in mesh.polygons:
        poly.use_smooth = abs(poly.normal.x) < 0.9999
    return mesh


def base_mesh(part):
    name = part["name"]
    kind = part["type"]
    if kind == "profile":
        first = part["features"][0]
        if first["op"] == "revolve":
            return revolve(name, first["section"])
        return extrude(name, first["loops"], first["lo"], first["hi"])
    x, y, z = (q / 2 for q in part["size_mm"])
    if kind == "ellipsoid":
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=STEPS, v_segments=96, radius=1)
        bm.transform(Matrix.Diagonal((x * MM, y * MM, z * MM, 1.0)))
        bm.to_mesh(mesh)
        bm.free()
        for poly in mesh.polygons:
            poly.use_smooth = True
        return mesh
    if kind == "box":
        loop = [(-x, -y), (x, -y), (x, y), (-x, y)]
    else:
        loop = [
            (x * math.cos(i * math.tau / STEPS), y * math.sin(i * math.tau / STEPS)) for i in range(STEPS)
        ]
    mesh = extrude(name, [loop], -z, z)
    if kind == "cylinder":
        for poly in mesh.polygons:
            poly.use_smooth = abs(poly.normal.z) < 0.1
    return mesh


def make_material(name, values):
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    shader = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")

    def linear(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    rgb = [linear(b / 255) for b in bytes.fromhex(values["color"][1:])]
    mat.diffuse_color = (*rgb, 1.0)
    shader.inputs["Base Color"].default_value = mat.diffuse_color
    shader.inputs["Metallic"].default_value = mat.metallic = values["metallic"]
    shader.inputs["Roughness"].default_value = mat.roughness = values["roughness"]
    return mat


def make_part(part, model, tools):
    obj = link(model, part["name"], base_mesh(part))
    obj["part_name"] = part["name"]
    obj.data.materials.append(make_material(obj.name, part["material"]))
    features = part.get("features", [])
    # Use the base's local coordinates for all tools. Parenting keeps edits coherent.
    if len(features) > 1:
        low = min(f["lo"] for f in features if f["lo"] is not None)
        high = max(f["hi"] for f in features if f["hi"] is not None)
        margin = max(1.0, (high - low) * 0.05)
        for feat in features[1:]:
            lo, hi = feat["lo"], feat["hi"]
            if lo is None:
                lo, hi = low - margin, high + margin
            name = feat["name"]
            tool = link(tools, "Tool_" + name, extrude(name, feat["loops"], lo, hi))
            tool.parent = obj
            tool.display_type = "WIRE"
            tool.hide_render = True
            tool.hide_set(True)
            mod = obj.modifiers.new(name, "BOOLEAN")
            mod.object = tool
            mod.operation = "DIFFERENCE" if feat["op"] == "cut" else "UNION"
            mod.solver = "EXACT"
    obj.location = Vector(part["location"]) * MM
    obj.rotation_euler = tuple(math.radians(v) for v in part["rotation"])
    return obj


def measure(obj, graph):
    evaluated = obj.evaluated_get(graph)
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        require(len(bm.faces) > 0, f"{obj.name} 为空")
        bad = sum(not e.is_manifold or not e.is_contiguous for e in bm.edges)
        require(
            bad == 0 and all(v.is_manifold for v in bm.verts), f"{obj.name} 非流形或法线不一致，异常边 {bad}"
        )
        volume = bm.calc_volume(signed=True) / MM**3
        require(math.isfinite(volume) and volume > 0, f"{obj.name} 体积或法线错误")
        local = [v.co for v in mesh.vertices]
        world = [evaluated.matrix_world @ v for v in local]
        xyz = list(zip(*local))
        return dict(
            name=obj["part_name"],
            vertices=len(local),
            faces=len(bm.faces),
            triangles=len(mesh.loop_triangles),
            non_manifold_edges=bad,
            size_mm=[(max(col) - min(col)) / MM for col in xyz],
            volume_mm3=volume,
            min_mm=[min(col) / MM for col in zip(*world)],
            max_mm=[max(col) / MM for col in zip(*world)],
            modifiers=[m.type for m in obj.modifiers],
        )
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def snapshot():
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    parts = [measure(obj, graph) for obj in bpy.data.collections["Model"].objects]
    low = [min(o["min_mm"][k] for o in parts) for k in range(3)]
    high = [max(o["max_mm"][k] for o in parts) for k in range(3)]
    return dict(
        objects=parts,
        min_mm=low,
        max_mm=high,
        size_mm=[b - a for a, b in zip(low, high)],
        volume_mm3=sum(p["volume_mm3"] for p in parts),
    )


def compare_size(actual, expected, name):
    require(
        all(math.isclose(a, b, rel_tol=0.001, abs_tol=0.02) for a, b in zip(actual, expected)),
        f"{name} 尺寸不符，实测 {actual} mm，预期 {expected} mm",
    )


def verify_base(snapshot_data, parts):
    require(len(snapshot_data["objects"]) == len(parts), "物体数量变化")
    for actual, part in zip(snapshot_data["objects"], parts):
        compare_size(actual["size_mm"], part["size_mm"], part["name"])
        expected = part["volumes_mm3"][-1]
        require(
            math.isclose(actual["volume_mm3"], expected, abs_tol=0.001, rel_tol=0.0015),
            f"{part['name']} 体积不符，实测 {actual['volume_mm3']:.5f} mm³，预期 {expected:.5f} mm³",
        )


def verify_reopen(before, after):
    require(len(before["objects"]) == len(after["objects"]), "重开后物体数量变化")
    for a, b in zip(before["objects"], after["objects"]):
        require(
            all(a[k] == b[k] for k in ("name", "vertices", "faces", "modifiers")), "重开后对象或修改器变化"
        )
        for key in ("min_mm", "max_mm", "size_mm"):
            compare_size(a[key], b[key], a["name"])
        require(
            math.isclose(a["volume_mm3"], b["volume_mm3"], rel_tol=1e-5, abs_tol=1e-5),
            f"{a['name']} 重开后体积变化",
        )


def frame(camera, bounds, direction, lens=None):
    """Fit the actual world bounding box, including perspective foreshortening."""
    low, high = (Vector(bounds[k]) * MM for k in ("min_mm", "max_mm"))
    center = (low + high) / 2
    span = (high - low).length
    back = Vector(direction).normalized()
    right = Vector((0, 0, 1)).cross(back)
    if right.length < 1e-6:
        right = Vector((1, 0, 0))
    right.normalize()
    up = back.cross(right)
    rotation = Matrix((right, up, back))
    camera.rotation_euler = rotation.transposed().to_euler()
    corners = [
        rotation @ (Vector((x, y, z)) - center)
        for x in (low.x, high.x)
        for y in (low.y, high.y)
        for z in (low.z, high.z)
    ]
    data = camera.data
    if lens:
        data.type = "PERSP"
        data.lens = lens
        data.sensor_width = 36
        distance = max(v.z + 2.24 * max(abs(v.x), abs(v.y)) * lens / 36 for v in corners)
    else:
        data.type = "ORTHO"
        data.ortho_scale = 2.24 * max(max(abs(v.x), abs(v.y)) for v in corners)
        distance = span * 2
    camera.location = center + back * distance
    data.clip_start, data.clip_end = max(0.000001, span * 0.0001), distance + span * 2


def studio(bounds, resolution):
    scene = bpy.context.scene
    group = collection("Studio")
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    render = scene.render
    render.resolution_x = render.resolution_y = resolution
    render.resolution_percentage = 100
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGB"
    render.film_transparent = False
    scene.world = bpy.data.worlds.new("Studio")
    if scene.world.node_tree is None:
        scene.world.use_nodes = True
    background = next(n for n in scene.world.node_tree.nodes if n.type == "BACKGROUND")
    background.inputs["Color"].default_value = (0.74, 0.81, 0.9, 1)
    background.inputs["Strength"].default_value = 0.85
    low, high = (Vector(bounds[k]) * MM for k in ("min_mm", "max_mm"))
    center, span = (high + low) / 2, (high - low).length
    for name, offset, power, width in [
        ("Key", (-1, -1.4, 1.8), 66, 1.3),
        ("Fill", (1.6, -0.8, 0.7), 28, 1.6),
        ("Rim", (0.4, 1.4, 1.6), 62, 1.1),
    ]:
        data = bpy.data.lights.new(name, type="AREA")
        data.energy = power * span**2
        data.shape = "DISK"
        data.size = width * span
        light = link(group, name, data)
        light.location = center + Vector(offset) * span
        light.rotation_euler = (center - light.location).to_track_quat("-Z", "Y").to_euler()
        light.hide_set(True)
    scene.camera = link(group, "Preview", bpy.data.cameras.new("Preview"))
    frame(scene.camera, bounds, VIEWS["isometric"])
    scene.camera.hide_set(True)
    # Also frame the parts on first open in the interactive viewport.
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.clip_start = max(0.000001, span * 0.0005)
                space.clip_end = 100 * span
                space.region_3d.view_location = center
                space.region_3d.view_distance = 1.6 * span
                space.region_3d.view_rotation = scene.camera.rotation_euler.to_quaternion()
                space.shading.color_type = "MATERIAL"


def select_model():
    bpy.ops.object.select_all(action="DESELECT")
    group = bpy.data.collections["Model"]
    for obj in group.objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = group.objects[0]


def export_models(dest, name, formats):
    select_model()
    for kind in formats:
        path = str(dest / (name + "." + kind))
        if kind == "glb":
            result = bpy.ops.export_scene.gltf(
                filepath=path,
                export_format="GLB",
                use_selection=True,
                export_apply=True,
                export_cameras=False,
                export_lights=False,
            )
        elif kind == "obj":
            result = bpy.ops.wm.obj_export(
                filepath=path,
                export_selected_objects=True,
                apply_modifiers=True,
                forward_axis="Y",
                up_axis="Z",
            )
        elif kind == "stl":
            result = bpy.ops.wm.stl_export(
                filepath=path, export_selected_objects=True, apply_modifiers=True, global_scale=1000
            )
        else:
            raise ValueError(f"不支持的导出格式 {kind}")
        require("FINISHED" in result, f"导出失败 {kind}")


def main():
    require(bpy.app.background, "请通过 blender_image.py build 在独立后台进程运行")
    source = Path(sys.argv[sys.argv.index("--") + 1])
    request = json.loads(source.read_text(encoding="utf-8"))
    parts = request["parts"]
    dest = Path(request["dest"])
    job = json.loads((dest / "resolved.json").read_text(encoding="utf-8"))
    path = dest / (job["name"] + ".blend")
    require(not path.exists(), "目标模型已经存在")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1
    scene.unit_settings.length_unit = "MILLIMETERS"
    model = collection("Model")
    tools = collection("Boolean tools")
    objs = [make_part(p, model, tools) for p in parts]
    baseline = snapshot()
    verify_base(baseline, parts)
    for obj, part in zip(objs, parts):
        if part["bevel"]:
            mod = obj.modifiers.new("Edge radius", "BEVEL")
            mod.width = part["bevel"] * MM
            mod.segments = 4
            mod.limit_method = "ANGLE"
            mod.angle_limit = math.radians(25)
            mod.harden_normals = True
    before = snapshot()
    studio(before, request["resolution"])
    bpy.data.texts.new("plan.json").write((dest / "plan.json").read_text(encoding="utf-8"))
    select_model()
    require("FINISHED" in bpy.ops.wm.save_as_mainfile(filepath=str(path)), "场景保存失败")
    require("FINISHED" in bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False), "场景重开失败")
    after = snapshot()
    verify_reopen(before, after)
    if "objects" in job and "size" in job["checks"]:
        compare_size(after["size_mm"], job["checks"]["size"], "成品包络")
    export_models(dest, job["name"], request["exports"])
    scene = bpy.context.scene
    views = dict(VIEWS)
    if "direction" in job:
        views["reference"] = job["direction"]
    for view, direction in views.items():
        frame(scene.camera, after, direction, job.get("lens_mm") if view == "reference" else None)
        scene.render.filepath = str(dest / (view + ".png"))
        require("FINISHED" in bpy.ops.render.render(write_still=True), f"渲染失败 {view}")
    evidence = dict(
        blender=bpy.app.version_string,
        pre_bevel=baseline,
        reopened=after,
        reopen_check="pass",
        interference_check="skipped",
    )
    (source.parent / "measurements.json").write_text(json.dumps(evidence, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
