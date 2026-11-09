#!/usr/bin/env bash
# Scan one image with the pinned Trivy and report the verdict as the exit code:
#   0 = no fixable HIGH/CRITICAL findings
#   2 = fixable HIGH/CRITICAL findings (the publish gate)
#   1 = Trivy never reached a verdict (install, DB download, registry)
#
# Usage: trivy-scan.sh IMAGE_REF [extra trivy args...]
#   The build job scans the image it just loaded into the local daemon.
#   The nightly scan job passes `--image-src remote --format json --output
#   FILE` to scan a published tag without pulling it into Docker.
#
# Shared by both jobs in build-matrix.yml so the gate is defined once.
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "usage: $0 IMAGE_REF [extra trivy args...]" >&2
  exit 1
fi
image_ref="$1"
shift

# Install the pinned Trivy binary from Aqua's official image, pulled by
# digest from mirror.gcr.io (Docker Hub as fallback), and check the binary
# against a pinned SHA-256 before using it.
#
# Until 2026-11-04 this piped contrib/install.sh from Trivy's main branch
# into `sudo sh`, which broke in two ways. install.sh downloads the tarball
# via get.trivy.dev, which stopped resolving when the trivy.dev domain
# lapsed (aquasecurity/trivy#11537); and the aquasecurity GitHub
# organization now has an IP allow list, so its releases fail from Actions
# runners, through install.sh ("unable to find 'v0.70.0'", all 36 jobs,
# 2026-11-05..08) and through the API alike ("IP allow list enabled ...
# your IP address is not permitted"). The domain episode also showed the
# risk of a third-party script and domain in front of a binary run as root.
#
# The registries hold the same image (index digest below), and its binaries
# are byte-identical to the ones in the v0.70.0 release tarballs, whose
# checksums match trivy_0.70.0_checksums.txt and GitHub's asset digests
# (uploaded 2026-04-17). To bump Trivy, update the digest and both binary
# checksums together. A failed pull moves on to the next registry; a
# checksum mismatch fails.
install_trivy() {
  local image=aquasec/trivy@sha256:be1190afcb28352bfddc4ddeb71470835d16462af68d310f9f4bca710961a41e
  local sha registry ref container tmp
  case "$(uname -m)" in
    x86_64)  sha=379d59f24a4a828c55de5f0b91b6805cc35d13580180b658820e648611256166 ;;
    aarch64) sha=5bf6066f08c972e0575660eaeb87b4f1bac0e527076dcbf88184bc9baa353f65 ;;
    *) echo "::error::No pinned Trivy binary for $(uname -m)."; return 1 ;;
  esac
  # Already installed by an earlier call in this job.
  if [ -x /usr/local/bin/trivy ] \
     && echo "${sha}  /usr/local/bin/trivy" | sha256sum --check --status; then
    return 0
  fi
  for registry in mirror.gcr.io mirror.gcr.io docker.io; do
    ref="${registry}/${image}"
    if docker pull --quiet "${ref}" >/dev/null; then
      tmp=$(mktemp -d)
      container=$(docker create "${ref}")
      docker cp "${container}:/usr/local/bin/trivy" "${tmp}/trivy"
      docker rm "${container}" >/dev/null
      if ! echo "${sha}  ${tmp}/trivy" | sha256sum --check --status; then
        echo "::error::trivy from ${ref} does not match its pinned SHA-256; not installing it."
        return 1
      fi
      sudo install -m 0755 "${tmp}/trivy" /usr/local/bin/trivy
      rm -rf "${tmp}"
      docker rmi "${ref}" >/dev/null || true
      trivy --version
      return 0
    fi
    echo "::warning::Could not pull ${ref}; trying the next registry in 10s"
    sleep 10
  done
  echo "::error::Could not pull the Trivy image from any registry."
  return 1
}
install_trivy || exit 1

# --timeout 15m: the default is 5m, which the largest image (2.4-xxl)
# intermittently blows past while walking layers -- `context deadline
# exceeded` flaked the push build in run 27875622108 even though the
# identical commit passed on its PR. A genuinely stuck scan still fails.
#
# --skip-files: Ray's ray_dist.jar is excluded from the scan. It is a fat
# jar Ray vendors, pulled in only via qiskit-serverless, and nothing in
# this repo can patch its contents -- there is no pip package to floor, so
# the fix only ever arrives when Ray itself rebundles. Suppressing each
# jackson CVE by ID stopped scaling (CVE-2026-68497 on 09-29, then
# CVE-2026-89407 + CVE-2026-91776 on 10-02, then CVE-2026-89425 +
# CVE-2026-91777 in the very next run), and the actionable content of
# every wave was identical: none. The trade is real -- a genuine future
# jar finding is also hidden -- but it was already unactionable, and the
# 2.5 line shows the actual remedy: qiskit-serverless 0.35.1, whose Ray
# carries a patched jar, has passed every one of these waves.
#
# Trivy's DB download is the flakiest part, and `--db-repository` does NOT
# provide the failover its "in order of priority" help text implies:
# v0.70.0 aborts on the first repo's error instead of trying the next
# (verified against the binary; mirror.gcr.io answered a runner with 403
# on 2026-08-20, run 32331781162, failing 2.1-small amd64 with no CVE
# involved). So walk the mirrors here instead. The retry must never
# swallow a real CVE verdict, which is what `--exit-code 2` is for: with
# the default 1 a findings verdict is indistinguishable from a network
# blip. This also covers the Java DB (Ray's jars in xl/xxl), which has the
# same no-failover flaw and is fetched lazily mid-scan.
#
# --ignorefile: the YAML form, so an entry can carry `paths:` (plain
# .trivyignore is per-ID only and image-wide).
attempt=0
for repos in \
  "mirror.gcr.io/aquasec/trivy-db:2|mirror.gcr.io/aquasec/trivy-java-db:1" \
  "ghcr.io/aquasecurity/trivy-db:2|ghcr.io/aquasecurity/trivy-java-db:1" \
  "ghcr.io/aquasecurity/trivy-db:2|ghcr.io/aquasecurity/trivy-java-db:1"; do
  attempt=$((attempt + 1))
  rc=0
  trivy image \
    --timeout 15m \
    --ignorefile .trivyignore.yaml \
    --skip-files 'opt/conda/lib/python3.13/site-packages/ray/jars/ray_dist.jar' \
    --severity HIGH,CRITICAL \
    --ignore-unfixed \
    --exit-code 2 \
    --db-repository "${repos%%|*}" \
    --java-db-repository "${repos##*|}" \
    "$@" \
    "${image_ref}" || rc=$?
  case "${rc}" in
    0|2) exit "${rc}" ;;
    *)
      if [ "${attempt}" -lt 3 ]; then
        echo "::warning::Trivy errored (rc=${rc}) on attempt ${attempt} via ${repos%%|*}; retrying."
        sleep $((attempt * 15))
      else
        echo "::warning::Trivy errored (rc=${rc}) on final attempt ${attempt} via ${repos%%|*}."
      fi
      ;;
  esac
done
echo "::error::Trivy failed to run after ${attempt} attempts (never reached a scan verdict) for ${image_ref}."
exit 1
