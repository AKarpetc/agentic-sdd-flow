"""orchestration.relay: defaults, merging, validation, off switch."""
from __future__ import annotations

import os
import unittest

import _paths
import asf_config
from asf_hub import relay

RESOLVE = _paths.load_module("resolve_relay", os.path.join(_paths.CORE_BIN, "resolve.py"))


class RelayConfigTest(unittest.TestCase):
    def test_relay_defaults_fill_a_config_without_relay(self):
        orch = asf_config.orchestration_config({"orchestration": {}})
        self.assertEqual(orch["relay"], {"at": 0.7, "max": 5, "handoffTimeout": "10m",
                                         "window": {"default": 1000000, "haiku": 200000}})
        self.assertTrue(relay.enabled(orch))

    def test_relay_fields_and_window_keys_merge(self):
        orch = asf_config.orchestration_config({"orchestration": {"relay": {"at": 0.6, "window": {"opus": 400000}}}})
        self.assertEqual((orch["relay"]["at"], orch["relay"]["max"]), (0.6, 5))
        self.assertEqual(orch["relay"]["window"], {"default": 1000000, "haiku": 200000, "opus": 400000})

    def test_relay_at_zero_turns_it_off(self):
        self.assertFalse(relay.enabled(asf_config.orchestration_config({"orchestration": {"relay": {"at": 0}}})))
        self.assertFalse(relay.enabled(None))

    def test_check_orchestration_rejects_bad_relay_values(self):
        cases = {
            "at": (1.5, "orchestration.relay.at must be a number from 0 to 0.95"),
            "max": (0, "orchestration.relay.max must be a whole number from 1 to 20"),
            "handoffTimeout": ("soon", "orchestration.relay.handoffTimeout must look like 10m"),
            "window": ({"default": "big"}, "orchestration.relay.window values must be whole numbers"),
        }
        for key, (value, message) in cases.items():
            with self.subTest(key=key):
                self.assertIn(message, RESOLVE.check_orchestration({"relay": {key: value}}))
        unknown = RESOLVE.check_orchestration({"relay": {"often": True}})
        self.assertTrue(any("orchestration.relay" in e and "often" in e for e in unknown), unknown)
        self.assertEqual(RESOLVE.check_orchestration({"relay": {"at": 0.7, "max": 3, "handoffTimeout": "5m",
                                                                "window": {"default": 200000}}}), [])


if __name__ == "__main__":
    unittest.main()
