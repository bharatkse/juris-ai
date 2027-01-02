# CHANGELOG


## v0.2.0 (2027-01-01)

### Bug Fixes

- Cache fail-open, error responses, retrieval eval gates, decision metrics
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- Configurable token quotas, clearer planner errors, and faster judge fallback
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- Count summarization usage, harden answer gate, fix RAG eval job
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- Enforce token usage tracking, upload limits, plan step cap, and retry scope
  ([#78](https://github.com/bharatkse/juris-ai/pull/78),
  [`49ddc3d`](https://github.com/bharatkse/juris-ai/commit/49ddc3dbd5b9290737642fcc5f7a41e783a60f4b))

- Patch image openssl CVEs, enforce mypy on push, pause release pipeline
  ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

- Reliability and idempotency fixes for approvals, usage, retrieval and planning
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **agentic**: Answer off-corpus questions and end every turn in a terminal state
  ([#93](https://github.com/bharatkse/juris-ai/pull/93),
  [`d5ad335`](https://github.com/bharatkse/juris-ai/commit/d5ad33503ea112ab58b83dbaf3da9a5e59eb0b7f))

- **agentic**: Bound agent LLM failover by the turn and graph deadlines, keep Groq's decision schema
  unchanged, and leave failover off by default
  ([#73](https://github.com/bharatkse/juris-ai/pull/73),
  [`9806c2a`](https://github.com/bharatkse/juris-ai/commit/9806c2acb7d58c75b6cecbfd75bbed74a0801382))

- **agentic**: Enforce final-answer integrity in chat responses
  ([#69](https://github.com/bharatkse/juris-ai/pull/69),
  [`98d8232`](https://github.com/bharatkse/juris-ai/commit/98d82322fd28642c2c671970b87628a9844136b9))

- **agentic**: Make off-corpus chats answer within Groq's token cap and the turn deadline
  ([#93](https://github.com/bharatkse/juris-ai/pull/93),
  [`d5ad335`](https://github.com/bharatkse/juris-ai/commit/d5ad33503ea112ab58b83dbaf3da9a5e59eb0b7f))

- **agentic**: Run a delegated agent's whole turn, including its tool calls, instead of passing its
  decision back as text ([#73](https://github.com/bharatkse/juris-ai/pull/73),
  [`9806c2a`](https://github.com/bharatkse/juris-ai/commit/9806c2acb7d58c75b6cecbfd75bbed74a0801382))

- **agentic**: Tell a delegated agent its own tools, not the parent's
  ([#73](https://github.com/bharatkse/juris-ai/pull/73),
  [`9806c2a`](https://github.com/bharatkse/juris-ai/commit/9806c2acb7d58c75b6cecbfd75bbed74a0801382))

- **agents**: Detect cut-off answers and mark them incomplete
  ([#122](https://github.com/bharatkse/juris-ai/pull/122),
  [`687feb6`](https://github.com/bharatkse/juris-ai/commit/687feb6fb07d196ba8b3d60699f199574d8a3c1f))

- **agents**: Don't propose a send that already went out
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **agents**: Keep the answer checks made before an approval
  ([#146](https://github.com/bharatkse/juris-ai/pull/146),
  [`ad54ef4`](https://github.com/bharatkse/juris-ai/commit/ad54ef44d277fc33c549f7a4b58825aa8569bc29))

- **agents**: Let drafted documents through the general-knowledge gate
  ([#113](https://github.com/bharatkse/juris-ai/pull/113),
  [`9e70803`](https://github.com/bharatkse/juris-ai/commit/9e708036c9ff8095af1d251eb537253e98cfc15c))

- **agents**: Search the library for drafts and redraft a rejected statute once
  ([#113](https://github.com/bharatkse/juris-ai/pull/113),
  [`9e70803`](https://github.com/bharatkse/juris-ai/commit/9e708036c9ff8095af1d251eb537253e98cfc15c))

- **api**: Bound GET /conversations offset and limit like the other lists
  ([#103](https://github.com/bharatkse/juris-ai/pull/103),
  [`8f29e5b`](https://github.com/bharatkse/juris-ai/commit/8f29e5b31759a163431d64c6eac58fa40fc179fb))

- **api**: Cap tokens per chat request and limit upload types
  ([#81](https://github.com/bharatkse/juris-ai/pull/81),
  [`fac9cb8`](https://github.com/bharatkse/juris-ai/commit/fac9cb854b9968ee7f2e226e17106ca643e4efa0))

- **api**: End the chat stream with an error event on any failure
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **api**: Error responses carry a code and client-safe message only
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **api**: Explicit CORS origins (S9) and HTTP client shutdown
  ([#99](https://github.com/bharatkse/juris-ai/pull/99),
  [`9c06eb1`](https://github.com/bharatkse/juris-ai/commit/9c06eb1fb029ec5d1d42798f9b94d2972ffbdd06))

- **api**: Explicit CORS origins; refuse "*" with credentials (S9)
  ([#99](https://github.com/bharatkse/juris-ai/pull/99),
  [`9c06eb1`](https://github.com/bharatkse/juris-ai/commit/9c06eb1fb029ec5d1d42798f9b94d2972ffbdd06))

- **api**: Generic message and request ID on server errors
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **api**: Require authentication and owner-scope GET/PATCH /users/{user_id}
  ([#77](https://github.com/bharatkse/juris-ai/pull/77),
  [`edcd40f`](https://github.com/bharatkse/juris-ai/commit/edcd40f6b5e449683f5c5abf7fad552b36a2679a))

- **api**: Tighten answer screening, error logs, chat permission and resume
  ([#143](https://github.com/bharatkse/juris-ai/pull/143),
  [`8ca50fb`](https://github.com/bharatkse/juris-ai/commit/8ca50fb89c4b85643451aaf0a91bc0b2fb2ea42b))

- **approvals**: Add HITL_RESUME_STALE_SECONDS setting
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Add IN_PROGRESS resume status for a lost claim
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Always tell the user about a message that was sent
  ([#146](https://github.com/bharatkse/juris-ai/pull/146),
  [`ad54ef4`](https://github.com/bharatkse/juris-ai/commit/ad54ef44d277fc33c549f7a4b58825aa8569bc29))

- **approvals**: Claim an action atomically with a conditional update
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Claim the action before resuming, refuse a retry that loses
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Keep each answer with the message it was given for
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- **approvals**: Never send an approved message twice
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **approvals**: Record a decision only while the approval is still waiting
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Refuse a concurrent second decision with 409 and the current status
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Refuse unknown parameters when retrying a resume
  ([#143](https://github.com/bharatkse/juris-ai/pull/143),
  [`8ca50fb`](https://github.com/bharatkse/juris-ai/commit/8ca50fb89c4b85643451aaf0a91bc0b2fb2ea42b))

- **approvals**: Require confirmation to retry a send that may have gone out
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Send nothing from a deleted conversation
  ([#128](https://github.com/bharatkse/juris-ai/pull/128),
  [`b1354e5`](https://github.com/bharatkse/juris-ai/commit/b1354e5d7637550cf87bfa28d5e5a80dbd6c3e83))

- **approvals**: Take over a stale claim only when the caller allows it
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **cache**: Fail open on Redis errors ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **chat**: Count summarization tokens and bound the call by the request deadline
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **chat**: Give the model the outcome of earlier sends
  ([#146](https://github.com/bharatkse/juris-ai/pull/146),
  [`ad54ef4`](https://github.com/bharatkse/juris-ai/commit/ad54ef44d277fc33c549f7a4b58825aa8569bc29))

- **chat**: Mark a disconnected turn cancelled under BaseHTTPMiddleware
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **chat**: Open the request quota and deadline before summarizing
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **ci**: Distinguish 'not found' from real API errors in release scripts
  ([#70](https://github.com/bharatkse/juris-ai/pull/70),
  [`9fb93c8`](https://github.com/bharatkse/juris-ai/commit/9fb93c86752f8777a46cc7a3a4c49a350aee10d4))

- **ci**: Make release job idempotent and fix sync-PR branch conflicts
  ([#67](https://github.com/bharatkse/juris-ai/pull/67),
  [`9fb01af`](https://github.com/bharatkse/juris-ai/commit/9fb01af50c8aae318547fcceb9eeaf390d6297cf))

- **ci**: Require release-PR source commit to be on develop
  ([#68](https://github.com/bharatkse/juris-ai/pull/68),
  [`eeab36b`](https://github.com/bharatkse/juris-ai/commit/eeab36b11c6864b432683d055fe0ec0ca8a4ae55))

- **ci**: Restore the required 'Backend Unit Tests with Coverage' check behind the RAG-mode matrix
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **config**: Report the build's version instead of a hard-coded 1.0.0
  ([#110](https://github.com/bharatkse/juris-ai/pull/110),
  [`fa66bcb`](https://github.com/bharatkse/juris-ai/commit/fa66bcb028cf46733e9ce3b9da0b8f92e1e5f4a5))

- **core**: Planning 503/504 keep their client-facing messages
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **deps**: Update vulnerable dependencies and drop unused ones
  ([#142](https://github.com/bharatkse/juris-ai/pull/142),
  [`4042fe2`](https://github.com/bharatkse/juris-ai/commit/4042fe248edb83fee25213d288ca7cfc95a1c7a0))

- **docker**: Apply Debian security updates in runtime image
  ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

- **docker**: Clear the image scan failures and keep settings-audit rows on cleanup
  ([#125](https://github.com/bharatkse/juris-ai/pull/125),
  [`344c4fc`](https://github.com/bharatkse/juris-ai/commit/344c4fc4d4e96f62e10c26bb3c0d2260e7d66ed7))

- **docker**: Drop dev tools from the image and patch vulnerable dependencies
  ([#125](https://github.com/bharatkse/juris-ai/pull/125),
  [`344c4fc`](https://github.com/bharatkse/juris-ai/commit/344c4fc4d4e96f62e10c26bb3c0d2260e7d66ed7))

- **evaluation**: Bound similarity by a timeout and report embedding failures
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **evaluation**: Flag answers whose embedding checks couldn't be scored
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **evaluation**: Warn and count a failover answer groundedness discards
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **execution**: Cap the graph timeout at the request's remaining deadline
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **guardrails**: Block an answer unless its verdict is a clear true or false
  ([#143](https://github.com/bharatkse/juris-ai/pull/143),
  [`8ca50fb`](https://github.com/bharatkse/juris-ai/commit/8ca50fb89c4b85643451aaf0a91bc0b2fb2ea42b))

- **guardrails**: Warn and count a failover answer the judge discards
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **hitl**: Refuse an approved send once its permission is gone
  ([#127](https://github.com/bharatkse/juris-ai/pull/127),
  [`a499c58`](https://github.com/bharatkse/juris-ai/commit/a499c583b3292c5fc29f1243daaab21f75d31143))

- **llm**: Add close_clients for shutdown ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Add LLMClient.aclose ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Close every client the resolver holds
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Close LLM clients in the lifespan shutdown
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Close the Groq SDK client ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Close the Ollama HTTP client ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Fit agent prompts to the provider's request cap and fail over fast
  ([#93](https://github.com/bharatkse/juris-ai/pull/93),
  [`d5ad335`](https://github.com/bharatkse/juris-ai/commit/d5ad33503ea112ab58b83dbaf3da9a5e59eb0b7f))

- **llm**: Judges reuse the shared resolver or build one once
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Low reasoning effort and sized timeouts for hosted reasoning models
  ([#112](https://github.com/bharatkse/juris-ai/pull/112),
  [`765451e`](https://github.com/bharatkse/juris-ai/commit/765451e8ace9ed1283a6be40ecfd48a0f9758856))

- **llm**: Low reasoning effort, sized timeouts and output cap for hosted reasoning models
  ([#112](https://github.com/bharatkse/juris-ai/pull/112),
  [`765451e`](https://github.com/bharatkse/juris-ai/commit/765451e8ace9ed1283a6be40ecfd48a0f9758856))

- **llm**: Mark the request when the failover model answers
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Pass the shared resolver to the groundedness judge
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Pass the shared resolver to the harmful-content judge
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Per-model output cap and truncation detection
  ([#112](https://github.com/bharatkse/juris-ai/pull/112),
  [`765451e`](https://github.com/bharatkse/juris-ai/commit/765451e8ace9ed1283a6be40ecfd48a0f9758856))

- **llm**: Record a key source on every client call; fallback tests
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **logging**: Log an error's type and code instead of its message
  ([#143](https://github.com/bharatkse/juris-ai/pull/143),
  [`8ca50fb`](https://github.com/bharatkse/juris-ai/commit/8ca50fb89c4b85643451aaf0a91bc0b2fb2ea42b))

- **make**: Build the API image in server-run and server-run-profile
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **memory**: Join digit groups in the content guard without a regex
  ([#106](https://github.com/bharatkse/juris-ai/pull/106),
  [`c453a75`](https://github.com/bharatkse/juris-ai/commit/c453a7518ab834cf1a983f0f9348a5d5a1994959))

- **messages**: Audit follow-ups for the messages rename
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **messaging**: Keep recipients and channels out of the logs
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **observability**: Add retrieval-mode and discarded-failover-answer counters
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **observability**: Keep content out of logs and traces
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **planning**: Add PLANNER_TIMEOUT_S setting ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Add PLANNING_TIMEOUT error code and HTTP 504 constant
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Add PlanningTimeoutError ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Bound the planner call by its timeout and the request deadline
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Pass PLANNER_TIMEOUT_S to the planner
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Restore the deadline with set() so a stream can close it
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Return 503 PLANNING_UNAVAILABLE on a local error with failover off (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **planning**: Return 503 PLANNING_UNAVAILABLE when both providers error
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **planning**: Start the request deadline before planning
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Add RetrievalUnavailableError ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Degrade hybrid retrieval around one failed component
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Report unavailable retrieval to the agent as non-evidence
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Wire rag_min_rerank_score and bound rerank and web search cost
  ([#93](https://github.com/bharatkse/juris-ai/pull/93),
  [`d5ad335`](https://github.com/bharatkse/juris-ai/commit/d5ad33503ea112ab58b83dbaf3da9a5e59eb0b7f))

- **rag-eval**: Evaluate full hybrid retrieval and fail on silent degradation
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **runtime**: Give the couldn't-verify answer when the gate can't score
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **runtime**: Skip the answer retry when the groundedness judge provider is down
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **scripts**: Add --mode, --min-pass-rate and --summary to the retrieval eval
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **scripts**: Correct embed_one call in retrieval comparison
  ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

- **scripts**: Form-encode Slack calls and name the installed bot in hints
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Keep settings-audit rows when cleaning up test users
  ([#125](https://github.com/bharatkse/juris-ai/pull/125),
  [`344c4fc`](https://github.com/bharatkse/juris-ai/commit/344c4fc4d4e96f62e10c26bb3c0d2260e7d66ed7))

- **scripts**: Resolve ingest_offline.sh input paths against the repo root
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **security**: Require authentication and gate messaging sends behind role and approval checks
  ([#77](https://github.com/bharatkse/juris-ai/pull/77),
  [`edcd40f`](https://github.com/bharatkse/juris-ai/commit/edcd40f6b5e449683f5c5abf7fad552b36a2679a))

- **test**: Eval agent decision and test case ([#90](https://github.com/bharatkse/juris-ai/pull/90),
  [`546333d`](https://github.com/bharatkse/juris-ai/commit/546333d8c3cff03c1e11503ebd8d2223063299bd))

- **test**: Give the RAG smoke fixture its own source ids and guard its cleanup
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **test**: Isolate no-evidence e2e tests from other tests' retrieval data
  ([#72](https://github.com/bharatkse/juris-ai/pull/72),
  [`9faeea5`](https://github.com/bharatkse/juris-ai/commit/9faeea5249911621e29d85c7c54854649593c86a))

- **tests**: Set llm.local.base_url in local-routing e2e tests (CI has no LLM_LOCAL_BASE_URL)
  ([#98](https://github.com/bharatkse/juris-ai/pull/98),
  [`0a07046`](https://github.com/bharatkse/juris-ai/commit/0a070460d999c15adb823c17e3a4fe798c610810))

- **usage**: Add usage_tally and failover marking to the usage meter
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Give UsageService a session factory for its writes
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Make UsageService.record idempotent, on its own session
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Record a request's tokens once per request id
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Record chat usage in a finally, including on disconnect
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Share one token quota across a request's usage scopes
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **usage**: Usage_warning on resumed approval turns
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **web**: A locked composer rechecks usage every minute and on focus
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **web**: AA wordmark accent, 16/32/48 favicon, brand README
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Chat errors show copy by code; hidden pages are real 404s
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: One modal shell for every dialog ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: One vertical scrollbar on the settings pages
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **web**: Pin the profile in the collapsed rail and fix sidebar overflow
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Send the first message from /app, one title per memory
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Settings back link, Help in the settings nav, no login toast
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Wrap inline code, pin the loading composer, align the library toggle
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **wiring**: Close the SearXNG and content-fetch HTTP clients at shutdown
  ([#99](https://github.com/bharatkse/juris-ai/pull/99),
  [`9c06eb1`](https://github.com/bharatkse/juris-ai/commit/9c06eb1fb029ec5d1d42798f9b94d2972ffbdd06))

- **wiring**: Pass the request timeout and shared LLM resolver to the orchestrator
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **wiring**: Wrap the Redis cache in FailOpenCache with short timeouts
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

### Build System

- **api**: Make openapi-dump writes the web client's spec; web-ci gates on it
  ([#104](https://github.com/bharatkse/juris-ai/pull/104),
  [`863ccb1`](https://github.com/bharatkse/juris-ai/commit/863ccb19a7fbd4e330f806384cfc1ba98a1bf5fc))

- **backend**: Declare anyio, Starlette's own range
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **make**: Add slack-test-check ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **make**: Add test-live-messaging ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

### Chores

- Git mv rag code into servers/rag_pipeline ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Git mv server to servers ([#95](https://github.com/bharatkse/juris-ai/pull/95),
  [`91d1ade`](https://github.com/bharatkse/juris-ai/commit/91d1adebeef37ebaa3ada98f6fbf8241311edaf5))

- Git mv servers to services ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Git mv servers/* into servers/backend ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- Git mv services/rag_pipeline to packages/rag and rename package to juris_rag
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Git mv services/tools/sandbox_mcp to services/mcp-sandbox-messaging
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Move backend into servers/backend ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- Overhaul .claude tooling — staging safety, docs sync, permissions
  ([#80](https://github.com/bharatkse/juris-ai/pull/80),
  [`bcb08c0`](https://github.com/bharatkse/juris-ai/commit/bcb08c09835f7bf0cb320993a8d903b10682939f))

- Rename server/ to servers/ ([#95](https://github.com/bharatkse/juris-ai/pull/95),
  [`91d1ade`](https://github.com/bharatkse/juris-ai/commit/91d1adebeef37ebaa3ada98f6fbf8241311edaf5))

- Update build and config paths for servers/ ([#95](https://github.com/bharatkse/juris-ai/pull/95),
  [`91d1ade`](https://github.com/bharatkse/juris-ai/commit/91d1adebeef37ebaa3ada98f6fbf8241311edaf5))

- Update build and config paths for servers/backend
  ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- **build**: Pyproject, lockfiles, Makefile, pre-commit, scripts
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **build**: Rag_pipeline package, path dependency, Makefile, pre-commit
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **ci**: Update workflows and release scripts for servers/
  ([#95](https://github.com/bharatkse/juris-ai/pull/95),
  [`91d1ade`](https://github.com/bharatkse/juris-ai/commit/91d1adebeef37ebaa3ada98f6fbf8241311edaf5))

- **ci**: Update workflows and release scripts for servers/backend
  ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- **ci**: Workflows and release scripts ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **ci**: Workflows for rag_pipeline ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **claude**: Add screen-recorder subagent for UI captures
  ([#82](https://github.com/bharatkse/juris-ai/pull/82),
  [`75ee151`](https://github.com/bharatkse/juris-ai/commit/75ee15198e9924b7b74e09dd12d30e8920f20869))

- **claude**: Add session rules and make the stop hook skip only listed docs
  ([#132](https://github.com/bharatkse/juris-ai/pull/132),
  [`b3d1777`](https://github.com/bharatkse/juris-ai/commit/b3d1777a1275d70a7abe17ce06adfeee580301c6))

- **claude**: Run test suites in parallel lanes
  ([#142](https://github.com/bharatkse/juris-ai/pull/142),
  [`4042fe2`](https://github.com/bharatkse/juris-ai/commit/4042fe248edb83fee25213d288ca7cfc95a1c7a0))

- **config**: List every Settings field in env.example
  ([#99](https://github.com/bharatkse/juris-ai/pull/99),
  [`9c06eb1`](https://github.com/bharatkse/juris-ai/commit/9c06eb1fb029ec5d1d42798f9b94d2972ffbdd06))

- **docker**: Build the server image from servers/ to include rag_pipeline
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **docker**: Repo-root build context and compose
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **docker**: Update compose and Docker contexts for servers/
  ([#95](https://github.com/bharatkse/juris-ai/pull/95),
  [`91d1ade`](https://github.com/bharatkse/juris-ai/commit/91d1adebeef37ebaa3ada98f6fbf8241311edaf5))

- **docker**: Update compose and Docker contexts for servers/backend
  ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- **docs**: Keep the phase 4 report local-only
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **env**: Document GROQ_SEND_RESPONSE_SCHEMA ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **gitignore**: Ignore the local roadmap and planning docs
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **lint**: Import-linter contracts for the rag_pipeline boundary
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **planning**: Add planner provider benchmark script
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **repo**: Ignore phase md file and git commit bash script
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **scripts**: Delete agent state with the test users
  ([#128](https://github.com/bharatkse/juris-ai/pull/128),
  [`b1354e5`](https://github.com/bharatkse/juris-ai/commit/b1354e5d7637550cf87bfa28d5e5a80dbd6c3e83))

- **test**: Remove empty integration test target
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **tools**: Reuse backend ruff config for servers/tools
  ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- **types**: Fix mypy errors in scripts/python/evaluate_rag_retrieval
  ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

- **web**: Update the API contract for the send switches
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

### Continuous Integration

- Gate image publish, tag and release behind ENABLE_RELEASE_PIPELINE
  ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

- Load the e2e models once, skip e2e when it can't matter, add e2e-gate
  ([#133](https://github.com/bharatkse/juris-ai/pull/133),
  [`ac0a4eb`](https://github.com/bharatkse/juris-ai/commit/ac0a4eb2c5f804a0e806b2e508e774b84f1e00fb))

- Pin runners to ubuntu-24.04 for python 3.11.9
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- Update smoke test case name ([#120](https://github.com/bharatkse/juris-ai/pull/120),
  [`54764b1`](https://github.com/bharatkse/juris-ai/commit/54764b11f0e244d0c42cb4cd997b4e747185498d))

- **rag-eval**: Create the app DB role before migrating
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **rag-eval**: Evaluate full hybrid retrieval with Redis and cached models
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **rag-eval**: Gate every retrieval mode on golden set v2
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **release**: Group generated release notes by PR category label
  ([#110](https://github.com/bharatkse/juris-ai/pull/110),
  [`fa66bcb`](https://github.com/bharatkse/juris-ai/commit/fa66bcb028cf46733e9ce3b9da0b8f92e1e5f4a5))

- **release**: Patch gate, force_minor, version consistency and grouped release notes
  ([#110](https://github.com/bharatkse/juris-ai/pull/110),
  [`fa66bcb`](https://github.com/bharatkse/juris-ai/commit/fa66bcb028cf46733e9ce3b9da0b8f92e1e5f4a5))

- **release**: Version consistency check, patch gate and force_minor
  ([#110](https://github.com/bharatkse/juris-ai/pull/110),
  [`fa66bcb`](https://github.com/bharatkse/juris-ai/commit/fa66bcb028cf46733e9ce3b9da0b8f92e1e5f4a5))

- **tests**: Run smoke and e2e against Postgres again, and on pull requests
  ([#118](https://github.com/bharatkse/juris-ai/pull/118),
  [`32b25af`](https://github.com/bharatkse/juris-ai/commit/32b25afb251d5f9b5ee373a12ffb855041e8debc))

- **tests**: Run smoke tests only after the merge
  ([#121](https://github.com/bharatkse/juris-ai/pull/121),
  [`ef3853a`](https://github.com/bharatkse/juris-ai/commit/ef3853a57cd5139f4185a45e429a2ff261eead44))

- **types**: Type-check scripts/ and enforce mypy on pre-push
  ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

### Documentation

- Add initial CHANGELOG.md ([#65](https://github.com/bharatkse/juris-ai/pull/65),
  [`7b8f6bb`](https://github.com/bharatkse/juris-ai/commit/7b8f6bb8d072607d1a8bd4763678adc6cb03bdba))

- Add the migration step to restoring a backup
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- Describe approvals, send limits and stopping sends
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- Describe auth, RBAC and HITL send behavior as built
  ([#77](https://github.com/bharatkse/juris-ai/pull/77),
  [`edcd40f`](https://github.com/bharatkse/juris-ai/commit/edcd40f6b5e449683f5c5abf7fad552b36a2679a))

- Describe how a sent message is reported ([#146](https://github.com/bharatkse/juris-ai/pull/146),
  [`ad54ef4`](https://github.com/bharatkse/juris-ai/commit/ad54ef44d277fc33c549f7a4b58825aa8569bc29))

- Describe the gateway audit, retention keys and tracing
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- Feature configuration, admin settings API and runtime settings rules
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- Fix stale paths, links and test counts ([#99](https://github.com/bharatkse/juris-ai/pull/99),
  [`9c06eb1`](https://github.com/bharatkse/juris-ai/commit/9c06eb1fb029ec5d1d42798f9b94d2972ffbdd06))

- Input screening, prompt roles and stored-memory controls
  ([#107](https://github.com/bharatkse/juris-ai/pull/107),
  [`17d2da3`](https://github.com/bharatkse/juris-ai/commit/17d2da31a80307c8d3da3d5fe1dbb081aae22882))

- MCP gateway and approved sends ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- Off-corpus answers, failed-turn handling and planner limits
  ([#93](https://github.com/bharatkse/juris-ai/pull/93),
  [`d5ad335`](https://github.com/bharatkse/juris-ai/commit/d5ad33503ea112ab58b83dbaf3da9a5e59eb0b7f))

- Paths and names ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Rag_pipeline README, rules and paths ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Reorganize docs by audience and fix links ([#100](https://github.com/bharatkse/juris-ai/pull/100),
  [`9b297db`](https://github.com/bharatkse/juris-ai/commit/9b297db9eb839bf95d6ca912534686c568af8e65))

- Rewrite the README for users, with logo and screenshots
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- Typed OpenAPI spec and how it reaches the web; fix stale capabilities claims
  ([#104](https://github.com/bharatkse/juris-ai/pull/104),
  [`863ccb1`](https://github.com/bharatkse/juris-ai/commit/863ccb19a7fbd4e330f806384cfc1ba98a1bf5fc))

- Update paths for servers/ ([#95](https://github.com/bharatkse/juris-ai/pull/95),
  [`91d1ade`](https://github.com/bharatkse/juris-ai/commit/91d1adebeef37ebaa3ada98f6fbf8241311edaf5))

- Update paths for servers/backend ([#96](https://github.com/bharatkse/juris-ai/pull/96),
  [`b1dc003`](https://github.com/bharatkse/juris-ai/commit/b1dc0039009fd7c593fa2bd58bb418f2c8c53ef8))

- Update pre-commit push docs ([#86](https://github.com/bharatkse/juris-ai/pull/86),
  [`eb8b029`](https://github.com/bharatkse/juris-ai/commit/eb8b02960169accbb4b9587adec986a5726c737e))

- **agentic**: Correct README drift found in the fix-plan audit
  ([#77](https://github.com/bharatkse/juris-ai/pull/77),
  [`edcd40f`](https://github.com/bharatkse/juris-ai/commit/edcd40f6b5e449683f5c5abf7fad552b36a2679a))

- **agentic**: Describe delegated turns run by DelegatedAgentRunner
  ([#73](https://github.com/bharatkse/juris-ai/pull/73),
  [`9806c2a`](https://github.com/bharatkse/juris-ai/commit/9806c2acb7d58c75b6cecbfd75bbed74a0801382))

- **agentic**: Document confirmed retries of stale sends
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **agentic**: Document resume claims and usage recorded however a request ends
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **agentic**: Document the conditional decision write
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **agentic**: Name TOKEN_QUOTA_PER_REQUEST ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **agentic**: Note the planner's failover in the flow diagram
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **agentic**: Summarization usage counts toward the request
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **agents**: Decision measurement metrics and log
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **agents**: Document discarded failover answers
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **agents**: Note the gate skips its retry when the judge is down
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: 503 PLANNING_UNAVAILABLE also with failover off (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Document 503 PLANNING_UNAVAILABLE and details in stream error events
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Document force and possibly_sent on the resume retry
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **api**: Document in_progress resumes, failed-request usage and 504 PLANNING_TIMEOUT
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **api**: Document one decision per approval and error details
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **api**: Document planner failover before a 504
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **api**: Name the renamed token quotas and the daily default
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Note the renamed quota variables (R13)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Request IDs and generic server-error messages
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **api**: Summarization in long conversations
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **claude**: Add on-demand rules for new backend features
  ([#142](https://github.com/bharatkse/juris-ai/pull/142),
  [`4042fe2`](https://github.com/bharatkse/juris-ai/commit/4042fe248edb83fee25213d288ca7cfc95a1c7a0))

- **claude**: List the backend feature rules and keep make's exit code
  ([#143](https://github.com/bharatkse/juris-ai/pull/143),
  [`8ca50fb`](https://github.com/bharatkse/juris-ai/commit/8ca50fb89c4b85643451aaf0a91bc0b2fb2ea42b))

- **config**: Describe the failover-off 503 in the planner settings (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **config**: Document planner failover, the 45 s timeout and keep-alive
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **config**: Document PLANNER_TIMEOUT_S and judge-only-Groq failover
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **config**: Say a stale send is repeated only when confirmed
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **core**: TEST_DB_URL is only the default test database
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **env**: Document PLANNER_UNAVAILABLE_RETRY_AFTER_S
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **env**: Document SUMMARIZATION_TIMEOUT_S ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **env**: Document the live messaging test variables
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **env**: Document TOKEN_QUOTA_PER_REQUEST and TOKEN_QUOTA_DAILY
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **env**: Mark the RATE_LIMIT_* quota names deprecated (R13)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **env**: PLANNER_UNAVAILABLE_RETRY_AFTER_S also applies with failover off (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **env**: Point the Slack test variables to the setup guide
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **env**: Show example values for the Slack test variables
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **env**: Tune quotas after 7 days with usage_percentiles.py --suggest
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **env**: Use a placeholder Slack test channel ID
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **evaluation**: Describe the no-retry path on a judge outage
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **evaluation**: The gate's embedding-outage path
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **exceptions**: Name TOKEN_QUOTA_PER_REQUEST in the quota error docstring
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **exceptions**: PlanningUnavailableError also covers failover off (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **llm**: Correct what startup refuses and what validate_url checks
  ([#119](https://github.com/bharatkse/juris-ai/pull/119),
  [`71c25b5`](https://github.com/bharatkse/juris-ai/commit/71c25b5f384704d6264e2181cb59a7298a4d30b6))

- **llm**: Name Google Gemini where data goes to a hosted provider
  ([#120](https://github.com/bharatkse/juris-ai/pull/120),
  [`54764b1`](https://github.com/bharatkse/juris-ai/commit/54764b11f0e244d0c42cb4cd997b4e747185498d))

- **llm**: Name TOKEN_QUOTA_PER_REQUEST in the generate() docstring
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **messages**: Message contract, turn lifecycle; last event names in tests
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **messaging**: Add Slack test workspace setup guide
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **messaging**: Describe the live messaging test setup and cases
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **messaging**: Link the Slack setup guide from the live test doc
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **planning**: Add the 503 path to the planner failover
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **planning**: Add the failover-off 503 path (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **planning**: Document the failover and warm-up
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Document the planner timeout ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Degraded-mode behaviour and eval results
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **rag**: Document degraded retrieval modes ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Evaluation modes and the CI retrieval gate
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **rag**: Note that the embedding cache fails open
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **rag**: Retrieval value check and per-mode eval gates
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **release**: Releasing checklist, bad-tag recovery, patch gate and version files
  ([#110](https://github.com/bharatkse/juris-ai/pull/110),
  [`fa66bcb`](https://github.com/bharatkse/juris-ai/commit/fa66bcb028cf46733e9ce3b9da0b8f92e1e5f4a5))

- **runtime**: Add the judge-outage branch to the gate diagram
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **runtime**: Unscored answers in the gate diagram
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **usage**: Name TOKEN_QUOTA_PER_REQUEST in the meter docstring
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

### Features

- Add endpoint to fetch a conversation's saved messages
  ([#79](https://github.com/bharatkse/juris-ai/pull/79),
  [`389aa7c`](https://github.com/bharatkse/juris-ai/commit/389aa7cbf66db9faa933e1a1b5da048bfa6912b3))

- Always tell the user what was sent ([#146](https://github.com/bharatkse/juris-ai/pull/146),
  [`ad54ef4`](https://github.com/bharatkse/juris-ai/commit/ad54ef44d277fc33c549f7a4b58825aa8569bc29))

- **agentic**: Fail agent LLM calls over to local Ollama when Groq is unavailable
  ([#73](https://github.com/bharatkse/juris-ai/pull/73),
  [`9806c2a`](https://github.com/bharatkse/juris-ai/commit/9806c2acb7d58c75b6cecbfd75bbed74a0801382))

- **agentic**: Give the agent its tool catalog and enforce tool safety
  ([#71](https://github.com/bharatkse/juris-ai/pull/71),
  [`a441e4e`](https://github.com/bharatkse/juris-ai/commit/a441e4e50eaabe6d0c10eef61afa51e079396892))

- **agentic**: Send untrusted prompt text as USER reference blocks; screen stored memories
  ([#107](https://github.com/bharatkse/juris-ai/pull/107),
  [`17d2da3`](https://github.com/bharatkse/juris-ai/commit/17d2da31a80307c8d3da3d5fe1dbb081aae22882))

- **agents**: Count decisions and rejected decisions
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **agents**: Count tool parameter rejections ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **agents**: Delete saved agent state with its conversation and send nothing from deleted chats
  ([#128](https://github.com/bharatkse/juris-ai/pull/128),
  [`b1354e5`](https://github.com/bharatkse/juris-ai/commit/b1354e5d7637550cf87bfa28d5e5a80dbd6c3e83))

- **agents**: Delete the saved agent state of deleted conversations
  ([#128](https://github.com/bharatkse/juris-ai/pull/128),
  [`b1354e5`](https://github.com/bharatkse/juris-ai/commit/b1354e5d7637550cf87bfa28d5e5a80dbd6c3e83))

- **agents**: Record decisions and rejections by cause
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **agents**: Stop the run when a send's outcome is unknown
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **api**: Admin settings API and GET /capabilities
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **api**: Include error details in the stream's error event
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Mark general-knowledge answers with answer_basis, not a sentence
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **api**: Message contract with deprecated event aliases (RN-B1)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **api**: Return an error's details in the response body
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **api**: Send an application error's headers
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Typed response models on all routes; archive 204 carries no body
  ([#104](https://github.com/bharatkse/juris-ai/pull/104),
  [`863ccb1`](https://github.com/bharatkse/juris-ai/commit/863ccb19a7fbd4e330f806384cfc1ba98a1bf5fc))

- **api**: Typed response models on all routes; web API types generated from the spec
  ([#104](https://github.com/bharatkse/juris-ai/pull/104),
  [`863ccb1`](https://github.com/bharatkse/juris-ai/commit/863ccb19a7fbd4e330f806384cfc1ba98a1bf5fc))

- **approvals**: Add a 409 error for a retry that needs confirmation
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Add force to the resume retry endpoint
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Limit how many messages can be sent
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- **audit**: Let admins read and search the recorded tool calls
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **auth**: Refresh_tokens table for rotation and reuse detection
  ([#103](https://github.com/bharatkse/juris-ai/pull/103),
  [`8f29e5b`](https://github.com/bharatkse/juris-ai/commit/8f29e5b31759a163431d64c6eac58fa40fc179fb))

- **auth**: Rotating refresh tokens with reuse detection
  ([#103](https://github.com/bharatkse/juris-ai/pull/103),
  [`8f29e5b`](https://github.com/bharatkse/juris-ai/commit/8f29e5b31759a163431d64c6eac58fa40fc179fb))

- **auth**: Rotating refresh tokens; bound conversation list pagination
  ([#103](https://github.com/bharatkse/juris-ai/pull/103),
  [`8f29e5b`](https://github.com/bharatkse/juris-ai/commit/8f29e5b31759a163431d64c6eac58fa40fc179fb))

- **authz**: Add recorded role changes and the first-admin command
  ([#127](https://github.com/bharatkse/juris-ai/pull/127),
  [`a499c58`](https://github.com/bharatkse/juris-ai/commit/a499c583b3292c5fc29f1243daaab21f75d31143))

- **authz**: Add the shared access policy and its engine
  ([#127](https://github.com/bharatkse/juris-ai/pull/127),
  [`a499c58`](https://github.com/bharatkse/juris-ai/commit/a499c583b3292c5fc29f1243daaab21f75d31143))

- **authz**: Decide with one access policy in the API and the MCP gateway
  ([#127](https://github.com/bharatkse/juris-ai/pull/127),
  [`a499c58`](https://github.com/bharatkse/juris-ai/commit/a499c583b3292c5fc29f1243daaab21f75d31143))

- **authz**: Lock global settings to admins ([#127](https://github.com/bharatkse/juris-ai/pull/127),
  [`a499c58`](https://github.com/bharatkse/juris-ai/commit/a499c583b3292c5fc29f1243daaab21f75d31143))

- **authz**: Require a role that may generate answers to run a turn
  ([#143](https://github.com/bharatkse/juris-ai/pull/143),
  [`8ca50fb`](https://github.com/bharatkse/juris-ai/commit/8ca50fb89c4b85643451aaf0a91bc0b2fb2ea42b))

- **authz**: Use one access policy for the API and MCP gateway, and lock settings to admins
  ([#127](https://github.com/bharatkse/juris-ai/pull/127),
  [`a499c58`](https://github.com/bharatkse/juris-ai/commit/a499c583b3292c5fc29f1243daaab21f75d31143))

- **chat**: Count requests refused by the per-request token quota
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **chat**: Heartbeat and progress events on the chat stream
  ([#113](https://github.com/bharatkse/juris-ai/pull/113),
  [`9e70803`](https://github.com/bharatkse/juris-ai/commit/9e708036c9ff8095af1d251eb537253e98cfc15c))

- **chat**: Provisional answer streaming, destructive-DB safeguards and routing benchmark
  ([#98](https://github.com/bharatkse/juris-ai/pull/98),
  [`0a07046`](https://github.com/bharatkse/juris-ai/commit/0a070460d999c15adb823c17e3a4fe798c610810))

- **chat**: Stream chat turns past the gateway limit and let drafted documents through
  ([#113](https://github.com/bharatkse/juris-ai/pull/113),
  [`9e70803`](https://github.com/bharatkse/juris-ai/commit/9e708036c9ff8095af1d251eb537253e98cfc15c))

- **chat**: Turn lifecycle behind chat.turn_lifecycle (MSG-1/2/3/5, R24)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **ci**: Add manual Cut Release workflow ([#68](https://github.com/bharatkse/juris-ai/pull/68),
  [`eeab36b`](https://github.com/bharatkse/juris-ai/commit/eeab36b11c6864b432683d055fe0ec0ca8a4ae55))

- **ci**: Publish pre-release GitHub Releases for rc tags
  ([#68](https://github.com/bharatkse/juris-ai/pull/68),
  [`eeab36b`](https://github.com/bharatkse/juris-ai/commit/eeab36b11c6864b432683d055fe0ec0ca8a4ae55))

- **config**: Add GROQ_SEND_RESPONSE_SCHEMA, off by default
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **config**: Add PLANNER_UNAVAILABLE_RETRY_AFTER_S
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **config**: Add SUMMARIZATION_TIMEOUT_S ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **config**: Add temporary RAG_ENABLED and ROUTING_LLM_PROVIDER debug flags
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **config**: Read old quota names at lowest priority and report them as deprecated (R13)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **config**: Rename token quotas to TOKEN_QUOTA_*, default daily 2M, require daily >= per-request
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **conversations**: Delete deleted chats for good after 30 days
  ([#130](https://github.com/bharatkse/juris-ai/pull/130),
  [`1c57143`](https://github.com/bharatkse/juris-ai/commit/1c57143542eea81e9eb2f9eb3f1c52b38228ec72))

- **conversations**: Remove deleted chats for good after 30 days
  ([#130](https://github.com/bharatkse/juris-ai/pull/130),
  [`1c57143`](https://github.com/bharatkse/juris-ai/commit/1c57143542eea81e9eb2f9eb3f1c52b38228ec72))

- **core**: Add a probe recording when the judge's provider is unavailable
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **core**: Add AppError.expose_message ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **core**: Add PLANNING_UNAVAILABLE and HTTP 503 constants
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **core**: Add request_id to the error body ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **crypto**: Add packages/crypto for the audit records
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **errors**: Let an application error carry structured details
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **evaluation**: Flag groundedness left unscored by a judge outage
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **evaluation**: Record judge calls the provider couldn't serve
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **exceptions**: Add PlanningUnavailableError (503, Retry-After)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **exceptions**: Let AppError carry response headers
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **execution**: Record tool and LLM calls per agent execution
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **guardrails**: Screen chat input for prompt attacks before planning
  ([#107](https://github.com/bharatkse/juris-ai/pull/107),
  [`17d2da3`](https://github.com/bharatkse/juris-ai/commit/17d2da31a80307c8d3da3d5fe1dbb081aae22882))

- **guardrails**: Screen chat input, send untrusted prompt text as USER, screen stored memories
  ([#107](https://github.com/bharatkse/juris-ai/pull/107),
  [`17d2da3`](https://github.com/bharatkse/juris-ai/commit/17d2da31a80307c8d3da3d5fe1dbb081aae22882))

- **iac**: Stream chat turns past the 29 s gateway limit
  ([#113](https://github.com/bharatkse/juris-ai/pull/113),
  [`9e70803`](https://github.com/bharatkse/juris-ai/commit/9e708036c9ff8095af1d251eb537253e98cfc15c))

- **llm**: Add a background warm-up of the local model that logs its duration
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Add a no-op LLMClient.warm_up ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Add Google Gemini as a provider ([#120](https://github.com/bharatkse/juris-ai/pull/120),
  [`54764b1`](https://github.com/bharatkse/juris-ai/commit/54764b11f0e244d0c42cb4cd997b4e747185498d))

- **llm**: Anthropic Claude client and provider
  ([#114](https://github.com/bharatkse/juris-ai/pull/114),
  [`2b55f20`](https://github.com/bharatkse/juris-ai/commit/2b55f2023769200dae00e9bf17e7c47f38af522c))

- **llm**: Anthropic Claude provider, Claude models with reasoning effort, and model settings UI
  ([#114](https://github.com/bharatkse/juris-ai/pull/114),
  [`2b55f20`](https://github.com/bharatkse/juris-ai/commit/2b55f2023769200dae00e9bf17e7c47f38af522c))

- **llm**: Claude models in the catalog with effort and output caps
  ([#114](https://github.com/bharatkse/juris-ai/pull/114),
  [`2b55f20`](https://github.com/bharatkse/juris-ai/commit/2b55f2023769200dae00e9bf17e7c47f38af522c))

- **llm**: Encrypted provider API keys, xAI client, per-request auth
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **llm**: Failover follows the primary's schema setting
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **llm**: Global provider keys and model list, local default, fail-closed guards
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **llm**: Groq client takes send_response_schema
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **llm**: Master key rotation CLI; user-settings flags on /capabilities
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **llm**: Model capabilities, reasoning effort, Grok budgets, Ollama error sanitizing
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **llm**: Optional narrower response schema for structured calls
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **llm**: Pass the keep-alive setting to the local client
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Per-provider extra headers, key-check URL and same-origin redirects
  ([#117](https://github.com/bharatkse/juris-ai/pull/117),
  [`c8853a0`](https://github.com/bharatkse/juris-ai/commit/c8853a0fe9b5f6dd3762d285962025913079dc9e))

- **llm**: Per-user LLM settings and provider keys, credential API
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **llm**: Routing and query LLM roles, per-call role resolution, sanitized provider errors
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **llm**: Runtime LLM roles, encrypted provider keys (global and per user), token quotas
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **llm**: Shared provider keys and model lists, local default, fail-closed guards, one role grants
  table ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **llm**: Warm the local model up and keep it loaded between calls
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Warm the local model up in the background at startup
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **mcp**: Add the MCP gateway and send approved messages at most once
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **mcp**: Call MCP servers through the gateway
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **mcp-gateway**: Add the gateway service ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **mcp-gateway**: Erase recorded content in time, rotate keys, verify
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **mcp-gateway**: Record every tool call before making it
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **mcp-gateway**: Record every tool call in an encrypted, tamper-evident audit
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **mcp-gateway**: Require a signed approval that works once
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- **mcp-gateway**: Signed approvals, send limits and a switch to stop sends
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- **mcp-gateway**: Switch sends off, and restore a backup safely
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- **memory**: Add, edit and clear-all memory, backend and web
  ([#106](https://github.com/bharatkse/juris-ai/pull/106),
  [`c453a75`](https://github.com/bharatkse/juris-ai/commit/c453a7518ab834cf1a983f0f9348a5d5a1994959))

- **messages**: Rename conversation_events to messages; turn lifecycle behind chat.turn_lifecycle
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **metrics**: Add juris_ai_answer_retries_skipped_total
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **metrics**: Add the similarity_unavailable retry-skip reason
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **metrics**: Add token quota rejection and 80% threshold counters
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **observability**: Agent decision and cache-unavailable metrics
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **observability**: Report the debug mode on every turn and at startup
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **orchestration**: Count turns answered by the generic fallback
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **orchestrator**: Expose request_deadline() for work before the turn
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **persistence**: Rename conversation_events to messages; message status (RN-C1, MSG-1)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **planning**: Add failover and keep-alive settings, planner timeout 45 s
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Fail over to a second provider within the request deadline
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: ROUTING_LLM_PROVIDER=local plans on the local model only
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **planning**: Tell the planner which tools each agent may use
  ([#73](https://github.com/bharatkse/juris-ai/pull/73),
  [`9806c2a`](https://github.com/bharatkse/juris-ai/commit/9806c2acb7d58c75b6cecbfd75bbed74a0801382))

- **planning**: Wire Groq as the planner's failover provider
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **privacy**: Record purges and use keyed hashes in the compliance log
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **rag**: Add SimilarityUnavailableError ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **rag**: Check the retrieval mode each eval query runs in
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **rag**: Measure search latency per eval mode
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **rag**: RAG_ENABLED=false builds no retriever, reranker or embedding model
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **scripts**: --dataset, latency and style report, --min-mrr gate
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **scripts**: Add --suggest with recommended quotas and past rejections
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Add a read-only token usage percentile report
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **scripts**: Add a Slack test setup check with per-error hints and a masked token
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Agent decision A/B harness with a token budget
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **settings**: Add system_settings and the runtime settings registry
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **settings**: Open settings to all users (temporary), quota reset, key storage capability
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **settings**: Runtime-switchable RAG and local routing
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **settings**: RuntimeSettingsService with TTL cache and LISTEN/NOTIFY
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **settings**: Switch RAG and local routing per turn without a restart
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **startup**: Warn once per deprecated quota variable with its new name and value (R13)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **tools**: Report rejected parameter names, never values
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **usage**: Add migration for the usage_request_records table
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Add UsageRequestRecord model, one row per recorded request
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Per-call token usage, daily and weekly token quotas
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **usage**: Register the UsageRequestRecord model
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Report the 80% daily quota crossing and count daily rejections
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **usage**: Return the day's token total from the recording upsert
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **web**: Add web ui support- #91
  ([`608b101`](https://github.com/bharatkse/juris-ai/commit/608b101d00fa391c39f151974a6bfc48277be7d4))

- **web**: Align the client with the API and a two-theme chat layout
  ([#92](https://github.com/bharatkse/juris-ai/pull/92),
  [`d742f4d`](https://github.com/bharatkse/juris-ai/commit/d742f4d67616fbdd7ddf8688a8c1a9cefa73aefe))

- **web**: Anthropic models and reasoning effort in model settings
  ([#114](https://github.com/bharatkse/juris-ai/pull/114),
  [`2b55f20`](https://github.com/bharatkse/juris-ai/commit/2b55f2023769200dae00e9bf17e7c47f38af522c))

- **web**: API types are aliases of the generated OpenAPI schemas
  ([#104](https://github.com/bharatkse/juris-ai/pull/104),
  [`863ccb1`](https://github.com/bharatkse/juris-ai/commit/863ccb19a7fbd4e330f806384cfc1ba98a1bf5fc))

- **web**: Brand, Matters, General information label, error hygiene and user README
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Chat layout with sidebar, centred column and a single scroll area
  ([#115](https://github.com/bharatkse/juris-ai/pull/115),
  [`d246d31`](https://github.com/bharatkse/juris-ai/commit/d246d319dee7b56c0271967b8f730a3edbdc467c))

- **web**: Consistent page layout, Chambers, tabbed settings, library/matters galleries and chat
  layout ([#115](https://github.com/bharatkse/juris-ai/pull/115),
  [`d246d31`](https://github.com/bharatkse/juris-ai/commit/d246d319dee7b56c0271967b8f730a3edbdc467c))

- **web**: Dashboard, appearance settings, no register toast
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: General information badge in place of the off-corpus sentence
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Juris·AI brand logo, wordmark and favicons for light and dark
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Layout and page fixes, dashboard, appearance settings, layout test suite
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Library gallery and matters layout
  ([#115](https://github.com/bharatkse/juris-ai/pull/115),
  [`d246d31`](https://github.com/bharatkse/juris-ai/commit/d246d319dee7b56c0271967b8f730a3edbdc467c))

- **web**: Rail mark expands the sidebar; history without date headings
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Read messages under their new API names (RN-B1)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **web**: Rename Dashboard to Chambers ([#115](https://github.com/bharatkse/juris-ai/pull/115),
  [`d246d31`](https://github.com/bharatkse/juris-ai/commit/d246d319dee7b56c0271967b8f730a3edbdc467c))

- **web**: Rename Projects to Matters ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Say when a deleted chat is gone and that memories are kept
  ([#130](https://github.com/bharatkse/juris-ai/pull/130),
  [`1c57143`](https://github.com/bharatkse/juris-ai/commit/1c57143542eea81e9eb2f9eb3f1c52b38228ec72))

- **web**: Say when a deleted chat's message may have been sent
  ([#128](https://github.com/bharatkse/juris-ai/pull/128),
  [`b1354e5`](https://github.com/bharatkse/juris-ai/commit/b1354e5d7637550cf87bfa28d5e5a80dbd6c3e83))

- **web**: Settings -> Models as provider and model dropdowns
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **web**: Settings -> Models for shared keys, the provider model lists and role picks
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **web**: Settings -> Models: own models and keys, defaults, allowed models
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **web**: Show what happened to an approved send
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **web**: Sidebar hotkey, accessible drawer and menus, failed/cancelled turns
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Sidebar logo row aligned with nav rows; mark-only rail
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Single-flight refresh, Secure session cookies, revoke on logout
  ([#103](https://github.com/bharatkse/juris-ai/pull/103),
  [`8f29e5b`](https://github.com/bharatkse/juris-ai/commit/8f29e5b31759a163431d64c6eac58fa40fc179fb))

- **web**: System settings page and capability-gated RAG UI
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **web**: Tabbed sections on the usage, models and system settings pages
  ([#115](https://github.com/bharatkse/juris-ai/pull/115),
  [`d246d31`](https://github.com/bharatkse/juris-ai/commit/d246d319dee7b56c0271967b8f730a3edbdc467c))

- **web**: Theme pass - shared Button variants, raw-colour lint, page parity
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **web**: Type scale from design tokens, icon size roles, lint guard
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Usage page, composer usage warning and lock, quota editor
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **web**: User-facing copy cleanup and hidden settings pages
  ([#108](https://github.com/bharatkse/juris-ai/pull/108),
  [`2b5d898`](https://github.com/bharatkse/juris-ai/commit/2b5d898d846ef261ad82b772a2eaed63e76f7d94))

- **wiring**: Pass GROQ_SEND_RESPONSE_SCHEMA to the Groq client
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **wiring**: Pass PLANNER_UNAVAILABLE_RETRY_AFTER_S to the planner
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

### Refactoring

- Move services/backend to services/juris-api
  ([#124](https://github.com/bharatkse/juris-ai/pull/124),
  [`3c0e72c`](https://github.com/bharatkse/juris-ai/commit/3c0e72c29d185ac615c7f0a4e102bea4d3c149da))

- Move to services/ and packages/ layout, rename RAG package to juris_rag
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **agentic**: Rename event IDs in DTOs, actions, compliance and memory (RN-A2)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **auth**: One role grants table; the role seeder adds missing defaults
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **llm**: Onboard providers and models from one spec file
  ([#117](https://github.com/bharatkse/juris-ai/pull/117),
  [`c8853a0`](https://github.com/bharatkse/juris-ai/commit/c8853a0fe9b5f6dd3762d285962025913079dc9e))

- **observability**: Message names in logs, drop span event.id (RN-B2, R25)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **persistence**: Rename ConversationEvent to Message in code (RN-A1)
  ([#101](https://github.com/bharatkse/juris-ai/pull/101),
  [`ddf9931`](https://github.com/bharatkse/juris-ai/commit/ddf993154c5d639d868c45bae39601341639f742))

- **rag**: Backend-owned embedding and retrieval contracts; RAG off imports no rag_pipeline
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Content sanitizer stays in the backend; ingestion gets it by injection
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Embedding cache port ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Explicit public API; the backend imports only that
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: FaithfulnessBackend protocol for the retrieval faithfulness metric
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Log through the standard library in rag_pipeline
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Metrics and tracing ports ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Move ResourceContextManager into rag_pipeline
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Persistence ports; the schema and queries stay in the backend
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Rag_pipeline's own errors, translated to the backend's in one place
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Rename the rag package to rag_pipeline
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Request-deadline port for the reranker
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: Update imports to juris_rag ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **usage**: Read the renamed TOKEN_QUOTA_* settings
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **web**: Shared page container and single page title
  ([#115](https://github.com/bharatkse/juris-ai/pull/115),
  [`d246d31`](https://github.com/bharatkse/juris-ai/commit/d246d319dee7b56c0271967b8f730a3edbdc467c))

### Testing

- Allow for a cold reranker in the abandoned-stream test
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- Each unit run gets its own database ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- Give the hung summarization test room for a slow machine
  ([#145](https://github.com/bharatkse/juris-ai/pull/145),
  [`ffd5e1c`](https://github.com/bharatkse/juris-ai/commit/ffd5e1cd29d432008230233d257d9c2db337eb86))

- Import and old-name regression guards for the restructure
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- Live messaging approval suite and quota tuning tools
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- Point TEST_DATABASE_URL at a per-run database
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- Quarantine tests by config while a debug flag is active
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- Requires_rag markers, both RAG modes in CI, runtime settings e2e
  ([#94](https://github.com/bharatkse/juris-ai/pull/94),
  [`0683cc8`](https://github.com/bharatkse/juris-ai/commit/0683cc8d717c4be37f11654cc15b72fda3858dbf))

- **agents**: Decision rejections are counted and logged by cause
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **api**: Any stream failure ends with an error event
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **api**: Byte-for-byte response goldens for all 28 routes
  ([#104](https://github.com/bharatkse/juris-ai/pull/104),
  [`863ccb1`](https://github.com/bharatkse/juris-ai/commit/863ccb19a7fbd4e330f806384cfc1ba98a1bf5fc))

- **api**: Cover error details in the response
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **api**: Send an error's headers with the response
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **api**: Server errors hide internals and carry the request ID
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **approvals**: Cover a decision that loses the race
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Cover concurrent approvals, retries and stale sends
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Cover concurrent approve and reject
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Cover confirming the retry of a stuck send
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Cover lost claims and resume usage recording
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **approvals**: Cover stale retries with and without confirmation
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **audit**: Look for the reason's words, not digits a timestamp can hold
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **auth**: Fix the seeder test helper's row tuple
  ([#111](https://github.com/bharatkse/juris-ai/pull/111),
  [`d236be3`](https://github.com/bharatkse/juris-ai/commit/d236be3ee4e2406dbd833fbb25690fdb99ee0c12))

- **cache**: Add the cache adapter test package
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **cache**: Cache errors and timeouts are misses, not failures
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **chat**: Count per-request quota refusals ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **chat**: Summarization runs under the request quota and deadline
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **chat**: Summarization usage, quota and time limit
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **config**: Cover quota defaults, env names and the daily >= per-request check
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **config**: Old quota names are used and reported, new names win (R13)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **core**: Cover the judge availability probe
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **docker**: Add Mailpit and the sandbox MCP server under the messaging-test profile
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: A judge outage returns the unverified answer without retrying
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Add the live messaging test package
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: An invalid plan returns the generic server-error message
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **e2e**: Both planner providers erroring gives 503 with Retry-After
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Chat turns with the reranker, embeddings or stores down
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **e2e**: Count delivered messages via Mailpit, IMAP or Slack history
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: Error bodies carry the request ID and no internals
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **e2e**: Failover off, a local error is 503 with Retry-After (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Keep the planner failover test's margin on slow CI runners
  ([#105](https://github.com/bharatkse/juris-ai/pull/105),
  [`a2aac30`](https://github.com/bharatkse/juris-ai/commit/a2aac300b0fd1a61fa27788f5507039e53934e0a))

- **e2e**: Let HITL helpers grant any send tool and leave the MCP hop real
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: Let the groundedness stub simulate a provider outage
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Live approval send cases for email and Slack
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: Lower the per-request quota before the daily one
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Pick MCP servers and delivery verifiers for live tests from env
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: Read live messaging variables from server/.env when not exported
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **e2e**: Run the planner timeout tests alone, marker timing
  ([#109](https://github.com/bharatkse/juris-ai/pull/109),
  [`8b4b286`](https://github.com/bharatkse/juris-ai/commit/8b4b286a2f8f568df10b2006c73cb56609913c2a))

- **e2e**: Stub the local model warm-up ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **e2e**: Summarization tokens are recorded, capped and time-bounded
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **e2e**: Use TOKEN_QUOTA_DAILY in the rate limit and quota test
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Use TOKEN_QUOTA_PER_REQUEST in the failed-request usage test
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: Use TOKEN_QUOTA_PER_REQUEST in the request quota tests
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **e2e**: With Redis down the cache is skipped and the answer verified
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **evaluation**: An unavailable similarity is reported, not raised
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **evaluation**: Cover reporting a discarded failover answer
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **evaluation**: Embedding failures and timeouts make similarity unavailable
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **evaluation**: Record provider outages, not other judge errors
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **evaluation**: Tell a judge outage from an unusable verdict
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **execution**: Cover the graph timeout under a request deadline
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **fixtures**: Create a per-run temp SQLite database
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **fixtures**: Use the run's own test database
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **guardrails**: Cover reporting a discarded failover answer
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Assert clients are closed on shutdown
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Assert the warm-up starts with the app
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Cover closing Groq, Ollama and resolver clients
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Cover judge resolver reuse ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Cover LLM clients closed on app shutdown
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Cover marking a fallback answer ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **llm**: Cover the local warm-up and keep-alive
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **main**: Log deprecated quota variables at startup (R13)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **mcp-gateway**: Wait past the failure cache before calling again
  ([#125](https://github.com/bharatkse/juris-ai/pull/125),
  [`344c4fc`](https://github.com/bharatkse/juris-ai/commit/344c4fc4d4e96f62e10c26bb3c0d2260e7d66ed7))

- **messaging**: Add a sandbox MCP server relaying send_message to SMTP and chat_postMessage to
  Slack ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **messaging**: Add the sandbox MCP server image
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **orchestrator**: A caller-opened request deadline bounds the turn
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **planning**: Both providers erroring is 503, any timeout 504
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **planning**: Cover a hung planner returning 504
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Cover failover wiring and the warm-up
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Cover planner failover end to end
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Cover planner failover, both failing and no time left
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Cover the planner timeout and deadline
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Cover the request deadline covering planning
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **planning**: Failover off, a local error is 503 and a timeout 504 (R18)
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **privacy**: Run the key setup script with the tests' own Python
  ([#131](https://github.com/bharatkse/juris-ai/pull/131),
  [`e927841`](https://github.com/bharatkse/juris-ai/commit/e92784127e7303fa6d11831ce2497108557470bd))

- **pytest**: Register the live_messaging marker
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **rag**: Add golden retrieval set v2, 60 cases
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **rag**: Cover every degraded retrieval mode
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **rag**: Golden set v2 is complete, labelled and keeps v1
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **rag**: Requires_rag applies to rag_pipeline's tests
  ([#97](https://github.com/bharatkse/juris-ai/pull/97),
  [`c679434`](https://github.com/bharatkse/juris-ai/commit/c67943473fafac4e7a3bbc188facaccf522bee4e))

- **rag**: The eval records each search's latency
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **rag**: The golden-set eval runs in the requested retrieval mode or fails
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **runtime**: An unscored answer is replaced without a retry
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **runtime**: No retry on a judge outage, retry on an unusable verdict
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **scripts**: Add the scripts test package ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Check form encoding and the bot name in the invite hint
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Cover the quota suggestion math
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Cover the Slack setup check with the Slack API mocked
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **scripts**: Decision A/B harness budget, abort and compare
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **scripts**: Eval exits on a degraded search and below the pass-rate gate
  ([#88](https://github.com/bharatkse/juris-ai/pull/88),
  [`b235234`](https://github.com/bharatkse/juris-ai/commit/b235234afdecc0ecec2243f9d1329f4aca24a86e))

- **tools**: Unavailable retrieval is reported as non-evidence
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **usage**: Cover disconnect mid-stream and between chunks
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Cover failed, refused, abandoned and repeated requests
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Cover once-per-request recording ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Cover the 80% crossing and the daily rejection counter
  ([#85](https://github.com/bharatkse/juris-ai/pull/85),
  [`eceb84f`](https://github.com/bharatkse/juris-ai/commit/eceb84fcedcbd9afef3861330d52beb1959568d1))

- **usage**: Cover the tally collecting every scope
  ([#83](https://github.com/bharatkse/juris-ai/pull/83),
  [`2fed149`](https://github.com/bharatkse/juris-ai/commit/2fed149d7539106496e24d5fbd1aa74ae609e4c8))

- **usage**: Enforce both quotas from the renamed settings
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))

- **usage**: Scopes under one request quota share it
  ([#87](https://github.com/bharatkse/juris-ai/pull/87),
  [`b3541f0`](https://github.com/bharatkse/juris-ai/commit/b3541f0a95bc9455546702920fe787e1e9f52012))

- **web**: Layout suite, screenshot baselines, web-check
  ([#102](https://github.com/bharatkse/juris-ai/pull/102),
  [`72f7552`](https://github.com/bharatkse/juris-ai/commit/72f75522add16720e85d1c21f0ce0519e25edd42))

- **web**: Wait for the approval card to show a retry's answer
  ([#123](https://github.com/bharatkse/juris-ai/pull/123),
  [`d6f3f56`](https://github.com/bharatkse/juris-ai/commit/d6f3f56ec52c6a46a7b6ecc811dfe15067c6bf4b))

- **wiring**: Build_cache wraps Redis in the fail-open cache
  ([#89](https://github.com/bharatkse/juris-ai/pull/89),
  [`c3828f2`](https://github.com/bharatkse/juris-ai/commit/c3828f2a564fcf34ee2bdd0c91622d448fe0810c))

- **wiring**: Pass the Retry-After setting to the planner
  ([#84](https://github.com/bharatkse/juris-ai/pull/84),
  [`fe07e18`](https://github.com/bharatkse/juris-ai/commit/fe07e18e73d203710a89181ec8da70c067033593))


## v0.1.0 (2026-09-24)

- Initial Release
