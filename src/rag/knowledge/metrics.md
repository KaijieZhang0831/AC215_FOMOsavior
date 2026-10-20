# Star Growth

Star growth measures the increase in GitHub stars over a specified time window.

A question such as "Which projects grew fastest last month?" must specify
or infer a time window.

Absolute star growth and percentage star growth are different metrics.

Absolute growth:
stars_end - stars_start

Percentage growth:
(stars_end - stars_start) / stars_start

The agent should not treat these as interchangeable.

# Repository Activity

Repository activity can include:

- pushes
- merged pull requests
- releases
- recent push timestamps

The word "active" is ambiguous unless an activity definition and time window
have been specified.

If a user asks for the "most active" project without defining activity,
the system should request clarification.

# Popularity

Popularity is not a single metric.

Possible measures include:

- total GitHub stars
- recent star growth
- forks
- PyPI downloads
- dependent packages
- Hacker News attention

If a user asks for the "most popular" project without identifying a metric,
the system should request clarification.

# Trending

Trending refers to recent change rather than total historical popularity.

A project with fewer total stars may still be trending faster than a larger
project if its recent growth rate is higher.

The relevant time window must be included in the interpretation.