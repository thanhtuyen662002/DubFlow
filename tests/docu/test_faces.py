"""ADR-0063: the face scan that keeps presenter and interview stretches out of scenes that do not ask for a person."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from engine.dubflow.docu import faces, visual
from engine.dubflow.docu.project import load_spec, spec_path
import test_picture_flow


def _outputs(cells: dict[tuple[int, int], tuple[float, float, float, float, float]]) -> dict[str, np.ndarray]:
    """YuNet's 12 outputs, empty but for ``cells``: {(stride, index): (score, dx, dy, log w, log h)}."""
    found = {}
    for stride in faces.STRIDES:
        count = (faces.SIZE // stride) ** 2
        cls, obj, bbox = np.zeros((1, count, 1), np.float32), np.zeros((1, count, 1), np.float32), np.zeros((1, count, 4), np.float32)
        for (cell_stride, index), (score, dx, dy, log_w, log_h) in cells.items():
            if cell_stride == stride:
                cls[0, index, 0] = obj[0, index, 0] = score
                bbox[0, index] = (dx, dy, log_w, log_h)
        found.update({f"cls_{stride}": cls, f"obj_{stride}": obj, f"bbox_{stride}": bbox,
                      f"kps_{stride}": np.zeros((1, count, 10), np.float32)})
    return found


class _Session:
    """A stand-in for the onnxruntime session: one big face, and the blob it was given."""

    def __init__(self) -> None:
        self.blobs = []

    def get_outputs(self):
        return [type("Output", (), {"name": name})() for name in _outputs({})]

    def run(self, _names, feeds):
        self.blobs.append(feeds["input"])
        # A 160 px face centred at (320, 112) in the 640 px input: stride 32, row 3, column 10.
        return list(_outputs({(32, 3 * 20 + 10): (0.95, 0.0, 0.5, math.log(5.0), math.log(5.0))}).values())


class DecodeTests(unittest.TestCase):
    def test_boxes_come_from_the_cell_and_overlaps_keep_the_best(self):
        cells = {(32, 3 * 20 + 10): (0.95, 0.0, 0.5, math.log(5.0), math.log(5.0)),
                 (32, 3 * 20 + 11): (0.85, -0.1, 0.5, math.log(5.0), math.log(5.0)),  # the same face, one cell over
                 (8, 0): (0.5, 0.5, 0.5, 0.0, 0.0)}  # below the score
        found = faces.decode(_outputs(cells))
        self.assertEqual(len(found), 1)
        x, y, w, h, score = found[0]
        self.assertAlmostEqual(score, 0.95, places=5)
        self.assertEqual((round(x), round(y), round(w), round(h)), (240, 32, 160, 160))

    def test_the_detector_feeds_a_padded_bgr_frame(self):
        session = _Session()
        rgb = np.zeros((360, 640, 3), np.uint8)
        rgb[..., 0] = 200  # red
        found = faces.Detector(Path("model.onnx"), session=session).detect(rgb)
        self.assertEqual(len(found), 1)
        blob = session.blobs[0]
        self.assertEqual(blob.shape, (1, 3, 640, 640))
        self.assertEqual((float(blob[0, 2, 0, 0]), float(blob[0, 0, 0, 0])), (200.0, 0.0))  # red is the last channel
        self.assertEqual(float(blob[0, 2, 400, 0]), 0.0)  # padded below the frame
        with self.assertRaises(ValueError):
            faces.Detector(Path("model.onnx"), session=session).detect(np.zeros((720, 1280, 3), np.uint8))

    def test_ppm_headers(self):
        self.assertEqual(faces.read_ppm_header(io.BytesIO(b"P6\n640 360\n255\n")), (640, 360))
        self.assertIsNone(faces.read_ppm_header(io.BytesIO(b"")))
        with self.assertRaises(ValueError):
            faces.read_ppm_header(io.BytesIO(b"P5\n640 360\n255\n"))


class ScanTests(unittest.TestCase):
    def test_a_lasting_big_face_is_a_person_a_passing_or_small_one_is_not(self):
        samples = [[t, 1, 0.38, 0.93, 0.4] for t in (10.0, 11.0, 12.0, 13.0)]  # an interview, 4 s
        samples += [[20.0, 1, 0.40, 0.95, 0.5]]  # one second: a face passing the camera
        samples += [[t, 6, 0.06, 0.9, 0.5] for t in (30.0, 31.0, 32.0)]  # workers across a site
        self.assertEqual(faces.person_spans({"samples": samples}), [(9.5, 13.5)])
        self.assertEqual(faces.person_spans(None), [])

    def test_the_scan_is_cached_and_loads_the_model_only_on_a_miss(self):
        with TemporaryDirectory() as temp:
            video = Path(temp) / "source.mp4"
            video.write_bytes(b"video")
            cache = Path(temp) / "face_scan.json"
            loads = []

            def detector():
                loads.append(1)
                return faces.Detector(Path("model.onnx"), session=_Session())

            def frame_source(_ffmpeg, _video, fps):
                self.assertEqual(fps, faces.FACE_FPS)
                for _ in range(3):
                    yield np.zeros((360, 640, 3), np.uint8)
            scanner = faces.facer(Path("ffmpeg"), detector)
            first = faces.scan(video, ffmpeg=Path("ffmpeg"), cache=cache, identity=faces.identity_of(video), detector=detector,
                               frame_source=frame_source)
            self.assertEqual((first["frames"], first["analysed"], len(first["samples"])), (3, [640, 360], 3))
            self.assertEqual(first["samples"][0][:3], [0.0, 1, round(160 / 360, 3)])
            again = scanner(video, 3.0, cache, lambda: False)
            self.assertEqual(again, json.loads(cache.read_text(encoding="utf-8")))
            self.assertEqual(len(loads), 1)
            self.assertEqual(faces.person_spans(again), [(0.0, 2.5)])


class PeopleInThePlanTests(unittest.TestCase):
    def _runner(self, argv, cwd, cancelled):
        (cwd / "scdet.txt").write_text("lavfi.scd.time=4\nlavfi.scd.time=9\nlavfi.scd.time=13\n", encoding="utf-8")

    def test_faces_mark_people_unless_the_hand_marks_say_otherwise(self):
        with TemporaryDirectory() as temp:
            run, _checked = test_picture_flow.PlanWiringTests._project(None, Path(temp))
            calls = []

            def facer(video, duration, cache, cancelled):
                calls.append(cache.name)
                return {"samples": [[float(t), 1, 0.4, 0.95, 0.5] for t in range(0, 4)]}
            visual.set_subject(run, "src_02", people=[])  # src_02 shows nobody, whatever the scan says
            spec = load_spec(spec_path(run))
            done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=self._runner,
                              facer=facer)
            self.assertEqual(done["state"], "COMPLETED", done)
            self.assertEqual(calls, [visual.FACE_SCAN])
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            by_id = {source["id"]: source for source in plan["sources"]}
            self.assertEqual(by_id["src_01"]["people"], [[0.0, 3.5]])
            self.assertNotIn("people", by_id["src_02"])
            self.assertEqual(plan["subjects"]["people"], {"src_01": {"from": "faces", "spans": 1, "seconds": 3.5},
                                                          "src_02": {"from": "hand", "spans": 0, "seconds": 0.0}})

    def test_a_failed_face_scan_warns_and_never_stops_the_plan(self):
        with TemporaryDirectory() as temp:
            run, _checked = test_picture_flow.PlanWiringTests._project(None, Path(temp))

            def broken(video, duration, cache, cancelled):
                raise OSError("offline")
            spec = load_spec(spec_path(run))
            done = visual.run(run, spec, ffmpeg=Path("ffmpeg"), scanner=None, ocr_identity=None, ffmpeg_runner=self._runner,
                              facer=broken)
            self.assertEqual(done["state"], "COMPLETED", done)
            plan = json.loads((run / visual.PLAN).read_text(encoding="utf-8"))
            self.assertTrue(any("src_01, src_02" in warning and "set_source_subject" in warning for warning in plan["warnings"]),
                            plan["warnings"])


if __name__ == "__main__":
    unittest.main()
