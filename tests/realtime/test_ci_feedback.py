from pathlib import Path
import unittest

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


class FeedbackContract(unittest.TestCase):
    def test_review_restarts_all_affected_gates(self):
        for name in ("physical-c4", "realtime-safety", "web-physical-c4",
                     "sound-engine-boundary", "acoustic-analysis", "acoustic-data-registry",
                     "quick-feedback"):
            with self.subTest(workflow=name):
                text = (WORKFLOWS / f"{name}.yml").read_text()
                self.assertIn("ready_for_review", text)
                self.assertIn("converted_to_draft", text)
                self.assertIn("github.workflow }}-${{ github.event.pull_request.number || github.run_id", text)
                self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", text)
                if name == "quick-feedback":
                    self.assertNotIn("pull_request.draft", text)
                    self.assertNotIn("npm ci", text)
                else:
                    self.assertIn("github.event_name != 'pull_request' || !github.event.pull_request.draft", text)
                    self.assertIn("schedule:", text)

    def test_workspace_suite_has_one_owner(self):
        owners = [p.stem for p in WORKFLOWS.glob("*.yml")
                  if "run: cargo test --workspace" in p.read_text()]
        self.assertEqual(owners, ["realtime-safety"])
