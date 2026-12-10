"""AC1 模型接入：地址与密钥只来自环境变量，不落库、不进日志。"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from reference import model_gateway  # noqa: E402

GOOD_ENV = {
    "MODEL_GATEWAY_BASE_URL": "https://gateway.internal.example/v1",
    "MODEL_GATEWAY_API_KEY": "fixture-value",
    "MODEL_ID": "private-instruct-v2",
}


class GatewayTest(unittest.TestCase):
    def test_load_reads_all_from_env(self):
        config = model_gateway.load(GOOD_ENV)
        self.assertEqual(config.model_id, "private-instruct-v2")
        self.assertTrue(config.base_url.startswith("https://"))

    def test_missing_variable_is_named(self):
        env = dict(GOOD_ENV)
        del env["MODEL_ID"]
        with self.assertRaises(model_gateway.GatewayConfigError) as ctx:
            model_gateway.load(env)
        self.assertIn("MODEL_ID", str(ctx.exception))

    def test_http_gateway_is_rejected_even_with_legacy_flag(self):
        env = dict(GOOD_ENV)
        env["MODEL_GATEWAY_BASE_URL"] = "http://gateway.internal.example"
        with self.assertRaises(model_gateway.GatewayConfigError) as ctx:
            model_gateway.load(env)
        self.assertIn("https", str(ctx.exception))
        # 历史部署可能残留该变量：即使设为 1 也不得放行，且模块里已无对应常量。
        env["MODEL_GATEWAY_ALLOW_PLAINTEXT"] = "1"
        with self.assertRaises(model_gateway.GatewayConfigError):
            model_gateway.load(env)
        self.assertFalse(hasattr(model_gateway, "ENV_ALLOW_PLAINTEXT"))

    def test_https_gateway_loads_and_normalises_url(self):
        env = dict(GOOD_ENV)
        env["MODEL_GATEWAY_BASE_URL"] = "  https://gateway.internal.example/v1/  "
        config = model_gateway.load(env)
        self.assertEqual(config.base_url, "https://gateway.internal.example/v1")
        self.assertNotIn("http://", config.base_url)

    def test_key_never_appears_in_repr_or_describe(self):
        config = model_gateway.load(GOOD_ENV)
        key = GOOD_ENV["MODEL_GATEWAY_API_KEY"]
        self.assertNotIn(key, repr(config))
        self.assertNotIn(key, json.dumps(config.describe(), ensure_ascii=False))
        self.assertEqual(config.describe()["api_key_masked"], "***")

    def test_health_is_safe_on_failure(self):
        result = model_gateway.health({})
        self.assertFalse(result["ok"])
        self.assertNotIn("unit-test-key-value", json.dumps(result, ensure_ascii=False))

    def test_health_ok_contains_no_secret(self):
        result = model_gateway.health(GOOD_ENV)
        self.assertTrue(result["ok"])
        self.assertNotIn("unit-test-key-value", json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
