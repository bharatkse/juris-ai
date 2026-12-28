**Juris-AI** is an agentic legal assistant with retrieval over Indian legal acts: a FastAPI backend with streaming chat, multi-agent orchestration and hybrid vector + keyword retrieval.

### Run it

```bash
docker pull @IMAGE@:@VERSION@
```

The image is the API server only. It needs PostgreSQL with pgvector, and Redis by default; see the repository README for the full stack (`./setup.sh --install --mode dev`) and `services/juris-api/env.example` for configuration. Run migrations (`make alembic-upgrade`) before starting a new version.

### Artifacts

- Container image `@IMAGE@:@VERSION@` (also `:latest`), signed with cosign (keyless) and carrying a signed SPDX SBOM attestation
- `juris-ai-@VERSION@.spdx.json`: the signed SBOM, attached below

Verify the signature and SBOM: `docs/runbooks/release-process.md`, "Verifying an image".
