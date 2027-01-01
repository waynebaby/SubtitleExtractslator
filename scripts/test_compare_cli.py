import unittest
from pathlib import Path

from compare_cli import test_environment as cli_env


class CliEnvironmentTests(unittest.TestCase):
    def test_private_sdk_resolution(self):
        env = cli_env(Path("/tmp/test"), {"PATH": "tools", "DOTNET_ROOT": "/sdk", "DOTNET_ROOT_X64": "/other"})
        self.assertEqual(env["DOTNET_ROOT"], "/sdk")
        self.assertEqual(env["DOTNET_ROOT_X64"], "/other")

    def test_system_uses_defaults(self):
        env = cli_env(Path("/tmp/test"), {"PATH": "tools"})
        self.assertNotIn("DOTNET_ROOT", env)
        self.assertEqual(env["PATH"], "tools")

    def test_fixture_hides_credentials_and_real_cache(self):
        env = cli_env(Path("/isolated"), {"PATH": "", "LLM_API_KEY": "dummy", "HOME": "/private",
                                         "XDG_DATA_HOME": "/real", "DOTNET_STARTUP_HOOKS": "unexpected"})
        self.assertEqual(env["XDG_DATA_HOME"], "/isolated")
        self.assertEqual(env["HOME"], "/isolated")
        self.assertNotIn("LLM_API_KEY", env)
        self.assertNotIn("DOTNET_STARTUP_HOOKS", env)
