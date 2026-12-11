"""The optional OpenVINO pack for the documentary tools' frame models (ADR-0077), with a fixture wheel and a fake C
library: no OpenVINO, GPU or network needed."""
import contextlib
import ctypes
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

from engine.dubflow.accelerator import nvidia, openvino
from engine.dubflow.models import ModelBootstrapError

REPO = Path(__file__).resolve().parents[2]


class FakeFunction:
    """A ctypes function stand-in: takes restype/argtypes, calls ``body``."""

    def __init__(self, body):
        self.body, self.restype, self.argtypes = body, None, None

    def __call__(self, *args):
        return self.body(*args)


class FakeC:
    """The few C API calls ``activate`` makes: the version of the loaded build."""

    def __init__(self, build=b"2026.5.1-23908-ab249a03430-releases/2026/5.1"):
        self.build = build
        self.loaded = []

    def __getattr__(self, name):
        if name == "ov_get_openvino_version":
            def version(ref):
                ref._obj.build = self.build
                return 0
            return FakeFunction(version)
        return FakeFunction(lambda *args: 0)


class Fixture:
    MEMBERS = {"openvino/libs/tbb12.dll": b"tbb", "openvino/libs/openvino.dll": b"core", "openvino/libs/openvino_c.dll": b"c api",
               "openvino/libs/openvino_intel_gpu_plugin.dll": b"gpu plugin", "openvino/libs/openvino_python.pyd": b"never",
               "openvino.dist-info/licenses/LICENSE": b"apache"}

    def __init__(self, root: Path, build=b"2026.5.1-23908-x"):
        self.app_root, self.model_root = root / "app", root / "models"
        path = root / "build.whl"
        with zipfile.ZipFile(path, "w") as archive:
            for member, data in self.MEMBERS.items():
                archive.writestr(member, data)
        self.wheel_bytes = path.read_bytes()

        def entry(name, member):
            data = self.MEMBERS[member]
            return {"name": name, "artifact": "ov-wheel", "member": member, "sha256": hashlib.sha256(data).hexdigest(),
                    "size_bytes": len(data)}

        self.document = {
            "schema_version": 1, "profile_id": "fixture-openvino", "pack_dir": "accelerators/openvino-v1",
            "requires": {"platform": "windows-x64", "openvino": openvino.RUNTIME_VERSION},
            "artifacts": [{"id": "ov-wheel", "path": "accelerators/openvino-v1/wheels/ov.whl",
                           "url": "https://files.pythonhosted.org/ov.whl",
                           "sha256": hashlib.sha256(self.wheel_bytes).hexdigest(), "size_bytes": len(self.wheel_bytes)}],
            "preload": ["tbb12.dll", "openvino.dll", "openvino_c.dll"],
            "libraries": [entry(name, "openvino/libs/" + name) for name in
                          ("tbb12.dll", "openvino.dll", "openvino_c.dll", "openvino_intel_gpu_plugin.dll")],
            "notices": [entry("LICENSE-openvino.txt", "openvino.dist-info/licenses/LICENSE")],
        }
        self.write()
        self.fake = FakeC(build)
        self.place_wheel()

    def write(self):
        manifest = self.app_root / openvino.PROFILE_PATH
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(json.dumps(self.document), encoding="utf-8")

    @property
    def bin_dir(self) -> Path:
        return self.model_root / "accelerators/openvino-v1/bin"

    def place_wheel(self, *_args, **_kwargs):
        wheel = self.model_root / "accelerators/openvino-v1/wheels/ov.whl"
        wheel.parent.mkdir(parents=True, exist_ok=True)
        wheel.write_bytes(self.wheel_bytes)

    def load(self, path):
        self.fake.loaded.append(Path(path).name)
        return self.fake


