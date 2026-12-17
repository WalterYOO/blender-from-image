"""Regression tests for recognition, editable scenes, and optional background builds."""

import math
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from plan import analyze, compile_plan, number, read_json, Image, prepare, recipe
from recognize import trace, np


class Tests(unittest.TestCase):
    def fixture(self, pixels, **opts):
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "输入.png"
            Image.fromarray(np.asarray(pixels, np.uint8)).save(img)
            cfg = dict(
                input=img,
                out=Path(tmp) / "out",
                name="Sample",
                width=None,
                span=None,
                quad=None,
                face_size=None,
                crop=None,
                thickness=None,
                snap=0,
                lines=False,
                threshold=None,
                min_area=40,
                tolerance=1.8,
                patterns=False,
                turn=False,
                bore=None,
            )
            cfg.update(opts)
            with redirect_stdout(StringIO()):
                trace(SimpleNamespace(**cfg))
            self.assertTrue((cfg["out"] / "overlay.png").is_file())
            return read_json(cfg["out"] / "plan.json"), read_json(cfg["out"] / "resolved.json")

    @staticmethod
    def plate():
        y, x = np.mgrid[-220:220, -340:340] / 5 + 0.1
        dx, dy = abs(x) - 52, abs(y) - 28
        rim = np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - 8
        bores = np.hypot(abs(x) - 45, abs(y) - 22) - 5
        slot = np.hypot(np.maximum(abs(x) - 18, 0), y) - 6
        return np.maximum.reduce([rim, -bores, -slot])

    def test_plate(self):
        raw, job = self.fixture(
            np.where(self.plate() <= 0, 38, 243), width=120, thickness=8, snap=0.5, patterns=True
        )
        self.assertEqual(job["size_mm"], [120, 72, 8])
        self.assertEqual(job["features"][0]["profiles"][0]["r"], 8)
        self.assertEqual(raw["features"][1]["profiles"][0]["pattern"]["kind"], "grid")
        self.assertEqual(len(job["features"][1]["profiles"]), 4)
        self.assertEqual(job["features"][2]["profiles"][0]["length"], 48)
        exact = (120 * 72 - (4 - math.pi) * 8**2 - 4 * math.pi * 5**2 - 36 * 12 - math.pi * 6**2) * 8
        self.assertAlmostEqual(job["volumes_mm3"][-1] / exact, 1, places=4)

    def test_lines_and_scale(self):
        _, job = self.fixture(
            np.where(abs(self.plate()) < 0.42, 0, 255), lines=True, span=[115, 110, 565, 110, 90], snap=0.5
        )
        self.assertEqual(job["size_mm"], [120, 72, 5])
        self.assertEqual(len(job["features"][1]["profiles"]), 4)

    def test_rectify(self):
        _, job = self.fixture(
            np.where(self.plate() <= 0, 38, 243),
            quad=[40, 40, 640, 40, 640, 400, 40, 400],
            face_size=[120, 72],
            snap=0.5,
        )
        self.assertEqual(job["size_mm"], [120, 72, 5])

    def test_no_scale(self):
        plan, job = self.fixture(np.where(self.plate() <= 0, 245, 0))
        self.assertEqual(set(job["inferred"]), {"Ref", "T"})
        self.assertEqual(job["mode"], "reference")
        plan["params"]["Ref"]["value"] = 120
        job = compile_plan(plan)
        analyze(job)
        self.assertAlmostEqual(job["size_mm"][0], 120, places=3)
        plan["mode"] = "dimensioned"
        with self.assertRaises(ValueError):
            compile_plan(plan)

    def test_ring(self):
        y, x = np.mgrid[-225:225, -250:250] / 4 + 0.125
        ring = (np.hypot(x, y) < 46) & (np.hypot(x, y) > 18)
        for a in np.arange(8) * math.pi / 4:
            ring &= np.hypot(x - 34 * np.cos(a), y - 34 * np.sin(a)) > 3.5
        _, job = self.fixture(np.where(ring, 245, 0), width=92, snap=0.5, patterns=True)
        self.assertEqual(job["params"]["HoleCount"], 8)
        self.assertEqual(job["params"]["PCD"], 68)
        self.assertEqual(len(job["features"][1]["profiles"]), 9)

    def test_turn(self):
        y, x = np.mgrid[-180:180, -280:280] / 5 + 0.1
        r = np.select([x < -30, x < -20, x < 20, x < 32], [15, 24, 18, 18 - (x - 20) / 2], 12)
        _, job = self.fixture(
            np.where((abs(y) <= r) & (abs(x) <= 50), 34, 251), turn=True, width=100, bore=10, snap=0.5
        )
        self.assertEqual(job["size_mm"], [100, 48, 48])
        self.assertAlmostEqual(job["volumes_mm3"][0], 81832.20544, places=4)

    def test_invalid_image(self):
        for img in [np.zeros((80, 80)), np.ones((80, 80)) * 255]:
            with self.assertRaises(ValueError):
                self.fixture(img)
        with self.assertRaises(ValueError):
            self.fixture(np.where(self.plate() <= 0, 0, 255), turn=True)

    def test_bad_plans(self):
        for value in ["=f(3)", "=a.b", "=9**10", float("nan"), True, "=unknown+1"]:
            with self.assertRaises(ValueError):
                number(value, {})
        raw = read_json(Path(__file__).resolve().parents[1] / "references" / "flange.json")
        job = compile_plan(raw)
        analyze(job)
        self.assertEqual(len(job["features"][-1]["profiles"]), 6)
        raw["features"][1]["z"] = 50
        with self.assertRaisesRegex(ValueError, "分离"):
            analyze(compile_plan(raw))
        raw["features"][1]["z"] = 0
        raw["params"]["PCD"]["value"] = 14
        with self.assertRaisesRegex(ValueError, "重叠"):
            analyze(compile_plan(raw))

    def test_scene(self):
        scene = read_json(EXAMPLES / "camera.json")
        job = compile_plan(scene)
        analyze(job)
        self.assertTrue(np.allclose(job["size_mm"], [120, 62, 77]))
        parts = recipe(job)
        self.assertEqual(len(parts), 8)
        self.assertEqual(parts[3]["rotation"], [0, 0, -90])
        self.assertEqual(parts[4]["features"][0]["section"][0], [7, 23])
        scene["objects"][0]["material"]["color"] = "blue"
        with self.assertRaises(ValueError):
            compile_plan(scene)

    def test_no_overwrite(self):
        raw = read_json(EXAMPLES / "flange.json")
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "模型"
            job, _ = prepare(raw, dest)
            self.assertEqual(recipe(job)[0]["rotation"], [90, 0, 0])
            with self.assertRaises(ValueError):
                prepare(raw, dest)
            self.assertEqual(read_json(dest / "plan.json"), raw)


