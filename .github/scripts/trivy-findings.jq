# One line per fixable HIGH/CRITICAL finding in a Trivy JSON report
# (trivy-scan.sh --format json), for the nightly scan's log and the rc
# canary's report. Callers sort -u: a package can appear in several layers.
.Results[]? | .Target as $t | .Vulnerabilities[]?
| "\(.Severity) \(.VulnerabilityID) \(.PkgName) \(.InstalledVersion) -> \(.FixedVersion) (\($t))"
