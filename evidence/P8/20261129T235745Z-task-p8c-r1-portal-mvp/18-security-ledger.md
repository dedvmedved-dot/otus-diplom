# 18 — Security ledger (build + scans)

Scope: `portal` binary from source `4c09d6b4a85e2d021516244988f48b92eade7acf`,
Go 1.27.3, built as OCI `FROM scratch` image.

Gate rule (§8.10): 0 unaccepted CRITICAL/HIGH in app/deps/toolchain. Unfixed HIGH
requires Architect risk decision; Hermes does NOT self-accept. LOW/MEDIUM recorded
for completeness.

## Result

- **CRITICAL: 0**
- **HIGH: 9** (trivy, all in `golang.org/x/net v0.49.0` [7] + `golang.org/x/text v0.33.0` [2])
- **Reachable findings (govulncheck symbol-level): 10** — confirms the x/net + x/text
  HIGHs are CALLED (not merely imported), plus 1 stdlib finding.

## The 10 reachable findings (govulncheck v1.10.0)

| # | GO / CVE | Package (found → fixed) | Classification | Basis |
|---|---|---|---|---|
| 1 | GO-2026-6859 / CVE-2026-97054 | net/http@go1.27.3 → go1.27.4 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | Portal never calls `http.MaxBytesReader` (grep = 0) |
| 2 | GO-2026-6629 / CVE-2026-56851 | x/text v0.33.0 → v0.41.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | yaml/text parsing of K8s objects |
| 3 | GO-2026-6617 / CVE-2026-97032 | x/net v0.49.0 → v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | client-go HTTP/2 → apiserver |
| 4 | GO-2026-6612 / CVE-2026-78663 | x/net v0.49.0 → v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | client-go HTTP/2 → apiserver |
| 5 | GO-2026-6611 / CVE-2026-78669 | x/net v0.49.0 → v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | client-go HTTP/2 → apiserver |
| 6 | GO-2026-6610 / CVE-2026-78660 | x/net v0.49.0 → v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | client-go HTTP/2 → apiserver |
| 7 | GO-2026-6603 / CVE-2026-78659 | x/net v0.49.0 → v0.60.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | client-go HTTP/2 → apiserver |
| 8 | GO-2026-5970 / CVE-2026-56852 | x/text v0.33.0 → v0.39.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | text parsing of K8s objects |
| 9 | GO-2026-5026 / CVE-2026-39821 | x/net v0.49.0 → v0.57.0 | PRESENT_BUT_AFFECTED_FEATURE_UNUSED | Portal does not import x/net/idna directly; only hostname validation via stdlib |
| 10 | GO-2026-4918 / CVE-2026-33814 | x/net v0.49.0 → v0.53.0 | PRESENT_AND_REACHABLE_LOW_EXPOSURE | client-go HTTP/2 → apiserver |

Additional trivy HIGHs not separately traced by govulncheck (still embedded in binary):
- CVE-2026-25681, CVE-2026-27136, CVE-2026-78661 (x/net/html) → **PRESENT_BUT_AFFECTED_FEATURE_UNUSED** (no x/net/html import).

## Root cause

`golang.org/x/net v0.49.0` and `golang.org/x/text v0.33.0` are pinned transitive
dependencies of `k8s.io/client-go v0.36.2` (go.mod, frozen; `go get -u` and dep
upgrade are forbidden by §8.4/§1.5). The stdlib finding (go1.27.3 → go1.27.4) is a
toolchain patch-release gap; `GO_VERSION=1.27.3` is pinned by the lock.

## Disposition (Hermes — no self-acceptance)

- `VULNERABILITY_SECURITY_GATE = BLOCKED — ARCHITECT RISK DECISION REQUIRED`
- 0 CRITICAL. 9 HIGH (unfixed, pinned deps) + 1 stdlib (unused path). None fixable
  without a dependency/toolchain bump, which this task may not perform.
- LOW/MEDIUM (9 MEDIUM + 1 UNKNOWN from trivy): recorded for completeness; none
  gate-blocking on their own.
- No secrets found (trivy secret scan = 0).

Full raw outputs: `17-trivy.json`, `17-govulncheck.txt`.
