# secrets/

Everything in this folder except this README is git-ignored.

Normally this folder stays empty: the agent uses your own gcloud Application Default Credentials, mounted through `docker-compose.override.yml` (see [`docs/credentials.md`](../docs/credentials.md#vertex-ai-authentication-adc)).

Only if ADC is not an option:

| File | Used by | How to get it |
|---|---|---|
| `llm-service-account.json` | agent (Vertex AI), when no override is used | GCP console → IAM → Service Accounts → create key (role: Vertex AI User). Never commit or share it. |

The GitHub token is not a file: put it in `.env` as `GITHUB_TOKEN` (see `.env.example`).
