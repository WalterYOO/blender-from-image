# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26", "shapely>=2,<3", "Pillow>=10", "opencv-python-headless>=4,<6"]
# ///
"""Local image-to-Blender workflow. The Blender process only reads data and the bundled script."""

import argparse
import importlib.metadata
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def blender_binary():
    override = os.environ.get("BLENDER_BIN")
    if override:
        found = shutil.which(str(Path(override).expanduser()))
        if not found:
            raise FileNotFoundError(f"BLENDER_BIN 不可执行 {override}")
        return found
    binary = shutil.which("blender")
    if binary:
        return binary
    candidates = [
        Path("/Applications/Blender.app/Contents/MacOS/Blender"),
        Path.home() / "Applications/Blender.app/Contents/MacOS/Blender",
    ]
    if os.name == "nt":
        root = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation"
        candidates.extend(sorted(root.glob("Blender */blender.exe"), reverse=True))
    for path in candidates:
        if path.is_file():
            return str(path)
    raise FileNotFoundError("找不到 Blender 可执行文件，请设置 BLENDER_BIN。仍可执行 trace 和 check")


def doctor():
    print(sys.executable, sys.version.split()[0])
    missing = []
    for name in ("numpy", "shapely", "Pillow", "opencv-python-headless"):
        try:
            print(name, importlib.metadata.version(name))
        except importlib.metadata.PackageNotFoundError:
            if name.startswith("opencv") and importlib.util.find_spec("cv2"):
                print("cv2 available")
            else:
                missing.append(name)
    if missing:
        print("缺少", ", ".join(missing), "可用 uv run --python 3.12 运行此脚本")
    binary = blender_binary()
    info = subprocess.check_output([binary, "--version"], text=True)
    print(binary, next((s for s in info.splitlines() if s.startswith("Blender ")), info.splitlines()[0]))
    if missing:
        raise RuntimeError("Python 依赖未就绪")


def build(job, dest, exports, resolution):
    from plan import read_json, write_json, recipe, require, digest
    from PIL import Image

    require(128 <= resolution <= 4096, "渲染分辨率限 128 到 4096")
    with tempfile.TemporaryDirectory(prefix="blender-image-") as tmp:
        work = Path(tmp).resolve()
        data = work / "recipe.json"
        write_json(data, dict(parts=recipe(job), dest=str(dest), exports=exports, resolution=resolution))
        subprocess.run(
            [
                blender_binary(),
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                str(HERE / "native.py"),
                "--",
                str(data),
            ],
            check=True,
        )
        evidence = read_json(work / "measurements.json")
    views = ["isometric", "front", "top", "right"]
    if "direction" in job:
        views.append("reference")
    for view in views:
        with Image.open(dest / (view + ".png")) as image:
            require(image.size == (resolution, resolution), f"{view} 画幅不符")
            low, high = image.convert("L").getextrema()
            require(high - low >= 3, f"{view} 渲染近似空白，请检查相机与材质")
    files = []
    artifact_names = [job["name"] + "." + kind for kind in ["blend", *exports]]
    if "obj" in exports:
        artifact_names.append(job["name"] + ".mtl")
    for file in [*artifact_names, "plan.json", "resolved.json", *[v + ".png" for v in views]]:
        path = dest / file
        require(path.is_file() and path.stat().st_size > 0, f"{file} 未生成")
        files.append(dict(path=file, sha256=digest(path)))
    evidence.update(files=files, views=views, geometry_check="pass", visual_review="pending")
    write_json(dest / "evidence.json", evidence)
    print("已重开并核对", dest / artifact_names[0], "世界 XYZ mm", evidence["reopened"]["size_mm"])


def cli():
    parser = argparse.ArgumentParser(description="Blender 单图建模")
    items = parser.add_subparsers(dest="cmd", required=True)
    items.add_parser("doctor", help="检查环境，只读取 Blender 版本")
    tests = items.add_parser("selftest", help="识图、参数和几何回归检查")
    tests.add_argument("--native", action="store_true", help="同时在临时目录生成并复核 Blender 成品")
    report = items.add_parser("review", help="目检后写入核对记录和本地 HTML 报告")
    report.add_argument("input", type=Path, help="本轮 build 输出目录")
    report.add_argument("--note", required=True, help="实际目检结论与剩余问题")
    report.add_argument("--trace", type=Path, help="可选的同源 trace 目录")
    for cmd, title in [
        ("trace", "提取单平面轮廓"),
        ("check", "校验方案，不启动 Blender"),
        ("build", "构建、重开、渲染并检查 Blender 模型"),
    ]:
        p = items.add_parser(cmd, help=title)
        p.add_argument("input", type=Path, help="图像" if cmd == "trace" else "plan.json")
        p.add_argument("--out", required=True, type=Path, help="新目录或空目录")
        if cmd == "trace":
            p.add_argument("--name", default="ImagePart")
            scale = p.add_mutually_exclusive_group()
            scale.add_argument("--width", type=float, help="轮廓外接框水平总宽 mm")
            scale.add_argument("--span", nargs=5, type=float, metavar=("X1", "Y1", "X2", "Y2", "MM"))
            scale.add_argument(
                "--quad", nargs=8, type=float, help="已知矩形左上、右上、右下、左下四角像素坐标"
            )
            p.add_argument(
                "--face-size", nargs=2, type=float, metavar=("W", "H"), help="用于 --quad 的真实矩形尺寸 mm"
            )
            p.add_argument("--crop", nargs=4, type=int, metavar=("X", "Y", "W", "H"))
            p.add_argument("--thickness", type=float)
            p.add_argument("--patterns", action="store_true", help="尝试把同径圆孔归为同心均布组或四角孔组")
            p.add_argument("--turn", action="store_true", help="水平轴回转件的对称实心侧影")
            p.add_argument("--bore", type=float, help="回转件已知轴向通孔直径 mm")
            p.add_argument("--snap", type=float, default=0, help="像素拟合取整步长 mm")
            p.add_argument("--lines", action="store_true", help="分离的闭合线稿，默认实心剪影")
            p.add_argument("--threshold", type=int, help="指定灰度阈值，默认 Otsu")
            p.add_argument("--min-area", type=float, default=40, help="最小孔面积 px²")
            p.add_argument("--tolerance", type=float, default=1.8, help="轮廓容差 px")
        if cmd == "build":
            p.add_argument("--export", nargs="+", default=[], choices=["glb", "obj", "stl"])
            p.add_argument("--resolution", type=int, default=640, help="四视图正方形边长，单位 px")
    args = parser.parse_args()
    if args.cmd == "doctor":
        return doctor()
    if args.cmd == "selftest":
        from selftest import run

        return run(args.native)
    if args.cmd == "review":
        from summary import report

        return report(args.input, args.note, args.trace)
    if args.cmd == "trace":
        from recognize import trace

        return trace(args)
    from plan import read_json, prepare

    job, dest = prepare(read_json(args.input), args.out)
    print("计划尺寸 mm", *[round(v, 4) for v in job["size_mm"]], dest, flush=True)
    if args.cmd == "build":
        build(job, dest, list(dict.fromkeys(args.export)), args.resolution)


if __name__ == "__main__":
    try:
        cli()
    except Exception as exc:
        print(type(exc).__name__, str(exc), file=sys.stderr)
        sys.exit(1)
