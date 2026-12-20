"""ONNX Runtime as an optional shared runtime (owner's decision R19), chosen by measurement
(docs/research/onnx-runtime.md): YuNet runs on ONNX Runtime (faster, the same faces), open_nsfw stays on OpenCV
(no faster). Without onnxruntime - or when it cannot run a file - OpenCV runs everything as before.

The face model is the pinned YuNet in test_media/models; the content-check model is never needed (a fake network).
"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import onnx_runtime

ROOT = Path(__file__).resolve().parents[1]
YUNET = ROOT / "test_media" / "models" / "face_detection_yunet_2023mar.onnx"
PORTRAIT = ROOT / "test_media" / "photos" / "portrait.jpg"
HAVE_MEDIA = YUNET.is_file() and PORTRAIT.is_file()  # test_media is not in git: a bare checkout skips these.


def have_onnxruntime() -> bool:
    try:
        import onnxruntime  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def portrait_640():
    import cv2
    picture = cv2.imread(str(PORTRAIT))
    height = round(picture.shape[0] * 640 / picture.shape[1]) // 2 * 2
    return cv2.resize(picture, (640, height), interpolation=cv2.INTER_AREA)


class ChooserTests(unittest.TestCase):
    def setUp(self):
        onnx_runtime._STATE.clear()
        self.addCleanup(onnx_runtime._STATE.clear)

    def test_the_measured_table(self):
        self.assertEqual(onnx_runtime.USE, {"open_nsfw": "opencv", "yunet": "onnxruntime"})
        self.assertEqual(onnx_runtime.choice("open_nsfw"), "opencv", "Not faster: OpenCV keeps it")
        self.assertEqual(onnx_runtime.choice("something else"), "opencv")

    @unittest.skipUnless(HAVE_MEDIA, "needs test_media/models/face_detection_yunet_2023mar.onnx")
    def test_without_onnxruntime_opencv_runs_everything(self):
        import cv2
        with mock.patch.dict("sys.modules", {"onnxruntime": None}):  # "import onnxruntime" fails
            self.assertFalse(onnx_runtime.available())
            self.assertEqual(onnx_runtime.choice("yunet"), "opencv")
            detector = onnx_runtime.face_detector(YUNET, (640, 360), 0.6, 0.3, 5000)
            self.assertIsInstance(detector, cv2.FaceDetectorYN)
            net = onnx_runtime.load_net(YUNET, "yunet")
            self.assertIsInstance(net, cv2.dnn.Net)

    def test_the_owner_can_force_opencv(self):
        with mock.patch.dict(os.environ, {onnx_runtime.ENV: "opencv"}), \
                mock.patch.object(onnx_runtime, "available", side_effect=AssertionError("not asked")):
            self.assertEqual(onnx_runtime.choice("yunet"), "opencv")

    @unittest.skipUnless(HAVE_MEDIA, "needs test_media/models/face_detection_yunet_2023mar.onnx")
    def test_a_file_onnx_runtime_cannot_run_falls_back_to_opencv_once_in_the_log(self):
        import cv2
        with mock.patch.object(onnx_runtime, "available", return_value=True), \
                mock.patch.object(onnx_runtime, "session", side_effect=RuntimeError("bad file")), \
                self.assertLogs("cutroom", "INFO") as logged:
            first = onnx_runtime.face_detector(YUNET, (640, 360), 0.6, 0.3, 5000)
            second = onnx_runtime.face_detector(YUNET, (640, 360), 0.6, 0.3, 5000)
        self.assertIsInstance(first, cv2.FaceDetectorYN)
        self.assertIsInstance(second, cv2.FaceDetectorYN)
        self.assertEqual(len(logged.output), 1, logged.output)
        self.assertIn("ONNX Runtime could not run yunet (RuntimeError); OpenCV runs it.", logged.output[0])


class FakeOrt:
    """A stand-in onnxruntime module: which providers it has, and every session it was asked to open."""

    class ExecutionMode:
        ORT_SEQUENTIAL = "sequential"

    class SessionOptions:
        enable_mem_pattern = True
        execution_mode = "parallel"

    def __init__(self, providers, fail_on=()):
        self.providers, self.fail_on, self.opened = list(providers), set(fail_on), []
        fake = self

        class InferenceSession:
            def __init__(self, data, options, providers):
                first = providers[0][0] if isinstance(providers[0], tuple) else providers[0]
                fake.opened.append((providers, options))
                if first in fake.fail_on:
                    raise RuntimeError("D3D12 device removed")
                self.providers = providers

            def run(self, names, feed):
                return ["ran"]

            def get_providers(self):
                return [item[0] if isinstance(item, tuple) else item for item in self.providers]
        self.InferenceSession = InferenceSession

    def get_available_providers(self):
        return self.providers


class GraphicsCardTests(unittest.TestCase):
    """R42: models measured faster on the graphics card run there when allowed; the CPU otherwise."""

    def setUp(self):
        onnx_runtime._STATE.clear()
        self.addCleanup(onnx_runtime._STATE.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vocal = Path(folder.name) / "UVR-MDX-NET-Voc_FT.onnx"
        self.frame_model = Path(folder.name) / "gtcrn_simple.onnx"
        for path in (self.vocal, self.frame_model):
            path.write_bytes(b"model")

    def fake(self, providers=("DmlExecutionProvider", "CPUExecutionProvider"), fail_on=()):
        fake = FakeOrt(providers, fail_on)
        patcher = mock.patch.dict("sys.modules", {"onnxruntime": fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_a_process_starts_on_the_cpu_and_the_switch_and_environment_decide(self):
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.dict(onnx_runtime._DEVICE):
            os.environ.pop(onnx_runtime.DEVICE_ENV, None)
            self.assertFalse(onnx_runtime.gpu_allowed(), "Tests and golden checks keep the CPU's results")
            onnx_runtime.set_device("auto")
            self.assertTrue(onnx_runtime.gpu_allowed())
            os.environ[onnx_runtime.DEVICE_ENV] = "cpu"
            self.assertFalse(onnx_runtime.gpu_allowed(), "CUTROOM_AI_DEVICE=cpu wins")
            onnx_runtime.set_device("cpu")
            os.environ[onnx_runtime.DEVICE_ENV] = "gpu"
            self.assertTrue(onnx_runtime.gpu_allowed(), "CUTROOM_AI_DEVICE=gpu for the command line")
            with self.assertRaises(ValueError):
                onnx_runtime.set_device("turbo")

    def test_the_graphics_card_first_then_the_cpu_only_for_measured_models(self):
        fake = self.fake()
        with mock.patch.dict(os.environ, {onnx_runtime.DEVICE_ENV: "gpu"}):
            self.assertEqual(onnx_runtime.gpu_provider(), "DmlExecutionProvider")
            vocal = onnx_runtime.session(self.vocal)
            self.assertIsInstance(vocal, onnx_runtime.GpuSession)
            providers, options = fake.opened[-1]
            self.assertEqual(providers, [("DmlExecutionProvider", onnx_runtime.PROVIDER_OPTIONS["DmlExecutionProvider"]),
                                         "CPUExecutionProvider"])
            self.assertEqual(providers[0][1]["performance_preference"], "high_performance",
                             "The separate card, not the one inside the processor")
            self.assertEqual((options.enable_mem_pattern, options.execution_mode), (False, "sequential"))
            self.assertEqual(vocal.run(None, {}), ["ran"])
            self.assertEqual(vocal.get_providers()[0], "DmlExecutionProvider")
            frame = onnx_runtime.session(self.frame_model)
            self.assertEqual(fake.opened[-1][0], ["CPUExecutionProvider"], "Slower on the card: it stays on the CPU")
            self.assertNotIsInstance(frame, onnx_runtime.GpuSession)
            onnx_runtime.session(self.vocal, gpu=False)
            self.assertEqual(fake.opened[-1][0], ["CPUExecutionProvider"], "A caller can ask for the CPU")
        with mock.patch.dict(os.environ, {onnx_runtime.DEVICE_ENV: "cpu"}):
            onnx_runtime.session(self.vocal)
            self.assertEqual(fake.opened[-1][0], ["CPUExecutionProvider"], "The CPU-only setting")

    def test_a_cpu_build_never_asks_for_the_graphics_card(self):
        fake = self.fake(providers=("CPUExecutionProvider",))
        with mock.patch.dict(os.environ, {onnx_runtime.DEVICE_ENV: "gpu"}):
            self.assertEqual(onnx_runtime.gpu_provider(), "")
            self.assertFalse(onnx_runtime.uses_gpu(self.vocal))
            onnx_runtime.session(self.vocal)
        self.assertEqual([providers for providers, _options in fake.opened], [["CPUExecutionProvider"]])

    def test_a_session_that_cannot_open_on_the_card_opens_on_the_cpu_said_once(self):
        fake = self.fake(fail_on={"DmlExecutionProvider"})
        with mock.patch.dict(os.environ, {onnx_runtime.DEVICE_ENV: "gpu"}), \
                self.assertLogs("cutroom", "INFO") as logged:
            first = onnx_runtime.session(self.vocal)
            onnx_runtime.session(self.vocal)
        self.assertNotIsInstance(first, onnx_runtime.GpuSession)
        self.assertEqual(first.get_providers(), ["CPUExecutionProvider"])
        self.assertEqual(fake.opened[1][1].enable_mem_pattern, True, "The CPU gets fresh options")
        self.assertEqual(len(logged.output), 1, logged.output)
        self.assertIn("UVR-MDX-NET-Voc_FT.onnx on the graphics card (RuntimeError); the CPU runs it", logged.output[0])

    @unittest.skipUnless(HAVE_MEDIA, "needs test_media/models/face_detection_yunet_2023mar.onnx")
    def test_yunet_on_a_real_graphics_card_gives_the_cpus_numbers(self):
        if not have_onnxruntime() or not onnx_runtime.gpu_provider():
            self.skipTest("The installed onnxruntime has no graphics-card provider (onnxruntime-directml has one)")
        import cv2
        import numpy as np
        blob = cv2.dnn.blobFromImage(portrait_640()[:320, :320].copy(), size=(640, 640))
        cpu = onnx_runtime.session(YUNET, gpu=False)
        card = onnx_runtime.session(YUNET, gpu=True)
        self.assertIsInstance(card, onnx_runtime.GpuSession)
        names = [item.name for item in cpu.get_outputs()]
        feed = {cpu.get_inputs()[0].name: blob}
        for ours, theirs in zip(card.run(names, feed), cpu.run(names, feed)):
            self.assertLessEqual(float(np.max(np.abs(ours - theirs))), onnx_runtime.TOLERANCE["yunet"])


class ModelFileTests(unittest.TestCase):
    @unittest.skipUnless(HAVE_MEDIA, "needs test_media/models/face_detection_yunet_2023mar.onnx")
    def test_stamps_and_restamp_leave_the_file_alone(self):
        data = YUNET.read_bytes()
        self.assertEqual(onnx_runtime.stamps(data), (6, {"": 11}))
        self.assertEqual(onnx_runtime.operators(data),
                         {"Conv", "Relu", "MaxPool", "Resize", "Add", "Transpose", "Reshape", "Sigmoid"})
        lowered = onnx_runtime.restamp(data, ir=5, opset=10)
        self.assertEqual(onnx_runtime.stamps(lowered), (5, {"": 10}))
        self.assertEqual(onnx_runtime.restamp(data, ir=13, opset=26), data, "Never raised, only lowered")
        self.assertEqual(onnx_runtime.operators(lowered), onnx_runtime.operators(data))

    def test_restamp_refuses_operators_it_has_not_checked(self):
        node = onnx_runtime._field(4, b"LSTM")  # NodeProto.op_type
        graph = onnx_runtime._field(1, node)    # GraphProto.node
        model = bytes([0x08, 14]) + onnx_runtime._field(7, graph) + onnx_runtime._field(8, bytes([0x10, 28]))
        self.assertEqual(onnx_runtime.stamps(model), (14, {"": 28}))
        with self.assertRaisesRegex(ValueError, "LSTM"):
            onnx_runtime.restamp(model)

    @staticmethod
    def pool_model(count_include_pad=1, pads=(0, 0), op=b"AveragePool"):
        """A hand-written model: y = AveragePool(x), x of [1, 1, 7], kernel 4, stride 4, ceil_mode 1 (two windows,
        the second one reaching past the end: 3 values of 4)."""
        field, varint = onnx_runtime._field, onnx_runtime._encode_varint

        def number(name, value):  # AttributeProto: name 1, i 3, type 20 (INT = 2)
            return field(5, field(1, name) + varint(3 << 3) + varint(value) + varint(20 << 3) + varint(2))

        def numbers(name, values):  # AttributeProto: ints 8, type 20 (INTS = 7)
            return field(5, field(1, name) + b"".join(varint(8 << 3) + varint(v) for v in values)
                         + varint(20 << 3) + varint(7))

        node = (field(1, b"x") + field(2, b"y") + field(4, op) + number(b"ceil_mode", 1)
                + number(b"count_include_pad", count_include_pad) + numbers(b"kernel_shape", [4])
                + numbers(b"pads", list(pads)) + numbers(b"strides", [4]))

        def value(name, dims):  # ValueInfoProto: name 1, type 2 > tensor_type 1 > elem_type 1 (FLOAT), shape 2
            shape = b"".join(field(1, varint(1 << 3) + varint(d)) for d in dims)
            return field(1, name) + field(2, field(1, varint(1 << 3) + varint(1) + (field(2, shape) if dims else b"")))
        graph = field(1, node) + field(2, b"pool") + field(11, value(b"x", [1, 1, 7])) + field(12, value(b"y", []))
        return varint(1 << 3) + varint(7) + field(7, graph) + field(8, varint(2 << 3) + varint(13))

    def test_exact_pools_divides_the_last_window_by_the_values_inside_it(self):
        """Question 150: onnxruntime-directml 1.24.4 divided a pool window that reaches past the end by the whole
        kernel (CAM++ voice prints changed); count_include_pad 0 means the same in every version."""
        model = self.pool_model()
        changed = onnx_runtime.exact_pools(model)
        self.assertNotEqual(changed, model)
        self.assertEqual(onnx_runtime._attributes(next(
            node for field, wire, node, *_ in onnx_runtime._fields(next(
                value for number, kind, value, *_ in onnx_runtime._fields(changed) if number == 7))
            if field == 1))["count_include_pad"][0], 0)
        self.assertEqual(onnx_runtime.operators(changed), {"AveragePool"})
        for kept in (self.pool_model(count_include_pad=0), self.pool_model(pads=(0, 1)),
                     self.pool_model(op=b"MaxPool")):
            self.assertIs(onnx_runtime.exact_pools(kept), kept, "Padding counted on purpose, or no such pool")
        if not have_onnxruntime():
            return
        import numpy as np
        x = np.arange(1, 8, dtype=np.float32).reshape(1, 1, 7)
        session = onnx_runtime.session("pool.onnx", data=model)
        np.testing.assert_allclose(session.run(None, {"x": x})[0].ravel(), [2.5, 6.0], rtol=1e-6,
                                   err_msg="(5 + 6 + 7) / 3, as PyTorch: not / 4")

    @unittest.skipUnless(HAVE_MEDIA, "needs test_media/models/face_detection_yunet_2023mar.onnx")
    def test_any_size_names_the_input_dims(self):
        data = YUNET.read_bytes()
        changed = onnx_runtime.any_size(data, {"input": {2, 3}}, {"cls_8": {1}})
        self.assertIn(b"in_input_2", changed)
        self.assertIn(b"out_cls_8_1", changed)
        self.assertEqual(onnx_runtime.operators(changed), onnx_runtime.operators(data))


@unittest.skipUnless(have_onnxruntime(), "onnxruntime is optional and not installed")
@unittest.skipUnless(HAVE_MEDIA, "test_media/models/face_detection_yunet_2023mar.onnx and photos/portrait.jpg are needed")
class OnnxRuntimeFaceTests(unittest.TestCase):
    def setUp(self):
        onnx_runtime._STATE.clear()
        self.addCleanup(onnx_runtime._STATE.clear)

    def test_the_same_faces_as_opencv(self):
        import cv2
        import numpy as np
        picture = portrait_640()
        size = (picture.shape[1], picture.shape[0])
        expected = cv2.FaceDetectorYN.create(str(YUNET), "", size, 0.6, 0.3, 5000).detect(picture)[1]
        detector = onnx_runtime.face_detector(YUNET, size, 0.6, 0.3, 5000)
        self.assertIsInstance(detector, onnx_runtime.OrtFaceDetector, "YuNet runs on ONNX Runtime")
        found = detector.detect(picture)[1]
        self.assertEqual(found.shape, expected.shape)
        self.assertLessEqual(float(np.max(np.abs(found - expected))), onnx_runtime.FACE_TOLERANCE)
        low = onnx_runtime.OrtFaceDetector(YUNET, size, 0.1, 0.3, 5000).detect(picture)[1]
        low_expected = cv2.FaceDetectorYN.create(str(YUNET), "", size, 0.1, 0.3, 5000).detect(picture)[1]
        self.assertEqual(low.shape, low_expected.shape, "The same boxes kept by the overlap rule")
        blank = np.zeros((360, 640, 3), np.uint8)
        detector.setInputSize((640, 360))
        self.assertEqual(detector.getInputSize(), (640, 360))
        self.assertIsNone(detector.detect(blank)[1], "No face: None, as FaceDetectorYN answers")
        with self.assertRaises(ValueError):
            detector.detect(picture)  # Not the size it was set to.

    def test_the_content_checks_network_stays_on_opencv(self):
        import cv2
        net = onnx_runtime.load_net(YUNET, "open_nsfw")
        self.assertIsInstance(net, cv2.dnn.Net)

    def test_ortnet_answers_like_opencvs_net(self):
        import cv2
        import numpy as np
        session = onnx_runtime.session(YUNET)
        net = onnx_runtime.OrtNet(session)
        blob = cv2.dnn.blobFromImage(np.zeros((640, 640, 3), np.uint8))
        with self.assertRaises(RuntimeError):
            net.forward()
        net.setInput(blob)
        ours = net.forward()
        reference = cv2.dnn.readNetFromONNX(str(YUNET))
        reference.setInput(blob)
        theirs = reference.forward(net.output_name)
        self.assertLessEqual(float(np.max(np.abs(ours - theirs))), onnx_runtime.TOLERANCE["yunet"])

    def test_the_measurement_runs_and_compares(self):
        with tempfile.TemporaryDirectory() as folder:
            outputs = {}
            for runtime in ("opencv", "onnxruntime"):
                out = Path(folder) / f"{runtime}.npz"
                row = onnx_runtime.measure_one("yunet", runtime, YUNET, out, runs=1, faces=[PORTRAIT])
                self.assertEqual(row["runtime"], runtime)
                self.assertGreater(row["median_ms"], 0)
                self.assertEqual(row["faces_found"], 1)
                outputs[runtime] = out
            difference = onnx_runtime.compare("yunet", outputs["opencv"], outputs["onnxruntime"])
        self.assertLessEqual(difference["outputs"], onnx_runtime.TOLERANCE["yunet"])
        self.assertLessEqual(difference["faces"], onnx_runtime.FACE_TOLERANCE)


class CallSiteTests(unittest.TestCase):
    """tracking.detect_faces and content_policy.OpenNsfw load their models through the chooser."""

    def test_detect_faces_asks_the_chooser(self):
        import media_engine
        import tracking
        ffmpeg, _probe = media_engine.discover_tools()

        class Detector:
            def detect(self, frame):
                return 1, None
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "clip.mp4"
            subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "testsrc2=s=160x90:r=10:d=0.5", "-c:v", "libx264", "-preset", "ultrafast",
                            "-pix_fmt", "yuv420p", str(clip)], check=True, capture_output=True, timeout=60,
                           **media_engine._process_options())
            model = Path(folder) / "yunet.onnx"
            model.write_bytes(b"0" * 150_000)
            with mock.patch.object(onnx_runtime, "face_detector", return_value=Detector()) as chooser:
                track = tracking.detect_faces(clip, in_ms=0, duration_ms=500, fps=10, model=model)
        chooser.assert_called_once()
        self.assertEqual(chooser.call_args[0][1:], ((160, 90), tracking.FACE_SCORE, 0.3, 5000))
        self.assertEqual(len(track), 5)

    def test_the_content_check_loads_through_the_chooser(self):
        import hashlib
        import numpy as np
        import content_policy

        class Net:
            def setInput(self, blob):  # noqa: N802
                self.shape = blob.shape

            def forward(self):
                return np.array([[0.9, 0.1]], np.float32)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "open_nsfw" / content_policy.MODEL_FILE
            path.parent.mkdir()
            path.write_bytes(b"stand-in")
            fake = Net()
            with mock.patch.object(content_policy, "MODEL_SHA256", hashlib.sha256(b"stand-in").hexdigest()), \
                    mock.patch.object(onnx_runtime, "load_net", return_value=fake) as loaded:
                classifier = content_policy.OpenNsfw(Path(folder))
                score = classifier.score(np.zeros((300, 400, 3), np.uint8))
        loaded.assert_called_once_with(path, "open_nsfw")
        self.assertAlmostEqual(score, 0.1, places=5)
        self.assertEqual(fake.shape, (1, 3, 224, 224))


if __name__ == "__main__":
    unittest.main()
