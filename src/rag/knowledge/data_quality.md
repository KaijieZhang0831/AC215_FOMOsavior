# PyPI Measurement Break

PyPI download counts contain a known measurement change on August 24, 2026.

PyPI stopped counting some non-artifact metadata requests.

Download counts before and after this date are not directly comparable.

A query spanning this date should not interpret a discontinuity as a real
change in package usage without an explicit caveat.

# GH Archive Reliability

GH Archive event capture became unreliable after May 23, 2025.

Historical GH Archive event counts after that date should not be treated as
complete measurements of GitHub activity.

Current and recent repository state should instead rely on the GitHub API
where available.

# Missing Snapshot Days

Daily star and fork deltas are calculated between available snapshots.

If one or more collection days are missing, the observed delta is assigned
to the next available snapshot date.

Therefore, a large daily delta does not necessarily mean that all growth
occurred on that calendar day.

# Stars as a Proxy

GitHub stars are an attention signal, not a direct measure of software quality,
production adoption, reliability, or future success.

Questions asking for concepts such as "best project" or "highest quality"
cannot be answered from stars alone.
