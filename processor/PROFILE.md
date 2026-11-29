# Lineage profile (reference processor, record version `lineage-record/1`)

Every attribute the harness emits, the tiers in which it appears in the metadata record, and its personal-data class. `gen_ai.*` names are taken from the GenAI registry at commit `e6658f14` (`processor/genai_registry_e6658f14.yaml`); no `gen_ai.*` name is invented. `lineage.*` names are this profile's additions.

## Record envelope

A record is canonical JSON (sorted keys, no spaces, UTF-8). Its stored size is the byte length of that serialisation. Its OTLP size (amendment A10, D1 and D7) is the size of the record as the Go processor emits it, serialised as an OTLP-protobuf `ExportTraceServiceRequest`; that size includes the trace and span ids, span kind and end time, the instrumentation scope and the original resource (`service.name`), none of which the canonical JSON record carries. Both sizes are reported (`scores/bytes_<arm>.csv`, columns `record_bytes` and `otlp_proto_bytes`), and P2's sentence needs both T0 means at most 4,096 bytes.

| Field | Meaning |
|---|---|
| `lineage.record.version` | `lineage-record/1` |
| `tier` | `t0`, `t0u`, `t0u+v`, `t0u+p`, `t0u+t`, `t0u+vp`, `t0u+vpt`, `t1`, `t2`, or a P4 partition name |
| `resource` | request-scoped attributes hoisted from every span (see below) |
| `spans[]` | `name`, `start_time_unix_nano` (the logical request timestamp), `attributes` |
| `content[]` | one reference per held content element: `element`, `index`, `id` (content id), `sha256` (of the plaintext), `uri` (`lineage-content://<tenant>/<id>`) |

### OTLP envelope (Go processor; accepted by amendment A10, D7)

In OTLP form the record envelope is carried as three resource attributes of the record's `ResourceSpans`:

| Attribute | Meaning | Personal-data class |
|---|---|---|
| `lineage.record.version` | `lineage-record/1` | none |
| `lineage.record.tier` | the tier (the canonical record's `tier`) | none |
| `lineage.content` | array of maps `{element, index, id, sha256, uri}`, the canonical record's `content[]`; present only when the tier references content | identifiers and digests; a digest of low-entropy content can be confirmed by guessing |

## Elements of a request (PREREGISTRATION section 2, amendment A7)

Attribution order for a prompt that does not rebuild (`first_failing_element`): template, date, vars, passages, intermediate_output, tool_result, user_turn. After the prompt, in order: model, then GPU class. An OR failure with PR 1 is attributed (`or_failure_attribution`) to `model` (revision differs: F-model, deployer-alone), `hardware` (GPU class differs: F-hardware) or `engine_condition` (engine layout differs: R-conc; renamed from `engine_batching` by A12 D1), else `unattributed`.

| Element | Handle in the metadata tier | Between capture and replay |
|---|---|---|
| model | `gen_ai.request.model` + `lineage.model.revision` | fixed under the pin; floats in F-model and deployer-alone |
| decoding, seed | `gen_ai.request.*` | fixed |
| template | `gen_ai.prompt.name` + `gen_ai.prompt.version` | fixed; alias floats to v2 in F-template |
| date variable | span start time (request timestamp) | re-derived |
| passages | `lineage.corpus.version` + `gen_ai.retrieval.documents` ids | fixed; drifts in F-corpus |
| tools | `gen_ai.tool.name` + `lineage.tool.version` (+ `lineage.tool.table_version`, `lineage.tool.key`) | calculator and versioned lookup fixed; live lookup and clock change |
| guardrail | `lineage.guardrail.ruleset_version` + `lineage.guardrail.decision` | fixed |
| user turn | content reference | content |
| intermediate and final output | `lineage.output.sha256` | regenerated |
| GPU class | `lineage.hardware.gpu_class` + `lineage.hardware.driver` | fixed under the pin; floats in F-hardware |
| engine layout | `lineage.engine.layout` + `lineage.engine.batch_invariant` | fixed; differs in R-conc (capture d, replay a) |

## Tiers

| Tier | Content held by reference | Content embedded |
|---|---|---|
| `t0` | none | none |
| `t0u` | `user_turn` | none |
| `t0u+v` | `user_turn`, `prompt_vars` | none |
| `t0u+p` | `user_turn`, `passages` (single-element tier, A10 D3) | none |
| `t0u+t` | `user_turn`, `tool_result` (single-element tier, A10 D3) | none |
| `t0u+vp` | `user_turn`, `prompt_vars`, `passages` | none |
| `t0u+vpt` | `user_turn`, `prompt_vars`, `passages`, `tool_result` | none |
| `t1` | every element below | none |
| `t2` | none | every content attribute, unchanged |

Content blobs are AES-256-GCM under a per-tenant key (`processor/crypto.py`). The plaintext is the canonical JSON of the element's value. The content id is content-addressed within the tenant (SHA-256 of tenant and plaintext digest), so identical plaintext is stored once whichever requests, elements or tiers reference it.

Minimal content (A10, D3) is not cumulative: `t0u+v`, `t0u+p` and `t0u+t` each add one element to `t0u`; `t0u+vp` and `t0u+vpt` are the cumulative rungs.

**Edge cases.** The user-turn element is the end user's message on the first chat span: its text when the message is exactly one part `{"type": "text", "content": ...}`, otherwise the whole list of parts (several parts, or a non-text part, are all held and restored). A later chat span's end-user message is replaced by the reference part only when it equals the held user turn; otherwise it stays literal inside that call's `input_messages`, so no record carries a reference to content that is not held. `passages` holds, per retrieved document, its content or `null` when the document has none; such a document keeps its id and score in the metadata. `gen_ai.system_instructions` and `gen_ai.tool.definitions` are content. Content on a span that its operation does not consume (any content on a span whose operation is not `chat`, `retrieval` or `execute_tool`, or for example `gen_ai.input.messages` on a tool span) is held as the element `span_content` of that span under `t1`, stays embedded under `t2`, and is removed under `t0` to `t0u+vpt`.

**The user's turn is held once.** In `t1`, `input_messages` of every call store the part `{"type": "lineage.content_ref", "element": "user_turn"}` in place of the end user's message, and the replay completes them from the `user_turn` element; without it they cannot be rebuilt. In `t2` the user's turn is literal in the first call's `gen_ai.input.messages` only, later calls carry the same reference part. A retrieval query whose text equals the user's turn (the shim queries with the user's turn verbatim) is not held in `t1` and is dropped from `t2`; the processor decides this by comparing the two values.