EXAMPLES = Path(__file__).resolve().parents[1] / "references"


class BlenderTests(unittest.TestCase):
    def test_build(self):
        import json
        import struct
        from blender_image import build
        from summary import report

        with tempfile.TemporaryDirectory() as tmp:
            for sample, count in (("flange", 1), ("camera", 8)):
                with self.subTest(sample=sample):
                    raw = read_json(EXAMPLES / (sample + ".json"))
                    job, dest = prepare(raw, Path(tmp) / ("测试 " + sample))
                    build(job, dest, ["glb", "stl", "obj"], 160)
                    ev = read_json(dest / "evidence.json")
                    self.assertEqual(ev["reopen_check"], "pass")
                    parts = ev["reopened"]["objects"]
                    self.assertEqual(len(parts), count)
                    self.assertTrue(all(p["non_manifold_edges"] == 0 for p in parts))
                    if sample == "flange":
                        self.assertEqual(parts[0]["modifiers"], ["BOOLEAN"] * 3)
                        self.assertTrue(np.allclose(ev["reopened"]["size_mm"], [100, 20, 100], atol=0.02))
                    else:
                        self.assertIn("BEVEL", parts[0]["modifiers"])
                        self.assertTrue((dest / "reference.png").is_file())
                    stl = (dest / (raw["name"] + ".stl")).read_bytes()
                    (triangles,) = struct.unpack_from("<I", stl, 80)
                    self.assertEqual(len(stl), 84 + 50 * triangles)
                    self.assertEqual(triangles, sum(p["triangles"] for p in parts))
                    points = np.array(
                        [values[3:12] for values in struct.iter_unpack("<12fH", stl[84:])]
                    ).reshape(-1, 3)
                    self.assertTrue(np.allclose(np.ptp(points, axis=0), ev["reopened"]["size_mm"], atol=0.02))
                    obj = (dest / (raw["name"] + ".obj")).read_text(encoding="utf8")
                    vertices = np.array(
                        [line.split()[1:4] for line in obj.splitlines() if line.startswith("v ")], float
                    )
                    self.assertTrue(
                        np.allclose(vertices.min(axis=0) * 1000, ev["reopened"]["min_mm"], atol=0.002)
                    )
                    self.assertTrue(
                        np.allclose(vertices.max(axis=0) * 1000, ev["reopened"]["max_mm"], atol=0.002)
                    )
                    glb = (dest / (raw["name"] + ".glb")).read_bytes()
                    self.assertEqual(glb[:4], b"glTF")
                    (size,) = struct.unpack_from("<I", glb, 12)
                    gltf = json.loads(glb[20 : 20 + size])
                    self.assertEqual(len(gltf["meshes"]), count)
                    self.assertTrue((dest / (raw["name"] + ".mtl")).is_file())
                    if count == 1:
                        (dest / "front.png").write_bytes(b"changed")
                        with self.assertRaisesRegex(ValueError, "文件已变化"):
                            report(dest, "仅验证校验和")
                    else:
                        report(dest, "自动回归测试，未进行人工目检")
                        with self.assertRaises(ValueError):
                            report(dest, "拒绝重复写入")


def run(native=False):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Tests)
    if native:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(BlenderTests))
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    run()
