# Repository State

The repos view contains the latest known state of each tracked GitHub repository.

Important fields include repository ID, repository name, domain, programming language,
creation date, total stars, total forks, archived status, most recent push time,
and the timestamp of the latest snapshot.

The repository ID is the stable identifier. Repository names can change after renames
or ownership transfers.

# Daily Repository Metrics

The repo_daily_metrics view contains one row per repository per day when data is available.

The main metrics are:

- stars_new: change in star count since the previous available snapshot
- forks_new: change in fork count since the previous available snapshot
- pushes: number of GitHub PushEvents
- prs_merged: number of merged pull requests
- releases: number of published releases

Missing collection days can affect interpretation of daily deltas.

# Hacker News

The hn_stories table stores Hacker News stories associated with tracked repositories.

Important fields include title, URL, score, number of comments, posting time,
and fetch time.

# PyPI

The packages table maps a PyPI package name to a GitHub repository.

The pypi_daily_downloads table stores daily package download counts.

The deps_dependents table stores the number of dependent packages observed
for a package at a snapshot date.

# Data Breaks

The data_breaks table records known measurement changes or data-quality problems.

Any trend comparison crossing a known break date should check this table before
interpreting the result.