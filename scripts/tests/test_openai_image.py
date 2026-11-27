from contextlib import redirect_stdout
import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import credential_store
import openai_image as img

TEST_KEY = "sk-fixture-openai-not-a-real-key-1234567890"


def make_png(width: int = 32, height: int = 32, mode: str = "RGBA", color=(20, 120, 220, 0)) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


class FakeHTTPResponse:
    def __init__(self, value: bytes):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self, limit: int = -1) -> bytes:
        return self.value[:limit] if limit >= 0 else self.value


class OpenAIImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lsf-openai-img-test-")
        self.root = Path(self.temp.name) / "中文 输出目录"
        self.root.mkdir()
        self.env_patch = patch.dict(os.environ, {"OPENAI_API_KEY": TEST_KEY}, clear=True)
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.temp.cleanup()

    def test_defaults_pin_fast_26_flare_model_and_2k_resolution(self):
        summary = img.defaults_summary()
        self.assertEqual(summary["default_model"], "gpt-image-2.6-flare")
        self.assertEqual(summary["precision_model"], "gpt-image-2.6-sunburst")
        self.assertEqual(summary["default_resolution"], "2K")
        self.assertEqual(summary["default_size"], "2048x2048")
        self.assertEqual(summary["default_scene"], "normal")
        self.assertEqual(summary["default_quality"], "high")
        self.assertEqual(summary["default_complexity"], "high")
        self.assertEqual(summary["scene_presets"]["simple"], {"quality": "medium", "complexity": "medium"})
        self.assertEqual(summary["default_output_format"], "png")
        self.assertTrue(summary["key_present"])
        self.assertEqual(summary["credential_source"], "env:OPENAI_API_KEY")

    def test_all_size_presets_satisfy_openai_26_constraints(self):
        for tier, ratios in img.SIZE_PRESETS.items():
            for ratio, size_str in ratios.items():
                with self.subTest(tier=tier, ratio=ratio, size=size_str):
                    w, h = img.parse_size(size_str)
                    self.assertEqual(w % 16, 0)
                    self.assertEqual(h % 16, 0)
                    self.assertLessEqual(max(w, h), img.MAX_EDGE)
                    self.assertGreaterEqual(w * h, img.MIN_PIXELS)
                    self.assertLessEqual(w * h, img.MAX_PIXELS)
                    self.assertGreaterEqual(w / h, 1 / 3 - 1e-9)
                    self.assertLessEqual(w / h, 3 + 1e-9)
        self.assertEqual(img.resolve_size("2K", "16:9")["size"], "2048x1152")
        self.assertFalse(img.resolve_size("2K", "16:9")["experimental_resolution"])
        self.assertTrue(img.resolve_size("4K", "16:9")["experimental_resolution"])

    def test_custom_size_and_option_validation(self):
        self.assertEqual(img.resolve_size(size="2560x1440")["experimental_resolution"], False)
        self.assertEqual(img.resolve_size(size="3840x2160")["experimental_resolution"], True)
        self.assertEqual(img.resolve_size(size="auto")["size"], "auto")
        for bad in ("2047x2048", "4000x2000", "3840x3840", "512x512", "3072x768", "invalid"):
            with self.subTest(size=bad), self.assertRaises(img.ImageApiError):
                img.parse_size(bad)
        for bad_model in ("dall-e-3", "gpt-image-2.5-flare", "gpt-image-2.5-sunburst", "gpt-image-2"):
            with self.subTest(model=bad_model), self.assertRaisesRegex(img.ImageApiError, "GPT Image 2.6"):
                img.validate_options(model=bad_model)
        with self.assertRaisesRegex(img.ImageApiError, "transparent"):
            img.validate_options(background="transparent", output_format="jpeg")
        with self.assertRaisesRegex(img.ImageApiError, "output_compression"):
            img.validate_options(output_format="png", output_compression=85)
        with self.assertRaisesRegex(img.ImageApiError, "n=1"):
            img.validate_options(output_format="gif", n=2)
        with self.assertRaisesRegex(img.ImageApiError, "mask"):
            img.validate_options(has_images=False, has_mask=True)
        self.assertEqual(img.MODELS, ("gpt-image-2.6-flare", "gpt-image-2.6-sunburst"))
        self.assertEqual(img.validate_options(model="gpt-image-2.6-flare")["quality"], "high")
        self.assertEqual(img.validate_options(model="gpt-image-2.6-flare")["complexity"], "high")
        self.assertEqual(img.validate_options(model="gpt-image-2.6-sunburst")["complexity"], "high")
        simple_opts = img.validate_options(model="gpt-image-2.6-flare", scene="simple")
        self.assertEqual(simple_opts["quality"], "medium")
        self.assertEqual(simple_opts["complexity"], "medium")
        override_opts = img.validate_options(model="gpt-image-2.6-flare", scene="simple", quality="low")
        self.assertEqual(override_opts["quality"], "low")
        self.assertEqual(override_opts["complexity"], "medium")

    def test_generate_sends_2k_flare_json_and_inspects_saved_pixels(self):
        png_bytes = make_png(2048, 1152, "RGBA", (10, 20, 30, 0))
        reply = {
            "data": [{"b64_json": base64.b64encode(png_bytes).decode("ascii")}],
            "usage": {"input_tokens": 120, "output_tokens": 3500, "total_tokens": 3620,
                      "input_tokens_details": {"text_tokens": 120}},
        }
        reqs = []
        with patch.object(img, "proxy_settings", return_value={}):
            client = img.OpenAIImageClient()

        def fake_open(req, timeout):
            reqs.append((req, timeout))
            return FakeHTTPResponse(json.dumps(reply).encode("utf-8"))

        options = img.validate_options(aspect_ratio="16:9", background="transparent")
        out_path = self.root / "banner.png"
        ledger_path = self.root / "ledger.json"
        with patch.object(client.opener, "open", side_effect=fake_open):
            result = client.generate(
                prompt="建筑中庭日出光线",
                options=options,
                image_paths=[],
                mask_path=None,
                output=out_path,
                output_dir=None,
                overwrite=False,
                timeout=90,
                ledger_path=ledger_path,
            )
        self.assertEqual(len(reqs), 1)
        req, timeout = reqs[0]
        self.assertEqual(timeout, 90)
        self.assertEqual(req.full_url, "https://api.openai.com/v1/images/generations")
        self.assertEqual(req.get_header("Authorization"), "Bearer " + TEST_KEY)
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["model"], "gpt-image-2.6-flare")
        self.assertEqual(body["size"], "2048x1152")
        self.assertEqual(body["quality"], "high")
        self.assertEqual(body["complexity"], "high")
        self.assertEqual(body["background"], "transparent")
        self.assertEqual(body["output_format"], "png")
        self.assertTrue(result["ok"])
        self.assertTrue(result["all_sizes_matched"])
        self.assertEqual(result["images"][0]["width"], 2048)
        self.assertEqual(result["images"][0]["height"], 1152)
        self.assertTrue(result["images"][0]["has_alpha_channel"])
        self.assertGreater(result["images"][0]["transparent_pixels"], 0)
        self.assertEqual(result["usage"]["total_tokens"], 3620)
        # 120 * $5/1M + 3500 * $30/1M = $0.0006 + $0.1050 = $0.1056
        self.assertAlmostEqual(result["billing"]["this_call_usd"], 0.1056, places=6)
        self.assertAlmostEqual(result["billing"]["remaining_estimated_usd"], 99.8944, places=4)
        self.assertIn("$0.1056", result["billing"]["footer"])
        self.assertIn("$99.8944", result["billing"]["footer"])
        self.assertTrue(out_path.is_file())
        self.assertTrue(ledger_path.is_file())
        # Refuses silent overwrite
        with self.assertRaisesRegex(img.ImageApiError, "已存在"):
            client.generate(
                prompt="重复保存测试",
                options=options,
                image_paths=[],
                mask_path=None,
                output=out_path,
                output_dir=None,
                overwrite=False,
                timeout=90,
                ledger_path=ledger_path,
            )

    def test_edit_uses_multipart_images_edits_and_never_forwards_auth_to_download_url(self):
        ref = self.root / "ref.png"
        mask = self.root / "mask.png"
        ref.write_bytes(make_png(64, 64))
        mask.write_bytes(make_png(64, 64))
        out_png = make_png(1536, 2048, "RGB", (240, 240, 240))
        reqs = []

        def fake_open(req, timeout):
            reqs.append(req)
            if req.full_url.endswith("/images/edits"):
                return FakeHTTPResponse(json.dumps({"data": [{"url": "https://cdn.example.com/out.png"}]}).encode("utf-8"))
            return FakeHTTPResponse(out_png)

        with patch.object(img, "proxy_settings", return_value={}):
            client = img.OpenAIImageClient()
        options = img.validate_options(model="gpt-image-2.6-sunburst", aspect_ratio="3:4", has_images=True, has_mask=True)
        with patch.object(client.opener, "open", side_effect=fake_open):
            result = client.generate(
                prompt="替换背景为微水泥墙面",
                options=options,
                image_paths=[ref],
                mask_path=mask,
                output=None,
                output_dir=self.root,
                overwrite=False,
                timeout=120,
                ledger_path=self.root / "edit_ledger.json",
            )
        self.assertEqual(len(reqs), 2)
        self.assertEqual(reqs[0].full_url, "https://api.openai.com/v1/images/edits")
        self.assertIn("multipart/form-data", reqs[0].get_header("Content-type"))
        self.assertIn(b'name="image[]"', reqs[0].data)
        self.assertIn(b'name="mask"', reqs[0].data)
        self.assertNotIn(b'name="input_fidelity"', reqs[0].data)
        self.assertEqual(reqs[1].full_url, "https://cdn.example.com/out.png")
        self.assertIsNone(reqs[1].get_header("Authorization"))
        self.assertEqual(result["mode"], "edit")
        self.assertTrue(result["all_sizes_matched"])
        self.assertEqual(result["images"][0]["width"], 1536)
        self.assertEqual(result["images"][0]["height"], 2048)

    def test_security_secret_blocking_redirect_and_no_paid_retries(self):
        with patch.object(img, "proxy_settings", return_value={}):
            client = img.OpenAIImageClient()
        options = img.validate_options()
        with self.assertRaisesRegex(img.ImageApiError, "密钥"):
            client.generate(
                prompt=f"不要把 {TEST_KEY} 发出去",
                options=options,
                image_paths=[],
                mask_path=None,
                output=None,
                output_dir=self.root,
                overwrite=False,
                timeout=30,
            )
        env_file = self.root / ".env.local"
        env_file.write_bytes(make_png(16, 16))
        with self.assertRaisesRegex(img.ImageApiError, "敏感"):
            img.load_reference_image(env_file)

        handler = img.NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 307, "", {}, "https://evil.example"))

        for status, payload, expected in (
            (401, {"error": {"message": TEST_KEY}}, "密钥"),
            (403, {"error": {"message": "organization verification required " + TEST_KEY}}, "组织验证"),
            (429, {"error": {"code": "insufficient_quota", "message": TEST_KEY}}, "额度"),
            (429, {"error": {"message": "rate limit"}}, "速率限制"),
            (400, {"error": {"code": "content_policy_violation"}}, "安全审核"),
            (500, {"error": {"message": TEST_KEY}}, "不自动重试"),
        ):
            headers = {"Retry-After": "12"} if status == 429 else {}
            err = urllib.error.HTTPError(img.BASE_URL, status, "err", headers, io.BytesIO(json.dumps(payload).encode()))
            with self.subTest(status=status), patch.object(client.opener, "open", side_effect=err) as mock_open:
                with self.assertRaisesRegex(img.ImageApiError, expected) as caught:
                    client.request_json("/images/generations", body=b"{}", content_type="application/json", timeout=5)
                self.assertNotIn(TEST_KEY, str(caught.exception))
                self.assertEqual(mock_open.call_count, 1)
                if status == 429:
                    self.assertEqual(caught.exception.retry_after, 12.0)

        with patch.object(client.opener, "open", side_effect=TimeoutError()) as mock_open:
            with self.assertRaisesRegex(img.ImageApiError, "超时"):
                client.request_json("/images/generations", body=b"{}", content_type="application/json", timeout=5)
            self.assertEqual(mock_open.call_count, 1)

    def test_doctor_checks_model_catalog_without_claiming_generation(self):
        with patch.object(img, "proxy_settings", return_value={}):
            client = img.OpenAIImageClient()
        models = {"data": [{"id": "gpt-image-2.6-flare"}, {"id": "gpt-image-2.6-sunburst"}]}
        with patch.object(client, "request_json", return_value=models):
            status = client.doctor(timeout=5)
        self.assertTrue(status["ok"])
        self.assertFalse(status["generation_verified"])
        self.assertEqual(status["models_visible"], {"gpt-image-2.6-flare": True, "gpt-image-2.6-sunburst": True})

        with patch.object(client, "request_json", return_value={"data": [{"id": "gpt-4o"}]}):
            with self.assertRaisesRegex(img.ImageApiError, "gpt-image-2.6-flare"):
                client.doctor(timeout=5)

    def test_dry_run_validates_without_network_or_creating_dirs(self):
        new_dir = self.root / "not_created_by_dry_run"
        output = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(img, "has_key", return_value=(False, None)), \
             patch.object(img, "read_key", side_effect=credential_store.CredentialError("missing")), \
             redirect_stdout(output):
            code = img.main([
                "generate",
                "--aspect-ratio", "3:4",
                "--output-dir", str(new_dir),
                "--dry-run",
                "--prompt", "极简海报草图",
            ])
        self.assertEqual(code, 0)
        data = json.loads(output.getvalue())
        self.assertTrue(data["ok"])
        self.assertTrue(data["dry_run"])
        self.assertFalse(data["key_present"])
        self.assertEqual(data["payload_preview"]["model"], "gpt-image-2.6-flare")
        self.assertEqual(data["payload_preview"]["size"], "1536x2048")
        self.assertEqual(data["payload_preview"]["quality"], "high")
        self.assertEqual(data["payload_preview"]["complexity"], "high")
        self.assertFalse(new_dir.exists())

    def test_cost_calculation_and_budget_ledger_calibration(self):
        usage = {
            "input_tokens": 1500,
            "output_tokens": 3500,
            "input_tokens_details": {
                "text_tokens": 500,
                "image_tokens": 1000,
                "cached_tokens_details": {"text_tokens": 200, "image_tokens": 400},
            },
        }
        # text: 300*5 + 200*1.25 = 1750 -> $0.00175
        # image_in: 600*8 + 400*2 = 5600 -> $0.0056
        # output: 3500*30 = 105000 -> $0.105
        # total = $0.11235
        cost = img.calculate_cost(usage)
        self.assertTrue(cost["cost_available"])
        self.assertAlmostEqual(cost["this_call_usd"], 0.11235, places=6)
        self.assertFalse(img.calculate_cost({})["cost_available"])

        ledger_file = self.root / "budget_ledger.json"
        cal = img.set_budget(88.5, ledger_file)
        self.assertEqual(cal["calibrated_balance_usd"], 88.5)
        self.assertEqual(cal["remaining_estimated_usd"], 88.5)
        b1 = img.record_billing(usage=usage, model="gpt-image-2.6-flare", mode="edit", size="2048x2048", quality="high", n=1, ledger_path=ledger_file)
        self.assertAlmostEqual(b1["remaining_estimated_usd"], 88.5 - 0.11235, places=4)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(img.main(["budget", "--status", "--ledger-file", str(ledger_file)]), 0)
        status = json.loads(out.getvalue())
        self.assertAlmostEqual(status["spent_since_calibration_usd"], 0.1124, places=4)
        self.assertEqual(status["call_count"], 1)

    def test_proxy_and_openai_credential_store(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:8888"}, clear=True), \
             patch.object(img, "windows_proxy", return_value="127.0.0.1:7890"):
            self.assertEqual(img.proxy_settings()["https"], "http://127.0.0.1:8888")
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(img, "windows_proxy", return_value="127.0.0.1:7890"):
            self.assertEqual(img.proxy_settings()["https"], "http://127.0.0.1:7890")
        with patch.dict(os.environ, {"OPENAI_API_KEY": TEST_KEY}, clear=True), \
             patch.object(credential_store, "vault") as mock_vault:
            self.assertEqual(credential_store.read_key("openai"), TEST_KEY)
            mock_vault.assert_not_called()


if __name__ == "__main__":
    unittest.main()
