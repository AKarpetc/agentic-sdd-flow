import json
import os
import subprocess
import sys
import tempfile
import unittest

import _paths

SIZE = os.path.join(_paths.CORE_BIN, "size.py")
PACK = os.path.join(_paths.DOTNET_ROOT, "pack.json")
PLANS = os.path.join(_paths.REPO_ROOT, "tests", "fixtures", "size", "plans")


def touch(root, rel, text=""):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def plan_text(*files):
    lines = ["# Plan", "", "### Task 1: Change", "", "**Files:**"]
    lines += ["- %s: `%s`" % (label, path) for label, path in files]
    return "\n".join(lines) + "\n"


class SizeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.single = os.path.join(self.tmp.name, "single")
        touch(self.single, "Orders.sln")
        touch(self.single, "src/Orders.Api/Services/OrderService.cs", "class OrderService {}\n")
        self.multi = os.path.join(self.tmp.name, "multi")
        touch(self.multi, "catalog/Catalog.sln")
        touch(self.multi, "search/Search.sln")

    def run_size(self, *args, project_dir=None, pack=PACK):
        cmd = [sys.executable, SIZE, "--project-dir", project_dir or self.single, "--pack-manifest", pack, *args]
        return subprocess.run(cmd, capture_output=True, text=True)

    def size(self, *args, **kwargs):
        proc = self.run_size(*args, **kwargs)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def plan(self, *files):
        path = os.path.join(self.tmp.name, "plan-%d.md" % len(os.listdir(self.tmp.name)))
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(plan_text(*files))
        return path

    def fixture(self, name):
        return os.path.join(PLANS, name)


class WorkedExamples(SizeCase):
    """The worked examples of the dotnet-feature sizing reference, under the size.py thresholds."""

    def test_missing_order_404_is_quick(self):
        result = self.size("--plan", self.fixture("01-missing-order-404.md"))
        self.assertEqual(result["route"], "quick")
        self.assertFalse(result["ambiguous"])
        self.assertEqual(result["signals"]["files"], 1)
        self.assertEqual(result["signals"]["projects"], 1)
        self.assertTrue(result["signals"]["risk"]["publicEntry"])

    def test_customer_orders_total_is_mix(self):
        result = self.size("--plan", self.fixture("02-customer-orders-total.md"))
        self.assertEqual(result["route"], "mix")
        self.assertFalse(result["ambiguous"])
        self.assertEqual(result["signals"]["files"], 4)

    def test_cancel_order_is_standard(self):
        result = self.size("--plan", self.fixture("03-cancel-order.md"))
        self.assertEqual(result["route"], "standard")
        self.assertEqual(result["signals"]["files"], 8)
        self.assertTrue(result["signals"]["risk"]["store"])
        self.assertTrue(result["signals"]["risk"]["internalEntry"])
        self.assertFalse(result["signals"]["risk"]["contract"])

    def test_promotions_is_standard(self):
        result = self.size("--plan", self.fixture("04-promotions.md"))
        self.assertEqual(result["route"], "standard")
        self.assertEqual(result["signals"]["files"], 9)
        self.assertFalse(any(result["signals"]["risk"].values()))

    def test_search_over_grpc_is_deep(self):
        result = self.size("--plan", self.fixture("05-search-over-grpc.md"), project_dir=self.multi)
        self.assertEqual(result["route"], "deep")
        self.assertEqual(result["signals"]["projects"], 2)
        self.assertTrue(result["signals"]["risk"]["contract"])

    def test_archived_flag_is_deep(self):
        result = self.size("--plan", self.fixture("06-archived-flag.md"))
        self.assertEqual(result["route"], "deep")
        self.assertTrue(result["signals"]["risk"]["migration"])
        self.assertTrue(result["signals"]["risk"]["store"])