## Content elements

| Element | Source attribute | Personal-data class |
|---|---|---|
| `user_turn` | the `end_user` message of `gen_ai.input.messages` on the first chat span | free text, likely personal data |
| `prompt_vars` | `gen_ai.prompt.variable.<key>` (here only `date`) | may contain personal data in general; here a date |
| `passages` | the `content` of each `gen_ai.retrieval.documents` item | corpus text; personal data if the corpus holds any |
| `tool_result` | `gen_ai.tool.call.result` | may contain personal data |
| `tool_args` | `gen_ai.tool.call.arguments` | may contain personal data (model-generated from the user's turn) |
| `input_messages` | `gen_ai.input.messages` (per call) | free text, likely personal data |
| `output_messages` | `gen_ai.output.messages` (per call) | free text, may contain personal data |
| `retrieval_query` | `gen_ai.retrieval.query.text`; not held when its text equals the user's turn | free text, likely personal data (it is the user's turn) |
| `system_instructions` | `gen_ai.system_instructions` (per chat call) | free text, may contain personal data |
| `tool_definitions` | `gen_ai.tool.definitions` (per chat call) | none in general; free text descriptions |
| `span_content` | content attributes a span's operation does not consume, keyed by attribute name (index = span position) | as the attributes it holds |

## Resource attributes (all tiers)

| Attribute | Meaning | Personal-data class |
|---|---|---|
| `lineage.request.id` | request id; the correlation id of P4 | pseudonymous identifier (links records of one request) |
| `lineage.tenant.id` | tenant | organisational identifier, none |
| `lineage.user.id` | synthetic end-user id | pseudonymous personal identifier |
| `lineage.tenant.policy_version` | tenant policy version | none |
| `lineage.capture.task_id` | container id of the capture (A2) | none (infrastructure) |
| `lineage.model.revision` | model repository revision | none |
| `lineage.hardware.gpu_class` | GPU class of the capture (A7) | none |
| `lineage.hardware.driver` | GPU driver version of the capture (A7) | none |
| `lineage.engine.layout` | engine layout `a`, `c`, `c1` or `d` | none |
| `lineage.engine.batch_invariant` | batch-invariant mode on | none |

## Chat span (one per model call; all tiers unless stated)