class OpenVinoPackTests(unittest.TestCase):
    def setUp(self):
        openvino._STATE.clear()
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(openvino._STATE.clear)
        self.addCleanup(self.release)

    @staticmethod
    def release():
        """Close the verified files the pack holds for the process's life (so the fixture folder can go)."""
        while openvino._HELD:
            item = openvino._HELD.pop()
            if isinstance(item, contextlib.ExitStack):
                item.close()

    def test_shipped_manifest_pins_the_libraries_from_intels_wheel(self):
        pack, preload = openvino.load_pack(REPO)
        self.assertEqual([item.name for item in pack.libraries], [
            "tbb12.dll", "tbbmalloc.dll", "tbbbind_2_5.dll", "openvino.dll", "openvino_c.dll",
            "openvino_onnx_frontend.dll", "openvino_intel_cpu_plugin.dll", "openvino_intel_gpu_plugin.dll"])
        self.assertEqual(preload, ("tbb12.dll", "tbbmalloc.dll", "openvino.dll", "openvino_c.dll"))
        (artifact,) = pack.artifacts
        self.assertTrue(artifact.url.startswith("https://files.pythonhosted.org/packages/"))
        self.assertTrue(artifact.url.endswith("/" + artifact.relative_path.rsplit("/", 1)[1]))
        self.assertIn(openvino.RUNTIME_VERSION, artifact.relative_path)
        self.assertTrue(all(item.member == "openvino/libs/" + item.name for item in pack.libraries))
        self.assertEqual(len(pack.notices), 4)
        self.assertTrue((REPO / "docs/licenses/openvino.md").is_file())

    def test_a_pack_for_another_build_or_with_unknown_preloads_is_refused(self):
        directory = self.temp.name
        fixture = Fixture(Path(directory))
        fixture.document["requires"]["openvino"] = "2025.1.0"
        fixture.write()
        with self.assertRaises(ModelBootstrapError):
            openvino.load_pack(fixture.app_root)
        fixture.document["requires"]["openvino"] = openvino.RUNTIME_VERSION
        fixture.document["preload"] = ["tbb12.dll", "openvino_python.pyd"]
        fixture.write()
        with self.assertRaises(ModelBootstrapError):
            openvino.load_pack(fixture.app_root)

    def test_extracts_the_pinned_libraries_verifies_and_preloads_them_in_order(self):
        directory = self.temp.name
        fixture = Fixture(Path(directory))
        library = openvino.library(fixture.app_root, fixture.model_root, load=fixture.load)
        self.assertEqual(sorted(path.name for path in fixture.bin_dir.iterdir()),
                         ["openvino.dll", "openvino_c.dll", "openvino_intel_gpu_plugin.dll", "tbb12.dll"])
        self.assertFalse((fixture.model_root / "accelerators/openvino-v1/wheels/ov.whl").exists())
        # preloaded in order; the GPU plugin is left for OpenVINO to load (verified and held open)
        self.assertEqual(fixture.fake.loaded, ["tbb12.dll", "openvino.dll", "openvino_c.dll", "openvino_c.dll"])
        self.assertTrue(library.version().startswith(openvino.RUNTIME_VERSION))
        self.assertEqual(openvino.cache_dir(), (fixture.model_root / "accelerators/openvino-v1/cache").absolute())
        with patch.object(openvino.nvidia, "ensure_pack", side_effect=AssertionError("loaded once per process")):
            self.assertIs(openvino.library(fixture.app_root, fixture.model_root, load=fixture.load), library)

    def test_a_tampered_library_is_restored_before_it_loads(self):
        directory = self.temp.name
        fixture = Fixture(Path(directory))
        nvidia.ensure_pack(openvino.load_pack(fixture.app_root)[0], fixture.model_root)
        (fixture.bin_dir / "openvino.dll").write_bytes(b"CORE")  # same size: only the load boundary sees it
        with patch.object(nvidia, "ensure_model_profile", side_effect=fixture.place_wheel) as download:
            openvino.library(fixture.app_root, fixture.model_root, load=fixture.load)
        download.assert_called_once()
        self.assertEqual((fixture.bin_dir / "openvino.dll").read_bytes(), b"core")
        # nothing was loaded before the repair: one preload pass, then the C API
        self.assertEqual(fixture.fake.loaded, ["tbb12.dll", "openvino.dll", "openvino_c.dll", "openvino_c.dll"])

    def test_another_build_is_not_used_and_the_reason_is_kept(self):
        directory = self.temp.name
        fixture = Fixture(Path(directory), build=b"2025.4.0-1-x")
        fixture.fake.build = b"2025.4.0-1-x"
        with self.assertRaisesRegex(nvidia.AcceleratorUnavailable, "not the pinned"):
            openvino.library(fixture.app_root, fixture.model_root, load=fixture.load)
        with patch.object(openvino.nvidia, "ensure_pack", side_effect=AssertionError("not retried")):
            with self.assertRaisesRegex(nvidia.AcceleratorUnavailable, "not the pinned"):
                openvino.library(fixture.app_root, fixture.model_root, load=fixture.load)

    def test_no_download_off_64_bit_windows(self):
        directory = self.temp.name
        fixture = Fixture(Path(directory))
        with patch.object(openvino, "sys", SimpleNamespace(platform="linux")), \
                patch.object(nvidia, "ensure_model_profile", side_effect=AssertionError("no download")):
            with self.assertRaises(nvidia.AcceleratorUnavailable) as raised:
                openvino.library(fixture.app_root, fixture.model_root)
        self.assertTrue(raised.exception.silent)

    def test_an_unreachable_download_is_a_reason_not_a_crash(self):
        directory = self.temp.name
        fixture = Fixture(Path(directory))
        (fixture.model_root / "accelerators/openvino-v1/wheels/ov.whl").unlink()
        failure = ModelBootstrapError("MODEL_DOWNLOAD_FAILED", "offline")
        with patch.object(nvidia, "ensure_model_profile", side_effect=failure):
            with self.assertRaisesRegex(nvidia.AcceleratorUnavailable, "offline"):
                openvino.library(fixture.app_root, fixture.model_root, load=fixture.load)


class CApiTests(unittest.TestCase):
    def test_every_bound_function_is_declared(self):
        from engine.dubflow.ocr import openvino_c

        fake = FakeC()
        library = openvino_c.Library(Path("openvino_c.dll"), load=lambda _path: fake)
        self.assertIs(library.c, fake)
        self.assertTrue(library.version().startswith(openvino.RUNTIME_VERSION))
        self.assertEqual(openvino_c.F32, 4)  # ov_element_type_e of the pinned build
        self.assertEqual(ctypes.sizeof(openvino_c._Shape), 16)
        self.assertEqual(ctypes.sizeof(openvino_c._Property), 2 * ctypes.sizeof(ctypes.c_void_p))


if __name__ == "__main__":
    unittest.main()
