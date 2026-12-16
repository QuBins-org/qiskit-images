#!/usr/bin/env python3
"""Tests for .github/scripts/image-inputs.py against the repo's real
versions/ tree. stdlib unittest only. Run with:
  python3 -m unittest discover tests
"""
import importlib.util
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SPEC = importlib.util.spec_from_file_location(
    "image_inputs", os.path.join(ROOT, ".github", "scripts", "image-inputs.py"))
ii = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ii)

ALL = ["2.6-small", "2.6-xl", "2.6-xxl", "2.5-small", "2.5-xl", "2.5-xxl",
       "2.1-small", "2.1-xl", "2.1-xl-rise"]


class ImageInputsTest(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        os.chdir(ROOT)

    def tearDown(self):
        os.chdir(self.cwd)

    def test_inputs_follow_includes(self):
        self.assertEqual(ii.image_inputs("2.6-xxl"), [
            "Dockerfile", "docker", "versions/2.6-xl/requirements.txt", "versions/2.6-xxl",
            "versions/2.6-xxl/requirements.txt", "versions/_xl-base.txt"])

    def test_own_leaves_out_shared(self):
        self.assertEqual(ii.own_inputs("2.6-xxl"), [
            "versions/2.6-xl/requirements.txt", "versions/2.6-xxl",
            "versions/2.6-xxl/requirements.txt"])

    def test_touched(self):
        self.assertEqual(ii.touched(ALL, ["versions/_xl-base.txt"]),
                         ["2.6-xl", "2.6-xxl", "2.5-xl", "2.5-xxl", "2.1-xl", "2.1-xl-rise"])
        self.assertEqual(ii.touched(ALL, ["versions/2.1-xl/requirements.txt"]),
                         ["2.1-xl", "2.1-xl-rise"])
        self.assertEqual(ii.touched(ALL, ["versions/2.6-small/README.md"]), ["2.6-small"])
        # Universal inputs are the planner's business, not a touch.
        self.assertEqual(ii.touched(ALL, ["Dockerfile", "docker/x.sh", "README.md"]), [])

    def test_current_is_the_two_newest_minors(self):
        self.assertEqual(ii.current(ALL), ALL[:6])


if __name__ == "__main__":
    unittest.main()
