import os
import subprocess
import sys
import tempfile
import unittest

import _paths

SCRIPT = os.path.join(_paths.PLUGIN_ROOT, "skills", "mr-size", "scripts", "mr_size.py")


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True, text=True).stdout.strip()


def write(root, path, text):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as handle:
        handle.write(text)


class MrSize(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        git(self.root, "init", "-q", "-b", "main")
        git(self.root, "config", "user.email", "t@example.com")
        git(self.root, "config", "user.name", "t")
        write(self.root, "README.md", "x\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "base")
        self.base = git(self.root, "rev-parse", "HEAD")

    def run_script(self, *extra):
        return subprocess.run([sys.executable, SCRIPT, self.root, self.base, *extra],
                              check=True, capture_output=True, text=True).stdout

    def test_splits_the_diff_into_logic_models_migrations_other_and_tests(self):
        write(self.root, "src/Shop/Pricing.cs",
              "namespace Shop;\ninternal sealed class Pricing\n{\n    public int Total(int a) => a;\n}\n")
        write(self.root, "src/Shop/PriceDto.cs",
              "namespace Shop;\npublic sealed class PriceDto\n{\n    public int Value { get; init; }\n}\n")
        write(self.root, "src/Shop/Migrations/20260101_Init.cs", "m\n")
        write(self.root, "src/Shop/appsettings.json", "{}\n")
        write(self.root, "tests/Shop.Tests/PricingTests.cs", "t\nt\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "change")

        line = self.run_script().strip()

        self.assertEqual(
            line,
            "Without tests: 4 files, +12/−0 (logic 1 file +5/−0, models and contracts 1 file +5/−0, "
            "EF migrations 1 file +1/−0, other 1 file +1/−0). Tests: 1 file, +2/−0.",
        )

    def test_verbose_lists_every_file_with_its_kind(self):
        write(self.root, "src/Shop/Pricing.cs", "internal sealed class Pricing\n{\n    public int Total() => 1;\n}\n")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "change")

        out = self.run_script("-v")

        self.assertIn("logic      +4/-0  src/Shop/Pricing.cs", out)


if __name__ == "__main__":
    unittest.main()