class Signals(SizeCase):
    def test_test_files_are_not_counted(self):
        result = self.size("--plan", self.plan(
            ("Modify", "src/Orders.Api/Services/OrderService.cs"),
            ("Create", "src/Orders.Api.Tests/OrderServiceTests.cs"),
            ("Create", "tests/Orders.Api.Tests/Builders/OrderBuilder.cs"),
            ("Create", "src/Orders.Api/OrderTestData.cs")))
        self.assertEqual(result["signals"]["files"], 1)

    def test_one_file_one_project_no_risk_is_quick_without_judgement(self):
        result = self.size("--plan", self.plan(("Modify", "src/Orders.Api/Services/OrderService.cs")))
        self.assertEqual((result["route"], result["ambiguous"]), ("quick", False))
        self.assertNotIn("candidates", result)

    def test_contract_hit_is_at_least_standard(self):
        result = self.size("--plan", self.plan(("Modify", "protos/orders.proto")))
        self.assertEqual(result["route"], "deep")
        self.assertTrue(result["signals"]["risk"]["contract"])

    def test_store_hit_is_standard(self):
        result = self.size("--plan", self.plan(("Modify", "src/Orders.Api/Data/OrdersDbContext.cs")))
        self.assertEqual(result["route"], "standard")

    def test_infra_hit_is_deep(self):
        result = self.size("--plan", self.plan(("Modify", "Dockerfile")))
        self.assertEqual(result["route"], "deep")
        self.assertTrue(result["signals"]["risk"]["infra"])

    def test_a_new_entry_point_raises_to_mix_an_edited_one_does_not(self):
        created = self.size("--plan", self.plan(("Create", "src/Orders.Api/Handlers/ShipOrderHandler.cs")))
        edited = self.size("--plan", self.plan(("Modify", "src/Orders.Api/Handlers/ShipOrderHandler.cs")))
        self.assertEqual((created["route"], edited["route"]), ("mix", "quick"))
        self.assertTrue(edited["signals"]["risk"]["internalEntry"])

    def test_files_in_two_solutions_are_deep(self):
        result = self.size("--plan", self.plan(
            ("Modify", "catalog/src/Catalog.Api/Search/SearchGateway.cs"),
            ("Modify", "search/src/Search.Api/Services/SearchService.cs")), project_dir=self.multi)
        self.assertEqual((result["signals"]["projects"], result["route"]), (2, "deep"))

    def test_a_files_block_ends_before_the_steps(self):
        plan = os.path.join(self.tmp.name, "steps-plan.md")
        with open(plan, "w", encoding="utf-8") as handle:
            handle.write("### Task 1: Cancel\n\n**Files:**\n- Modify: `src/Orders.Api/Domain/Order.cs`\n"
                         "- Test: `tests/Orders.Api.Tests/OrderTests.cs`\n\n"
                         "- [ ] **Step 1: Run `dotnet test --filter OrderTests`**\n\n"
                         "- [ ] **Step 2: Implement `Cancel()` in `src/Orders.Api/Domain/Cancel.cs`**\n\n"
                         "### Task 2: Ship\n\n**Files:**\n- Modify: `src/Orders.Api/Domain/Ship.cs`\n"
                         "- [x] **Step 1: Commit `src/Orders.Api/Domain/Other.cs`**\n")
        result = self.size("--plan", plan)
        self.assertEqual(result["signals"]["files"], 2, result["reasons"])

    def test_only_path_like_entries_count(self):
        result = self.size("--plan", self.plan(("Modify", "src/Orders.Api/Services/OrderService.cs"),
                                               ("Run", "dotnet build"), ("Modify", "Dockerfile")))
        self.assertEqual(result["signals"]["files"], 2)

    def test_a_plan_without_files_blocks_is_an_error_without_a_brief(self):
        path = os.path.join(self.tmp.name, "empty-plan.md")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("# Plan\n\nNothing here.\n")
        proc = self.run_size("--plan", path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no Files", proc.stderr)

    def test_no_plan_and_no_brief_is_an_error(self):
        proc = self.run_size()
        self.assertEqual(proc.returncode, 2)


class Ambiguity(SizeCase):
    def files(self, count):
        return [("Create", "src/Orders.Api/Services/Part%d.cs" % i) for i in range(count)]

    def test_counts_next_to_a_boundary_are_ambiguous(self):
        expected = {1: ("quick", False), 2: ("quick", True), 3: ("mix", True), 4: ("mix", False),
                    5: ("mix", True), 6: ("standard", True), 7: ("standard", False)}
        for count, (route, ambiguous) in expected.items():
            with self.subTest(files=count):
                result = self.size("--plan", self.plan(*self.files(count)))
                self.assertEqual((result["route"], result["ambiguous"]), (route, ambiguous))

    def test_an_ambiguous_result_names_the_two_neighbouring_routes(self):
        result = self.size("--plan", self.plan(*self.files(3)))
        self.assertEqual(result["candidates"], ["quick", "mix"])

    def test_a_risk_hit_that_decides_the_route_removes_the_ambiguity(self):
        result = self.size("--plan", self.plan(*self.files(2), ("Modify", "Dockerfile")))
        self.assertEqual((result["route"], result["ambiguous"]), ("deep", False))


class Brief(SizeCase):
    def test_paths_named_in_the_brief_are_checked_against_the_repository(self):
        result = self.size("--brief", "Make src/Orders.Api/Services/OrderService.cs and src/Missing/Nope.cs log less")
        self.assertEqual(result["signals"]["source"], "brief-paths")
        self.assertEqual(result["signals"]["files"], 1)
        self.assertEqual((result["route"], result["ambiguous"]), ("quick", False))

    def test_brief_without_paths_falls_back_to_keywords_and_is_ambiguous(self):
        result = self.size("--brief", "Add an Archived flag to orders with a migration and a backfill")
        self.assertEqual(result["signals"]["source"], "brief-keywords")
        self.assertIsNone(result["signals"]["files"])
        self.assertTrue(result["signals"]["risk"]["migration"])
        self.assertEqual(result["route"], "deep")
        self.assertFalse(result["ambiguous"], "deep has no route above it to doubt")

    def test_keywords_without_a_risk_hit_are_ambiguous_between_two_routes(self):
        result = self.size("--brief", "Make the order list log less")
        self.assertEqual((result["route"], result["ambiguous"], result["candidates"]), ("quick", True, ["quick", "mix"]))

    def test_a_risk_keyword_next_to_brief_paths_is_a_signal_and_an_ambiguity(self):
        result = self.size("--brief", "Add a migration for src/Orders.Api/Services/OrderService.cs")
        self.assertEqual(result["signals"]["source"], "brief-paths")
        self.assertTrue(result["signals"]["risk"]["migration"])
        self.assertEqual((result["route"], result["ambiguous"], result["candidates"]), ("quick", True, ["quick", "deep"]))

    def test_brief_is_read_from_a_file_with_at(self):
        path = os.path.join(self.tmp.name, "brief.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("Publish the new gRPC contract for orders\n")
        result = self.size("--brief", "@" + path)
        self.assertTrue(result["signals"]["risk"]["contract"])

    def test_the_plan_wins_over_the_brief(self):
        result = self.size("--plan", self.fixture("01-missing-order-404.md"),
                           "--brief", "Add a migration with a backfill")
        self.assertEqual((result["signals"]["source"], result["route"]), ("plan", "quick"))


class Cap(SizeCase):
    def test_cap_clamps_by_ladder_order_and_reports_the_original(self):
        result = self.size("--plan", self.fixture("06-archived-flag.md"), "--cap", "mix")
        self.assertEqual((result["route"], result["capped_from"]), ("mix", "deep"))

    def test_cap_above_the_route_changes_nothing(self):
        result = self.size("--plan", self.fixture("01-missing-order-404.md"), "--cap", "mix")
        self.assertEqual(result["route"], "quick")
        self.assertNotIn("capped_from", result)

    def test_a_light_cap_returns_the_highest_auto_route_below_it(self):
        result = self.size("--plan", self.fixture("03-cancel-order.md"), "--cap", "light")
        self.assertEqual((result["route"], result["capped_from"]), ("quick", "standard"))
        self.assertFalse(result["ambiguous"])

    def test_cap_collapses_an_ambiguity_above_it(self):
        result = self.size("--plan", self.plan(*[("Create", "src/A%d.cs" % i) for i in range(6)]), "--cap", "mix")
        self.assertEqual((result["route"], result["ambiguous"]), ("mix", False))

    def test_unknown_cap_is_rejected(self):
        proc = self.run_size("--plan", self.fixture("01-missing-order-404.md"), "--cap", "huge")
        self.assertEqual(proc.returncode, 2)


class Determinism(SizeCase):
    def test_three_runs_give_the_same_output(self):
        for name, project in (("03-cancel-order.md", self.single), ("05-search-over-grpc.md", self.multi)):
            with self.subTest(plan=name):
                outputs = {self.run_size("--plan", self.fixture(name), project_dir=project).stdout for _ in range(3)}
                self.assertEqual(len(outputs), 1)


class PackManifest(unittest.TestCase):
    def test_the_dotnet_pack_declares_the_sizing_and_tracing_keys(self):
        with open(PACK, encoding="utf-8") as handle:
            pack = json.load(handle)
        self.assertEqual(set(pack["risk"]),
                         {"contract", "migration", "store", "publicEntry", "internalEntry", "infra"})
        self.assertTrue(set(pack["riskKeywords"]) <= set(pack["risk"]))
        self.assertIn("**/*.Tests/**", pack["testGlobs"])
        self.assertIn("pattern", pack["acTag"])
        self.assertEqual(pack["maxParallel"], 3)
