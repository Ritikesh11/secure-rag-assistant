# Zero-out-of-pocket deployment preparation

Status on December 9, 2026: **Azure is not deployed**. The owner has no Azure
account yet. No resource group, registry, subscription or billable service was
created. A local Docker demo is the current deliverable. Use synthetic data only.

## Local Docker demo

Install a free engine (Colima on macOS or Docker Engine on Linux). Apple Silicon
uses `linux/arm64`; Azure Container Apps currently requires `linux/amd64`.
The image uses CPU-only PyTorch, a pinned Python image digest, exact Python
dependency constraints, a non-root user, baked embedding weights, and an HTTP
health check. Initialization seeds users only when explicitly configured and
indexes the synthetic corpus idempotently before starting Streamlit.

```bash
docker build --platform linux/arm64 -t secure-rag-assistant:fall-2026 .
docker run -d --name secure-rag-demo -p 127.0.0.1:8503:8501 \
  -e DEMO_MODE=true -e ANSWER_MODE=extractive secure-rag-assistant:fall-2026
docker inspect --format '{{.State.Health.Status}}' secure-rag-demo
docker logs secure-rag-demo
docker stop secure-rag-demo
```

On Homebrew, if Docker cannot discover buildx, invoke
`/opt/homebrew/lib/docker/cli-plugins/docker-buildx build --load` instead of
`docker build`. No Groq secret is needed for the extractive demo. To test live
answers, inject a new Free-plan key at **runtime**, never at build time. Do not
send the entire local `.env` file to a container or include it in an image.

For persistent local demo state, use a named volume with `-v rag-data:/data`.
Without that volume, deleting the container loses user/password changes,
uploads, logs and the generated Chroma index. A restart of the same container
keeps its writable layer; recreation does not. The 60 synthetic fixtures remain
in the image and are reindexed on startup.

The portfolio SQLite upgrade stores users and operational events in
`/data/assistant.sqlite3`. Existing `/data/users.json` and `/data/logs/*.csv` are
one-time import sources, not live mirrors. Keep the entire old `/data` before
upgrading an image, and see [SQLite migration and backups](../docs/SQLITE_PERSISTENCE.md).

The quality upgrade adds schema-6 review/quota tables and document metadata
sidecars. Preserve the database together with uploads and their adjacent
`*.metadata.json` files. Do not replace an existing data volume with seeded demo
state. Quota counters and the feedback review queue are also lost if ephemeral
storage is discarded.

Optional `RERANK_MODE=cross_encoder` needs additional pinned weights and CPU/RAM.
Those weights are not baked into the existing image and requests never download
them. Keep reranking off unless the cache has been explicitly provisioned and
tested. `ANSWER_FORMAT=evidence` enables source/quote validation for a supported
live model without adding a judge service. Set daily user/global limits to bound
attempted live calls, but keep Groq on Free: local limits are not billing controls.
The current quality increment has not been container-rebuilt or cloud-tested;
the local Docker daemon was not running during final verification.

## Azure gate

The old Azure Container Registry Basic commands were removed because that SKU
can incur charges. `python scripts/azure_preflight.py` performs read-only checks.
Do not run deployment commands until all of these are verified:

- An **Azure for Students** subscription is active with protected remaining
  credit. Do not convert it to pay-as-you-go or remove the spending limit.
- Subscription policies report spending protection `On`. Verify the actual
  offer and credit in the Azure portal; a friendly account name is not proof.
- Use **Container Apps Consumption**, minimum replicas 0, maximum replicas 1,
  one active revision. No dedicated workload, ACR Basic, private networking,
  paid vector service, persistent Azure Files, or Log Analytics workspace.
- Disable environment log destinations unless a protected free allowance is
  explicitly confirmed. A budget email is an alert, not a hard spending cap.
- Verify remaining subscription-level free compute/request grants. A single
  replica can still consume the monthly free allowance. Scale-to-zero is not
  a guarantee of zero charges, especially with an open Streamlit connection.

## Image, secrets and probes

Build the Azure image explicitly for x86-64:

```bash
docker build --platform linux/amd64 -t secure-rag-assistant:fall-2026-amd64 .
```

Prefer a **public GHCR package**, which GitHub documents as free. Confirm package
visibility; private-package quotas are different. Publishing needs GitHub
authorization and a final review. This project does not publish images
automatically. Tag with the tested commit, not `latest`.

`infra/containerapp.yaml` is a reviewable preparation template, not an executed
deployment. Replace the environment/image/admin placeholders and configure
`groq-api-key` and `bootstrap-admin-password` in Azure's secret configuration.
The app's startup uses `BOOTSTRAP_ADMIN_EMAIL` and
`BOOTSTRAP_ADMIN_PASSWORD` only if no user store exists; the password is hashed.
Use `DEMO_MODE=false` for public deployment. Never place secret values in YAML,
Git, Docker build arguments, screenshots or logs. Restrict ingress/authentication
appropriately before exposing real data; this prototype is not a production
identity service.

The template sets Consumption, one active revision, scale 0..1, 1 CPU/2 GiB,
HTTPS ingress on port 8501, and startup/readiness/liveness probes against
`/_stcore/health`. Validate the template with your account/API version before
applying it. No cloud validation is claimed without an account.

## Ephemeral cloud storage

Container Apps replicas can be replaced or scaled away. ChromaDB, uploaded files,
and the SQLite users/events database on unpersisted `/data` are then lost. The bootstrap secret
would recreate the initial admin when the store is lost. This is acceptable only
for a disposable synthetic demo. Export logs and retain source documents outside
the app before disposal. This phase deliberately does not add paid persistence.

## Free alternative

Streamlit Community Cloud is documented as free, but requires the owner's
GitHub/account authorization. Select Python 3.13 and `streamlit_app.py`, set
`DEMO_MODE=true` and `ANSWER_MODE=extractive` for a synthetic-only demonstration,
and run `python -m app.bootstrap --index` locally beforehand to understand startup.
Community Cloud does not execute the Docker entrypoint: app startup initializes
the sample index when the collection is empty. Its storage is also ephemeral
and its resource limits may be tight for local embeddings. No Community Cloud
deployment has been performed here.

## Sources checked December 9, 2026

- [Container Apps billing and free grants](https://learn.microsoft.com/en-us/azure/container-apps/billing)
- [Azure for Students credit and disablement](https://learn.microsoft.com/en-us/azure/cost-management-billing/manage/azurestudents-subscription-disabled)
- [Supported container architecture and probes](https://learn.microsoft.com/en-us/azure/container-apps/containers)
- [Public GitHub Packages billing](https://docs.github.com/en/packages/learn-github-packages/introduction-to-github-packages)
- [Streamlit Community Cloud](https://docs.streamlit.io/deploy/streamlit-community-cloud)
