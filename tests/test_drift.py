#!/usr/bin/env python3
"""Tests for .github/scripts/drift.py, the nightly "would a rebuild change
anything?" check. stdlib unittest only, no network. Run with:
  python3 -m unittest discover tests
"""
import importlib.util
import os
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "drift", os.path.join(HERE, "..", ".github", "scripts", "drift.py"))
drift = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(drift)


class DriftTest(unittest.TestCase):
    def test_newer_and_missing_are_drift(self):
        resolved = {"qiskit": "2.6.4", "rustworkx": "0.17.1", "newdep": "1.0"}
        installed = {"qiskit": "2.6.3", "rustworkx": "0.17.1"}
        self.assertEqual(drift.drift(resolved, installed),
                         ["newdep: not in the image -> 1.0", "qiskit: 2.6.3 -> 2.6.4"])

    def test_older_resolution_is_not_drift(self):
        # The Dockerfile's floors upgrade e.g. urllib3 after the resolve,
        # so the image may be ahead of the plain resolution.
        self.assertEqual(drift.drift({"urllib3": "2.5.0"}, {"urllib3": "2.8.0"}), [])

    def test_versions_compare_numerically(self):
        self.assertEqual(drift.drift({"a": "1.10.0"}, {"a": "1.9.0"}), ["a: 1.9.0 -> 1.10.0"])
        self.assertEqual(drift.drift({"a": "2.0.0rc1"}, {"a": "2.0.0"}), [])

    def test_names_are_normalized(self):
        trivy = {"Results": [
            {"Type": "python-pkg", "Packages": [{"Name": "Qiskit_IBM.Runtime", "Version": "0.50.1"}]},
            {"Type": "ubuntu", "Packages": [{"Name": "libssl3", "Version": "3.0"}]},
        ]}
        installed = drift.installed_from_trivy(trivy)
        self.assertEqual(installed, {"qiskit-ibm-runtime": "0.50.1"})
        resolved = drift.resolved_from_pip(
            {"install": [{"metadata": {"name": "qiskit-ibm-runtime", "version": "0.50.1"}}]})
        self.assertEqual(drift.drift(resolved, installed), [])

    def test_strip_requirements(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "v", "2.6-xl"))
            with open(os.path.join(d, "v", "2.6-xl", "requirements.txt"), "w") as fh:
                fh.write("-r ../_xl-base.txt\nmthree~=3.0.0\nqiskit~=2.6.0\n"
                         "pkg @ git+https://example.org/pkg.git@abc\n")
            with open(os.path.join(d, "v", "_xl-base.txt"), "w") as fh:
                fh.write("scipy\nMthree==3.0.0\n")
            with open(os.path.join(d, "bw.txt"), "w") as fh:
                fh.write("# c\nmthree==3.0.0\npymatching==2.4.0; platform_machine == \"aarch64\"\n")
            skip = set(drift.source_built(os.path.join(d, "bw.txt")))
            self.assertEqual(skip, {"mthree"})
            dest = drift.strip_requirements(os.path.join(d, "v"), skip)
            with open(os.path.join(dest, "2.6-xl", "requirements.txt")) as fh:
                self.assertEqual(fh.read(), "-r ../_xl-base.txt\nqiskit~=2.6.0\n")
            with open(os.path.join(dest, "_xl-base.txt")) as fh:
                self.assertEqual(fh.read(), "scipy\n")

    def test_declared_follows_includes(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "2.6-xl"))
            with open(os.path.join(d, "2.6-xl", "requirements.txt"), "w") as fh:
                fh.write("# qiskit-comment~=1.0\n-r ../_xl-base.txt\n\nqiskit[all]~=2.6.0\n"
                         "qiskit-addon-aqc-tensor[aer]~=0.3.1; sys.platform != 'darwin'\n"
                         "Category_Encoders~=2.11.2  # why\nnotebook>=7\n")
            with open(os.path.join(d, "_xl-base.txt"), "w") as fh:
                fh.write("scipy\n")
            self.assertEqual(drift.declared(os.path.join(d, "2.6-xl", "requirements.txt")),
                             {"qiskit", "qiskit-addon-aqc-tensor", "category-encoders",
                              "notebook", "scipy"})


if __name__ == "__main__":
    unittest.main()
