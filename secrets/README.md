# secrets/

Everything in this folder except this README is git-ignored.

Put here:

| File | Used by | How to get it |
|---|---|---|
| `llm-service-account.json` | agent (Vertex AI) | GCP console → IAM → Service Accounts → create key (role: Vertex AI User) |

The GitHub token is not a file: put it in `.env` as `GITHUB_TOKEN` (see `.env.example`).
