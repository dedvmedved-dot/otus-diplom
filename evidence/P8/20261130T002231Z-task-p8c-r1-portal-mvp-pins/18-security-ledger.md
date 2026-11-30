# 18 — Security ledger (P8C #234 pin bump: merged ID, 0 unaccepted HIGH/CRITICAL)

Scope: `portal` binary from source `18d15a28ee3d9102e3611a6b540953059d2363d5`,
Go 1.27.4, x/net v0.62.0, x/text v0.43.0, built as OCI `FROM scratch` image.

Gate rule (§8.10): 0 unaccepted CRITICAL/HIGH in app/deps/toolchain. Hermes does
NOT self-accept residual risk. This ledger MERGES the trivy CVE set and the
govulncheck GO-ID set into one ID space (via OSV aliases) and records the
disposition per merged ID — including CVE-2026-46600, which the #231 ledger
omitted.

## Result (fresh scans this run)

- **Trivy (image, gobinary 45 pkgs): CRITICAL 0, HIGH 0, MEDIUM 0, LOW 0, UNKNOWN 0.**
  stdlib=v1.27.4, x/net=v0.62.0, x/text=v0.43.0 (verified in trivy output).
- **govulncheck v1.10.0 (go1.27.4): "No vulnerabilities found."** EXIT=0.
- Trivy secret scan: 0 secrets.

The 9 HIGH + 1 stdlib finding from #231 are all CLOSED by the minimal pin bump.

## Merged ID ledger (source: OSV alias map, retrieved 2026-11-30)

Columns: merged-ID (CVE) = GO-ID(s); affected package @ found-version -> fixed;
classification; disposition after bump.

| # | CVE (merged) | GO-ID | Package found -> fixed | Classification | After bump |
|---|---|---|---|---|---|
| 1 | CVE-2026-97054 | GO-2026-6859 | stdlib net/http go1.27.3 -> 1.27.4 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED (no MaxBytesReader) | FIXED (go1.27.4) |
| 2 | CVE-2026-56851 | GO-2026-6629 | x/text v0.33.0 -> v0.41.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.43.0) |
| 3 | CVE-2026-97032 | GO-2026-6617 | x/net v0.49.0 -> v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.62.0) |
| 4 | CVE-2026-78663 | GO-2026-6612 | x/net v0.49.0 -> v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.62.0) |
| 5 | CVE-2026-78669 | GO-2026-6611 | x/net v0.49.0 -> v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.62.0) |
| 6 | CVE-2026-78660 | GO-2026-6610 | x/net v0.49.0 -> v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.62.0) |
| 7 | CVE-2026-78659 | GO-2026-6603 | x/net v0.49.0 -> v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.62.0) |
| 8 | CVE-2026-56852 | GO-2026-5970 | x/text v0.33.0 -> v0.39.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.43.0) |
| 9 | CVE-2026-39821 | GO-2026-5026 | x/net/idna v0.49.0 -> v0.57.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |
| 10 | CVE-2026-33814 | GO-2026-4918 | x/net/http2 v0.49.0 -> v0.53.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | FIXED (v0.62.0) |
| 11 | **CVE-2026-46600** | GO-2026-5942 | x/net/dns/dnsmessage v0.49.0 -> v0.56.0 (stdlib fixed 1.26.6/1.27.0-rc.3) | PRESENT_BUT_NOT_REACHABLE (x/net/html/dns; no SVCB/HTTPS RR parsing path in Portal) | FIXED (v0.62.0 + go1.27.4) |
| 12 | CVE-2026-25681 | GO-2026-5029 | x/net/html v0.49.0 -> v0.55.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED (no x/net/html import) | FIXED (v0.62.0) |
| 13 | CVE-2026-27136 | GO-2026-5030 | x/net/html v0.49.0 -> v0.55.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |
| 14 | CVE-2026-78661 | GO-2026-6860 | x/net/html v0.49.0 -> v0.62.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |
| 15 | CVE-2026-97045 | GO-2026-6866 | x/net/html v0.49.0 -> v0.62.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |
| 16 | CVE-2026-25680 | GO-2026-5028 | x/net/html v0.49.0 -> v0.55.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |
| 17 | CVE-2026-42506 | GO-2026-5025 | x/net/html v0.49.0 -> v0.55.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |
| 18 | CVE-2026-42502 | GO-2026-5027 | x/net/html v0.49.0 -> v0.55.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | FIXED (v0.62.0) |

Note: rows 12–18 (x/net/html) were never reachable in the Portal binary (no
x/net/html import), but trivy counted them as HIGH at v0.49.0; they are recorded
for completeness and are all closed at v0.62.0.

## Root cause (from #231, now resolved)

`x/net v0.49.0` + `x/text v0.33.0` were transitive deps of `k8s.io/client-go
v0.36.2`. The minimal fix bumps ONLY x/net/x/text (plus their forced transitive
x/sys/x/sync/x/term) and the Go patch release — client-go is NOT mass-updated
(§8.4/§1.5 respected).

## Disposition

- `VULNERABILITY_SECURITY_GATE = CLEAN` — 0 CRITICAL, 0 HIGH, 0 unaccepted.
- No waiver required; no residual HIGH/CRITICAL to accept.
- Signing/attestation is a SEPARATE blocker (unchanged from #231): keyless
  identity SAN+CT not proven (#189/#223); release key §8.11 not available. The
  security gate no longer blocks on vulnerabilities.

Raw outputs: `17-trivy.json`, `17-govulncheck.txt`.
