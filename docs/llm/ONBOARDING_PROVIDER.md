# Adding an LLM model or provider

Every provider and model is described in one file:
[`services/juris-api/src/config/llm_providers.yaml`](../../services/juris-api/src/config/llm_providers.yaml)
(the spec). The backend, the settings API and the web app read everything
from it, so nothing else names a provider or a model.

| You are adding | Files you change |
|---|---|
| A model on a provider we have | the spec |
| A provider with an OpenAI-compatible API | the spec, and its key's env var |
| A provider with its own API | the spec, its key's env var, and one adapter file |

In all three cases, also run the [checks](#checks-before-you-open-a-pr).

## Case 1: a model on a provider we have

Add an entry under the provider's `models`:

```yaml
      - id: grok-4.8              # the id the provider's API uses
        label: Grok 4.8           # optional; shown instead of the id
        reasoning_efforts: [low, medium, high]
        default_reasoning_effort: low
        context_window: 500000
        max_request_tokens: 200000
        max_output_tokens: 8192
        input_price_per_mtok: 2.0
        output_price_per_mtok: 10.0
```

Restart the API. At startup it fetches the provider's model list, checks the
model with one small structured call, and offers it in Settings → Models once
the check passes. "Refresh models" there, or `make llm-models-sync`, does the
same.

Good to know:

- **A provider's newer models can appear without an entry.** A provider
  without `catalog_only` offers every chat model it lists. Without an entry a
  model is sent no reasoning effort, shows no price, and gets a small default
  token budget, so add one before people rely on it.
- **Set `max_output_tokens` with room for reasoning.** Reasoning tokens count
  toward it, and an answer cut off at the cap fails.
- **The provider must list the model** for the key in use. If it doesn't, the
  model never appears.

## Case 2: a provider with an OpenAI-compatible API

1. Add an entry under `providers`:

   ```yaml
     - id: acme                   # lowercase, at most 32 characters; stored with usage
       label: Acme AI
       adapter: openai_compatible
       base_url: https://api.acme.example/v1
       api_key_env: ACME_API_KEY
       default_model: acme/large-1
       models_url: https://docs.acme.example/models
       planner_timeout_s: 30
       agent_budget_s: 50
       turn_deadline_s: 90
       models:
         - id: acme/large-1
           context_window: 200000
           max_output_tokens: 4096
   ```

2. Set `ACME_API_KEY` in the environment, or store the key in
   Settings → Models → API keys. Add the variable to
   `services/juris-api/env.example`, commented out. Never commit a key.
3. Restart. The provider appears in Settings → Models. Without a key it is
   listed as unavailable and everything else works as before.

If the API differs in small ways, use the adapter's options before writing
code:

| `options` | Default | Set it when |
|---|---|---|
| `max_tokens_param` | `max_tokens` | the API wants `max_completion_tokens` |
| `stream_include_usage` | `true` | the API sends a stream's usage without being asked |
| `retry_error_codes` | none | some 400 error codes mean "try again" |
| `token_cap_in_error` | `false` | a request over the token cap comes back as a 429 whose text states the limit |
| `auth_error_texts` | none | a bad key comes back as a 400: words from the provider's error message for it, at least 10 characters each, any case |
| `model_id_prefix` | none | the API puts something before the model ids it reports, such as `models/`: it is taken off |
| `merge_system_messages` | `false` | the API reads only one system message: ours are sent as one, in order. Not when the provider or any of its models has `structured_output: json_object` (refused at startup) |
| `api_path` | none | the URL's env var may hold the host alone: this path is added when it is missing |
| `send_response_schema` | `false` | agents should send their narrower decision schema (measure first) |

Two provider fields help as well:

```yaml
    extra_headers:                               # sent on every request
      X-Team: legal
    validate_url: https://api.acme.example/v1/me # what the key-check API asks
```

- **`extra_headers`** go on every request to the provider: chat, streaming, the
  model list and the key check. **They must never hold a secret:** the spec is
  in git. Startup catches only common key header names (`Authorization`,
  `x-api-key`, `x-goog-api-key` and the like), so a key under any other name
  gets through. It also refuses `Cookie`, `Host` and `Content-Type`, and any
  value that isn't text (quote numbers: `"3"`). If the adapter sets the same
  header, the adapter's value is sent.
- **`validate_url`** is currently used only by the key-check API
  (`POST /api/v1/settings/llm/keys/{provider}/test`), not when a key is saved in
  Settings: saving one fetches the model list. Without it the key check lists
  the models too. Set it when listing models works without a valid key, or isn't
  allowed for it. It gets a GET with the key, and any 2xx answer means the key
  works. It must be https and on the same host as `base_url` (or as the value
  of `base_url_env`, when set).

A key check says the key is wrong (`auth_failed`) only on a 401 or 403, or on
a 400 that matches `auth_error_texts`. A
timeout (`timeout`), a 5xx or an unreachable provider (`provider_error`) means
it couldn't be checked.

**Redirects** are followed only to the same scheme, host and port. Any other
redirect fails the call at once: neither the key nor the prompt is sent on, and
the log names only the target's host (`redirect_host`). If you see that, put
the address the provider moved to in `base_url`.

## Case 3: a provider with its own API

Write one adapter file in `services/juris-api/src/adapters/clients/llm/`. It is
found by itself: no import or registration elsewhere.

```python
@register_adapter("acme")
class AcmeClient(BaseLLMClient):
    options_model = AcmeOptions            # leave out when it has no options

    def _body(self, request, *, stream): ...             # our request as their JSON
    def _parse(self, payload, *, requested_model): ...   # their answer as ours
    def _parse_stream(self, events): ...                 # their stream events as chunks
    def _listed(self, payload): ...                      # their model list
```

`BaseLLMClient` (`http_client.py`) already does the rest: reading the key on
every call, timeouts, retries that respect `retry-after` and the turn's
deadline, closing the connection on cancellation, `extra_headers`, the key
check, refusing redirects to another host, error mapping that keeps
none of the provider's text, truncation errors, token logging, and putting the
reasoning effort where the spec says. Override a hook only where the API
differs: `_headers`, `_classify` (a status with a special meaning),
`_retry_status`, `_retry_at_once`, `_answer_text`, `_models_query`.

Then add the spec entry as in case 2, with `adapter: acme`, and give the
adapter a wire format in `test_provider_contract.py` (how its answer, stream
and error look), so the shared contract tests run against it. That test fails
until you do.

### Worked example: Anthropic

Claude's Messages API is not OpenAI-compatible, so it took two things.

**1. The adapter,** [`anthropic.py`](../../services/juris-api/src/adapters/clients/llm/anthropic.py),
registered as `anthropic`. It holds only what is particular to that API:

- system messages go in a separate `system` field;
- `max_tokens` is always sent;
- the JSON schema is adapted to the subset Anthropic accepts;
- `x-api-key` and `anthropic-version` headers;
- its own stream events and stop reasons.

**2. The spec entry:**

```yaml
  - id: anthropic
    label: Anthropic
    adapter: anthropic
    base_url: https://api.anthropic.com
    base_url_env: ANTHROPIC_BASE_URL
    api_key_env: ANTHROPIC_API_KEY
    key_entry: false                               # key from the server only
    catalog_only: true                             # offer only the models below
    default_model: claude-sonnet-5-6
    default_model_env: ANTHROPIC_MODEL
    models_url: https://platform.claude.com/docs/en/about-claude/models/overview
    reasoning_effort_param: output_config.effort   # where the effort goes
    planner_timeout_s: 30
    agent_budget_s: 50
    turn_deadline_s: 90
    options_env:
      prompt_caching: ANTHROPIC_PROMPT_CACHING
    models:
      - id: claude-sonnet-5-6
        reasoning_efforts: [low, medium, high, xhigh, max]
        default_reasoning_effort: low
        input_price_per_mtok: 2.0
        output_price_per_mtok: 10.0
        context_window: 1000000
        max_request_tokens: 100000
        max_output_tokens: 16384
```

No change to wiring, the resolver, the settings API or the web app.

## Field reference

**Provider**

| Field | Default | Meaning |
|---|---|---|
| `id`, `label` | required | the stored id; the name people see |
| `adapter` | `openai_compatible` | a registered adapter name |
| `base_url`, `base_url_env` | required, none | the API's URL; an env var that replaces it |
| `api_key_env` | none | the env var holding the key; a key stored in Settings wins over it |
| `needs_key` | `true` | `false`: called without a key |
| `counts_toward_quota` | `true` | `false`: calls don't use up a user's token quota; set it for a provider you host yourself |
| `key_entry` | `true` | `false`: the key can't be entered in Settings |
| `default_model`, `default_model_env` | required, none | the model of a role that names none; an env var that replaces it |
| `models_url` | required | the provider's page of model ids |
| `catalog_only` | `false` | offer only the models in the spec |
| `hint` | none | one line shown beside the provider in Settings |
| `planner_timeout_s`, `agent_budget_s`, `check_timeout_s`, `turn_deadline_s` | 30, 50, 10, 90 | time limits; see [Provider timeouts](../../services/juris-api/docs/configuration.md#provider-timeouts) |
| `extra_headers` | none | headers sent on every request; text values, never a secret |
| `validate_url` | the model list | the https URL a key check GETs, on `base_url`'s host |
| `http` | the `LLM_HTTP_*` settings | its own `connect_s`, `read_s`, `stream_idle_s` |
| `structured_output` | `json_schema` | `json_object`: the API only promises JSON, so the schema goes in the prompt. One model can differ: set it on the model |
| `streaming` | `true` | `false`: the answer arrives whole |
| `reasoning_effort_param` | `reasoning_effort` | where the effort goes in the request, as a dotted path |
| `options`, `options_env` | none | the adapter's options; env vars that replace them |

**Model**

| Field | Default | Meaning |
|---|---|---|
| `id`, `label` | required, the id | the provider's id; the name people see |
| `context_window`, `max_output_tokens` | required | token limits |
| `max_request_tokens` | the whole window | the most prompt tokens one request may carry |
| `enabled` | `true` | `false`: never offered |
| `roles` | both | `routing` (planning), `query` (answers) |
| `supports_structured_output` | `true` | both roles need it |
| `structured_output` | the provider's | how this model is asked for JSON: `json_schema` or `json_object` |
| `reasoning_efforts`, `default_reasoning_effort` | none | the efforts it takes; the one used when nobody chose |
| `reasoning` | follows `reasoning_efforts` | it reasons, whether or not it takes an effort |
| `input_price_per_mtok`, `output_price_per_mtok` | none | USD per million tokens, shown in the picker |
| `cost_gated` | `false` | users can't pick it until `LLM_COST_GATED_MODELS_ENABLED` |
| `budget_only` | `false` | only its token limits are recorded |

`local` is a reserved id: the provider without a key that every role falls
back to.

`LLM_PROVIDERS_FILE` points the server at another spec file.

## When something is wrong

The server refuses to start and says where the mistake is:

```text
LLM provider spec .../llm_providers.yaml: providers.acme.turn_deadline: Extra inputs are not permitted
LLM provider 'acme': unknown adapter 'acmee' (known: anthropic, ollama, openai_compatible).
```

It refuses a misspelt field, an unknown adapter or adapter option, an agent
budget longer than the turn, a hosted turn over 180 s, a duplicate id, a
default model that isn't listed, an `extra_headers` entry with a common key
header name, and a `validate_url` on another host. A missing key is not a mistake: that provider
is off and startup carries on.

## Checks before you open a PR

```bash
make test-unit TARGET=adapters/clients/llm   # the contract tests, for every provider
make test-unit TARGET=config
make test-unit TARGET=wiring
make lint type-check
```

- `test_llm_provider_goldens.py` records what each existing provider is sent,
  and its timeouts and role settings. Adding a model or provider doesn't touch
  it. If it fails for one you didn't mean to change, fix the change, not the
  golden.
- `test_no_provider_literals.py` fails when a provider or model id appears in
  code outside the spec, the adapters and the tests.
- With a real key, run `make llm-models-sync`, then ask a question with the new
  model as the answer model.

### Required for every new model: does a long answer arrive whole?

An API can cut a long text inside a JSON reply and still report a normal finish,
so no error shows it. Groq's `qwen/qwen3.8-27b` ends every text field at about
496 characters with `json_schema`; as plain text the same answer is complete.
Check each model you add, also for a provider we already have.

With a real key and public text only, through our client and the real agent
prompt and schema (`AgentDecision`), ask for something long, such as every act
listed in section 43(a) to (j) of the IT Act with an explanation of each. Do it
twice. It passes when, both times:

- the answer is **over 2,000 characters** (a shorter one proves nothing);
- nothing is cut: every item is there and the last sentence is finished;
- the reply fits the schema at the first attempt, and `finish_reason` is `stop`.

If the model will also plan, check a planner reply with one step instruction
over 500 characters in the same way.

If text is cut, try `structured_output: json_object` on the model and run the
whole check again, tool calls included. That mode doesn't make the API follow
our schema, so also look for replies that are valid JSON of the wrong shape. If
it still fails, limit the model with `roles`, or leave it out. Put the lengths
and finish reasons in the PR.

### Required for a new provider: does it read the whole prompt?

Our prompts have several system messages. An API can drop some of them without
an error, and the reply can still fit the schema: the model then answers without
our instructions or its tool list. **A reply that passes the schema is not
enough.** With a real key and made-up text, through our client:

1. **Marker words.** Send three system messages, each asking for a different
   word in the reply. All three words must come back.
2. **Token counts.** Send a real planner prompt and a real agent prompt. Compare
   the prompt tokens the provider reports with `count_tokens()`
   (`agentic/agents/prompts/token_budget.py`) over the messages sent.
   `estimate_tokens()` adds a safety margin, so don't compare with that one. A
   count below 80% means part of the prompt was probably lost. A count well above
   it can be the provider's own additions, which can hide a loss, so the marker
   words matter there too.
3. **One real chat.** Ask in the web app about a section of an indexed act, with
   the new model for both roles. First check that the retriever returns that
   section for your exact question: if it doesn't, every model fails. Then ask
   the same question once on the current default hosted model, to tell a provider
   problem from an app problem. It passes when:
   - the answer is correct against the retrieved text and cites it;
   - nothing contradicts or goes beyond the passages without saying so;
   - prompt tokens are at least 80% of the raw count on every call to the
     provider;
   - there are no errors, and no call silently went to another provider. List the
     provider and model of each call (guardrail and judge calls use the internal
     provider).

   Don't require a certain tool call. The app searches the library before the
   agent's first call, so a good answer may not call the retriever at all.

If one fails, don't change the prompts to make it pass. Find out what the API
does with the messages, and put the numbers in the PR.
