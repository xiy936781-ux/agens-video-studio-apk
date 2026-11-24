"""Provider-aware HTTPS video source allowlist regression tests."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def _load_server_module():
    tmp = Path(tempfile.mkdtemp(prefix="agnes_video_source_policy_"))
    old_data = os.environ.pop("AGNES_DATA_DIR", None)
    old_out = os.environ.pop("AGNES_OUTPUT_DIR", None)
    old_token = os.environ.pop("AGNES_API_TOKEN", None)
    os.environ["AGNES_DATA_DIR"] = str(tmp / "data")
    os.environ["AGNES_OUTPUT_DIR"] = str(tmp / "outputs")
    os.environ["AGNES_API_TOKEN"] = "source-policy-test-token"
    spec = importlib.util.spec_from_file_location("server_video_source_policy", ROOT / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if old_data is not None: os.environ["AGNES_DATA_DIR"] = old_data
    if old_out is not None: os.environ["AGNES_OUTPUT_DIR"] = old_out
    if old_token is not None: os.environ["AGNES_API_TOKEN"] = old_token
    return module

SERVER = _load_server_module()

class ProviderAwareVideoSourcePolicyTests(unittest.TestCase):
    def test_existing_agnes_exact_host_remains_allowed(self):
        self.assertTrue(SERVER._is_allowed_video_source(
            "https://platform-outputs.agnes-ai.space/v/video.mp4",
            job={"model": "agnes-video-2.5"}))

    def test_cogvideox_ufileos_subdomains_are_allowed(self):
        job = {"model": "cogvideox-flash", "backend": "cogvideox-flash"}
        for host in ("maas-watermark-prod-new.cn-wlcb.ufileos.com",
                     "another-region.ufileos.com"):
            with self.subTest(host=host):
                self.assertTrue(SERVER._is_allowed_video_source(
                    "https://" + host + "/v/video.mp4?signature=fake", job=job))

    def test_ufileos_is_not_allowed_for_other_providers(self):
        self.assertFalse(SERVER._is_allowed_video_source(
            "https://maas-watermark-prod-new.cn-wlcb.ufileos.com/v/video.mp4",
            job={"model": "agnes-video-2.5"}))
        self.assertFalse(SERVER._is_allowed_video_source(
            "https://another-region.ufileos.com/v/video.mp4", provider=None))

    def test_suffix_spoofing_and_root_domain_rejected(self):
        job = {"model": "cogvideox-flash"}
        for host in ("ufileos.com", "ufileos.com.evil.example", "evilufileos.com"):
            with self.subTest(host=host):
                self.assertFalse(SERVER._is_allowed_video_source(
                    "https://" + host + "/v/video.mp4", job=job))

    def test_https_and_authority_are_strict(self):
        job = {"model": "cogvideox-flash"}
        bad_urls = (
            "http://maas-watermark-prod-new.cn-wlcb.ufileos.com/v/video.mp4",
            "https://user:pass@maas-watermark-prod-new.cn-wlcb.ufileos.com/v/video.mp4",
            "https://maas-watermark-prod-new.cn-wlcb.ufileos.com:444/v/video.mp4",
        )
        for url in bad_urls:
            with self.subTest(url=url):
                self.assertFalse(SERVER._is_allowed_video_source(url, job=job))

    def test_cogvideox_provider_argument_is_internal_scoped(self):
        self.assertTrue(SERVER._is_allowed_video_source(
            "https://media.ufileos.com/v/video.mp4", provider="cogvideox-flash"))
        self.assertFalse(SERVER._is_allowed_video_source(
            "https://media.ufileos.com/v/video.mp4", provider="agnes"))

if __name__ == "__main__":
    unittest.main()
