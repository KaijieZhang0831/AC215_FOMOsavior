#!/usr/bin/env bash
# Delete the app from GKE and the infrastructure scripts/deploy_gke.sh created: the same as
# `scripts/deploy_gke.sh destroy`. It shows the project, the Pulumi stack and what goes, and asks before it
# deletes anything. The bucket and its data, the images, the Cloud Run services of Milestone 4 and the
# training resources are never touched.
set -euo pipefail
exec "$(dirname "$0")/deploy_gke.sh" destroy "$@"
