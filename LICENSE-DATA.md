# License of the data

This file covers the data of the artifact: everything under `results/` in this repository, the outputs under `analysis/posthoc/out/`, and every file of the separate data archive. The code is under the Apache License 2.0 (`LICENSE`).

## Summary

| Material | License | Where it is |
|---|---|---|
| Data produced by the experiment that is not listed below: score tables, analysis tables, the driver journal, engine records and logs, timings, the synthetic prompts, templates, tool tables and guardrail rulesets written for the harness, ledgers, erasure reports | CC BY-SA 4.0, (c) 2026 Srikar Kompella | `results/`, data archive |
| Material derived from `BeIR/nq`: the 1,200 retrieval queries, the corpus slice of 100,000 passages and its edited versions, and every span, record, replay row and model output of the retrieval stratum, which contain or build on them | CC BY-SA 4.0, with the attribution below | `results/.../workload/requests.jsonl` (stratum `retrieval`); data archive (`raw/`, `replay/`, `stores/corpus/`) |
| Material derived from `OpenAssistant/oasst1`: the 1,600 plain prompts, and every span, record, replay row and model output of the plain stratum, which contain or build on them | Apache License 2.0, with the notice below | `results/.../workload/requests.jsonl` (stratum `plain`); data archive (`raw/`, `replay/`) |

The stratum of every request is the field `stratum` of `workload/requests.jsonl`, and every span, record, replay row and score row carries the request id, so the two upstream sources can be separated row by row.

Full license texts: CC BY-SA 4.0 at `https://creativecommons.org/licenses/by-sa/4.0/legalcode`; Apache License 2.0 in `LICENSE`.

## What was established about the upstream licenses, and from where

These are the facts recorded during the project, with the date each was read. Nothing else about the upstream licenses is asserted here.

| Upstream | Revision used | License recorded | Read from | Date read |
|---|---|---|---|---|
| `BeIR/nq` (queries and corpus) | `b7253e6c379163d024ddb1d6948152a91a2e3b46` | `cc-by-sa-4.0` | Hugging Face dataset API (JSON) | 2026-11-14 |
| `BeIR/nq-qrels` (relevance judgments; used to choose passages, not redistributed as a file) | `519acd4e48bb3e5da22b2b888ce36c614f4f2bc9` | not recorded | | |
| `OpenAssistant/oasst1` | `fdf72ae0827c1cda404aff25b6603abec9e3399b` | `apache-2.0` | Hugging Face dataset card | 2026-11-13 |
| `Qwen/Qwen2.5-1.5B-Instruct`, `Qwen/Qwen2.5-7B-Instruct`, `Qwen/Qwen3-1.7B` (model weights, not redistributed) | see the README | `apache-2.0` | Hugging Face model API (JSON) | 2026-11-14 |
| `BAAI/bge-small-en-v1.5`, `BAAI/bge-base-en-v1.5` (embedders, not redistributed) | see the README | `mit` | Hugging Face model API (JSON) | 2026-11-14 |

## Attribution for the BeIR/nq material (CC BY-SA 4.0)

CC BY-SA 4.0 asks for the creator's name, a copyright notice, a license notice, a link to the material and an indication of changes.

- Source: the dataset `BeIR/nq` on the Hugging Face Hub, revision `b7253e6c379163d024ddb1d6948152a91a2e3b46`, `https://huggingface.co/datasets/BeIR/nq`.
- Creator and copyright notice: [confirm upstream attribution wording]
- License: CC BY-SA 4.0, `https://creativecommons.org/licenses/by-sa/4.0/`.
- Changes made: 1,200 queries with at least one positive relevance judgment were sampled with a fixed seed. A corpus slice of 100,000 passages was formed from the gold passages of those queries plus a seeded random fill; each passage text is "title. text" where a title exists. Three further versions of the slice were made in which 5 %, 10 % and 20 % of the passages have one sentence replaced by a sentence of another passage and 2 % of the passages are deleted. Queries and passages appear inside prompts, spans, records and replay rows, and model outputs were generated from them. The code that did this is `workload/full.py` and `inject/stores.py`.
- The derived material is offered under the same license, CC BY-SA 4.0.

## Notice for the OpenAssistant/oasst1 material (Apache License 2.0)

The Apache License 2.0 asks that recipients receive a copy of the license, that modified files say they were changed, and that existing copyright and attribution notices be kept.

- Source: the dataset `OpenAssistant/oasst1` on the Hugging Face Hub, revision `fdf72ae0827c1cda404aff25b6603abec9e3399b`, `https://huggingface.co/datasets/OpenAssistant/oasst1`.
- Copyright and attribution notice of the upstream dataset: [confirm upstream attribution wording]
- License: Apache License 2.0; a copy is in `LICENSE`.
- Changes made: 1,600 English root prompter turns of the train split, at most 512 tokens long and de-duplicated, were sampled with a fixed seed (`workload/full.py`). The prompts are reproduced without change as the user turn of the plain-stratum requests. They appear inside prompts, spans, records and replay rows, and model outputs were generated from them.

## Items to confirm before release

1. The creator and copyright wording for `BeIR/nq`, and whether the dataset card asks for credit to the sources it was built from. Placeholder above.
2. The copyright or attribution notice of `OpenAssistant/oasst1`, if the upstream repository carries one. Placeholder above.
3. The license of `BeIR/nq-qrels`. It was not recorded. No file of it is redistributed; the judgments were used only to choose which passages enter the corpus slice.
4. That offering the material of the retrieval stratum under CC BY-SA 4.0 and the material of the plain stratum under Apache-2.0, side by side in one archive, is how the paper's availability statement is meant.

## Personal data

The request set uses two synthetic tenants (`A`, `B`) and synthetic user ids (`uA0001` to `uA0200`, `uB0001` to `uB0200`) drawn by the workload builder. No user id belongs to a person. The plain prompts are public text written by contributors to `OpenAssistant/oasst1`, and the passages are public text from `BeIR/nq`; both are reproduced as published upstream.
