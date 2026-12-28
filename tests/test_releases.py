"""scripts/releases.py against a fake GitHub."""
import contextlib
import importlib.util
import io
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("releases", ROOT / "scripts/releases.py")
releases = importlib.util.module_from_spec(spec)
spec.loader.exec_module(releases)

SHA = "a" * 40


class FakeGitHub:
    def __init__(self, tags=("v0.1.9", "v0.1.10"), ahead=("Fix a thing",), checks=("success",), package=None):
        self.tags, self.ahead, self.package = tags, ahead, package
        self.checks = list(checks) if isinstance(checks, list) else [checks]
        self.posts, self.slept = [], 0

    def get(self, path, raw=False):
        path = path.split("?")[0].split("/", 4)
        rest = path[4] if len(path) > 4 else ""
        if not rest:
            return {"default_branch": "main"}
        if rest == "tags":
            return [{"name": t} for t in self.tags]
        if rest == "commits/main":
            return {"sha": SHA}
        if rest.startswith("compare/"):
            return {"ahead_by": len(self.ahead), "commits": [{"commit": {"message": m}} for m in self.ahead]}
        if rest.startswith("contents/"):
            assert raw
            return {"version": self.package}
        if rest.endswith("/check-runs"):
            now = self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]
            return {"check_runs": [
                {"name": f"c{i}", "status": "in_progress" if c is None else "completed", "conclusion": c}
                for i, c in enumerate(now)]}
        raise AssertionError(rest)

    def post(self, path, body):
        self.posts.append((path, body))

    def sleep(self, seconds):
        self.slept += seconds


class Releases(unittest.TestCase):
    def run_it(self, fake, version="v0.1.11", repo="x", check=False):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            report, ok = releases.release(fake.get, fake.post, {repo: version}, check, sleep=fake.sleep)
        return "\n".join(report) + out.getvalue(), ok

    def refused(self, fake, why, **kw):
        text, ok = self.run_it(fake, **kw)
        self.assertFalse(ok)
        self.assertIn(why, text)
        self.assertEqual(fake.posts, [])

    def test_a_missing_version_is_tagged_on_the_default_branch(self):
        fake = FakeGitHub()
        text, ok = self.run_it(fake)
        self.assertTrue(ok)
        self.assertEqual(fake.posts, [("/repos/sharkops-io/x/git/refs", {"ref": "refs/tags/v0.1.11", "sha": SHA})])
        self.assertIn("after v0.1.10", text)
        self.assertIn("Fix a thing", text)

    def test_an_existing_tag_is_left_alone(self):
        fake = FakeGitHub()
        text, ok = self.run_it(fake, version="v0.1.10")
        self.assertTrue(ok)
        self.assertEqual(fake.posts, [])
        self.assertIn("Nothing to release", text)

    def test_a_stale_line_warns_and_does_nothing(self):
        fake = FakeGitHub()
        text, ok = self.run_it(fake, version="v0.1.9")
        self.assertTrue(ok)
        self.assertEqual(fake.posts, [])
        self.assertIn("::warning", text)

    def test_check_changes_nothing(self):
        fake = FakeGitHub(checks=(None,))
        text, ok = self.run_it(fake, check=True)
        self.assertTrue(ok)
        self.assertEqual((fake.posts, fake.slept), ([], 0))
        self.assertIn("would be released", text)

    def test_refusals(self):
        self.refused(FakeGitHub(), "not newer than v0.1.10", version="v0.1.8")
        self.refused(FakeGitHub(), "another form", version="0.1.11")
        self.refused(FakeGitHub(ahead=()), "nothing new")
        self.refused(FakeGitHub(checks=()), "no check has run")
        self.refused(FakeGitHub(checks=("success", "failure")), "failed on aaaaaaaa: c1")
        self.refused(FakeGitHub(checks=("success", "failure")), "failed on aaaaaaaa: c1", check=True)
        self.refused(FakeGitHub(checks=(None,)), "still running")

    def test_waits_for_running_checks(self):
        fake = FakeGitHub(checks=[(None,), (None,), ("success",)])
        _, ok = self.run_it(fake)
        self.assertTrue(ok)
        self.assertEqual((len(fake.posts), fake.slept), (1, 60))

    def test_npm_needs_the_same_package_version_and_gets_a_github_release(self):
        kw = {"repo": "shark-ng-table", "version": "8.2.0"}
        self.refused(FakeGitHub(tags=("8.1.0",), package="8.1.0"), "says 8.1.0, not 8.2.0", **kw)
        fake = FakeGitHub(tags=("8.1.0",), package="8.2.0")
        _, ok = self.run_it(fake, **kw)
        self.assertTrue(ok)
        self.assertEqual(fake.posts[0][0], "/repos/sharkops-io/shark-ng-table/releases")
        self.assertEqual(fake.posts[0][1]["target_commitish"], SHA)

    def test_one_refusal_does_not_stop_the_others(self):
        fake = FakeGitHub()
        with contextlib.redirect_stdout(io.StringIO()):
            _, ok = releases.release(fake.get, fake.post, {"a": "v0.1.1", "b": "v0.1.11"}, False)
        self.assertFalse(ok)
        self.assertEqual([p for p, _ in fake.posts], ["/repos/sharkops-io/b/git/refs"])

    def test_the_file_parses_and_bad_lines_do_not(self):
        self.assertIn("sharkops-universal", releases.parse(releases.FILE.read_text()))
        for bad in ("a: 1.2", "a: 01.2.3", "a:1.2.3", "a: 1.2.3 x", " a: 1.2.3", "a: 1.2.3\na: 1.2.4", "a: 1.2.3-rc.1"):
            with self.assertRaises(SystemExit, msg=bad):
                releases.parse(bad)


if __name__ == "__main__":
    unittest.main()
