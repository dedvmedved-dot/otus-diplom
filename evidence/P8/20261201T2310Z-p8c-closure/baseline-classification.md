# Baseline: govulncheck symbol vs module; severity from CVE records

Source: https://vuln.go.dev/ID/{GO-ID}.json and https://cveawg.mitre.org/api/cve/{CVE-ID}. A module finding alone is not reachable in this scan. Missing severity is not LOW.

GO | CVE | Baseline reachability | CVSS (provider)
---|---|---|---
GO-2026-6859 | CVE-2026-97054 | reachable | CISA-ADP 5.9 MEDIUM
GO-2026-6629 | CVE-2026-56851 | reachable | CISA-ADP 7.5 HIGH
GO-2026-6617 | CVE-2026-97032 | reachable | CISA-ADP 7.5 HIGH
GO-2026-6612 | CVE-2026-78663 | reachable | CISA-ADP 9.1 CRITICAL
GO-2026-6611 | CVE-2026-78669 | reachable | CISA-ADP 7.5 HIGH
GO-2026-6610 | CVE-2026-78660 | reachable | CISA-ADP 7.5 HIGH
GO-2026-6603 | CVE-2026-78659 | reachable | CISA-ADP 7.5 HIGH
GO-2026-5970 | CVE-2026-56852 | reachable | CISA-ADP 7.5 HIGH
GO-2026-5026 | CVE-2026-39821 | reachable | CISA-ADP 9.6 CRITICAL; redhat-SADP 8.2 HIGH
GO-2026-4918 | CVE-2026-33814 | reachable | CISA-ADP 7.5 HIGH; redhat-SADP 7.5 HIGH
GO-2026-6866 | CVE-2026-97045 | not-reachable | CISA-ADP 6.1 MEDIUM
GO-2026-6860 | CVE-2026-78661 | not-reachable | CISA-ADP 7.5 HIGH
GO-2026-5942 | CVE-2026-46600 | not-reachable | CISA-ADP 7.5 HIGH
GO-2026-5030 | CVE-2026-27136 | not-reachable | CISA-ADP 6.1 MEDIUM
GO-2026-5029 | CVE-2026-25681 | not-reachable | CISA-ADP 6.1 MEDIUM
GO-2026-5028 | CVE-2026-25680 | not-reachable | CISA-ADP 6.5 MEDIUM
GO-2026-5027 | CVE-2026-42502 | not-reachable | CISA-ADP 6.1 MEDIUM
GO-2026-5025 | CVE-2026-42506 | not-reachable | CISA-ADP 6.1 MEDIUM
GO-2026-5024 | CVE-2026-39824 | not-reachable | CISA-ADP 3.3 LOW