| Attribute | Personal-data class |
|---|---|
| `gen_ai.operation.name` (`chat`) | none |
| `gen_ai.request.model`, `gen_ai.response.model` | none |
| `gen_ai.request.temperature`, `gen_ai.request.top_p`, `gen_ai.request.seed`, `gen_ai.request.max_tokens` | none |
| `gen_ai.response.finish_reasons` | none |
| `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` | none |
| `gen_ai.prompt.name`, `gen_ai.prompt.version` | none |
| `gen_ai.prompt.variable.<key>` | content: `prompt_vars` (tier `t0u+v` and above by reference; `t2` embedded) |
| `gen_ai.input.messages` | content: `input_messages` (`t1` by reference; `t2` embedded) |
| `gen_ai.system_instructions`, `gen_ai.tool.definitions` (not emitted by the harness) | content: `system_instructions`, `tool_definitions` (`t1` by reference; `t2` embedded) |
| `gen_ai.output.messages` | content: `output_messages` (`t1` by reference; `t2` embedded) |
| `lineage.prompt.sha256` | digest of the assembled prompt (canonical JSON of the message list); derived from content, so pseudonymous: a low-entropy prompt can be confirmed by guessing |
| `lineage.output.sha256` | digest of the raw model output; same class as above |
| `lineage.guardrail.decision` | `allow`, `rewrite` or `block`; none |
| `lineage.guardrail.ruleset_version` | none |
| `lineage.evidence.origin` | origin of each input message (`template`, `end_user`, `model`, `tool`); none |

## Retrieval span (retrieval requests; all tiers unless stated)

| Attribute | Personal-data class |
|---|---|
| `gen_ai.operation.name` (`retrieval`) | none |
| `gen_ai.data_source.id` (corpus id) | none |
| `gen_ai.retrieval.top_k` | none |
| `gen_ai.retrieval.documents` (`id`, `score` in every tier; `content` only in `t2`, otherwise the `passages` element, `null` for a document without content) | ids: none |
| `gen_ai.retrieval.query.text` | content: `retrieval_query` |
| `lineage.corpus.version` | none |
| `lineage.evidence.origin` (`retrieval`) | none |

## Tool span (tool requests whose first call emitted a CALL line; all tiers unless stated)

| Attribute | Personal-data class |
|---|---|
| `gen_ai.operation.name` (`execute_tool`) | none |
| `gen_ai.tool.name`, `gen_ai.tool.type` | none |
| `gen_ai.tool.call.arguments` | content: `tool_args` |
| `gen_ai.tool.call.result` | content: `tool_result` |
| `lineage.tool.version` | none |
| `lineage.tool.table_version` (versioned lookup) | none |
| `lineage.tool.key` (both lookups) | identifier; here an item key, personal data only if keys identify people |
| `lineage.evidence.origin` (`tool`) | none |

## Additional attributes

- `lineage.tool.key`: PREREGISTRATION section 2 makes the key part of the handle of both lookup tools; the decision path needs it.
- `lineage.capture.task_id`: amendment A2 requires each record to carry the task id of its capture.

## Erasure

User erasure redacts `lineage.user.id` from the user's records, in the record files and in the ledger, where `Ledger.redact` stores the redacted payload, records its SHA-256 in the append-only tombstone and deletes the original payload. The chain and Merkle commitments verify from the retained payload digests. In `t2`, whose records embed content, the redaction also strips the embedded content. The user's content blobs, in every arm, are deleted unless a surviving request references the same plaintext. Every tombstone is also written to the ledger's external witness file. Tenant erasure destroys the tenant key and keeps the metadata records; `t2` records therefore keep their embedded content in clear, which `erasure.json` reports as `record_content_bytes_readable_after`.

## P4 partitions (`inject/split.py`)

| Record | Holds |
|---|---|
| provider | resource: request id, tenant, capture task id, model revision, hardware, layout; chat spans: model, decoding, finish reasons, usage, prompt and output digests, guardrail; G-keep adds the body it received by reference: `input_messages`, the `user_turn` they reference, and `output_messages` |
| deployer | resource: request id, tenant, user id, policy version, capture task id; chat spans: template name and version, decoding it requested; retrieval span (ids, scores, corpus version); tool spans (handles); G-digest adds `user_turn` by reference |
| handoff | correlation id; model repository and revision, hardware, layout; per call: prompt digest, guardrail ruleset version |
| joint | deployer record plus handoff (plus provider body references under G-keep) |

The registry also defines `gen_ai.input.messages_ref` and `gen_ai.output.messages_ref`; the Go processor does not set them, so that no URI is counted twice in the OTLP size: the content references travel once, in `lineage.content`.
