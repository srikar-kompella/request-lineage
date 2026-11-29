| Arm | Shard | Capture engine | Replay engine | In flight | Prefix cache | top_k / rep. penalty | GPU | FlashAttn | Artifact variant | Completed-record fields differing | Other logged differences | Exact / n |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| f_hardware | 000 | P6B3CR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 63/110 |
| f_hardware | 000 | 5VQCDR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 73/178 |
| f_hardware | 000 | ABQNRR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 86/174 |
| f_hardware | 001 | P6B3CR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 62/127 |
| f_hardware | 001 | 5VQCDR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 90/164 |
| f_hardware | 001 | ABQNRR.0 | R782WR.0 | 16 | True | 20 / 1.1 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 79/174 |
| f_hardware_real | 000 | ABQNRR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 125/229 |
| f_hardware_real | 001 | P6B3CR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 125/234 |
| f_hardware_real | 002 | 5VQCDR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 129/236 |
| f_hardware_real | 003 | ABQNRR.1 | R782WR.1 | 16 | True | 20 / 1.05 | H100 to L4 | 3 to 2 | not logged | GPU class | FlashAttention version, compile-cache key | 116/234 |
| f_model | 000 | P6B3CR.0 | XB205R.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | chat template (model files, proxy), model (repo, revision), repetition_penalty | compile-cache key | 3/108 |
| f_model | 000 | 5VQCDR.0 | XB205R.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | chat template (model files, proxy), model (repo, revision), repetition_penalty | compile-cache key | 6/176 |
| f_model | 000 | ABQNRR.0 | XB205R.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | chat template (model files, proxy), model (repo, revision), repetition_penalty | compile-cache key | 7/168 |
| f_model | 001 | P6B3CR.0 | 7NDPDR.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | chat template (model files, proxy), model (repo, revision), repetition_penalty | compile-cache key | 1/124 |
| f_model | 001 | 5VQCDR.0 | 7NDPDR.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | chat template (model files, proxy), model (repo, revision), repetition_penalty | compile-cache key | 2/161 |
| f_model | 001 | ABQNRR.0 | 7NDPDR.2 | 16 | True | 20 / 1.1 to 20 / none | H100 | 3 | not logged | chat template (model files, proxy), model (repo, revision), repetition_penalty | compile-cache key | 3/172 |
| main | 000 | 5VQCDR.0 | XB205R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 001 | ABQNRR.0 | 7NDPDR.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 002 | P6B3CR.0 | 7VGQ6R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 003 | ABQNRR.0 | EFDZ0R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 004 | 5VQCDR.0 | XB205R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 005 | ABQNRR.0 | 7NDPDR.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 006 | P6B3CR.0 | 7VGQ6R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main | 007 | 5VQCDR.0 | EFDZ0R.0 | 16 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 500/500 |
| main_real | 000 | ABQNRR.1 | XB205R.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| main_real | 001 | P6B3CR.1 | 7NDPDR.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| main_real | 002 | 5VQCDR.1 | 7VGQ6R.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| main_real | 003 | ABQNRR.1 | EFDZ0R.1 | 16 | True | 20 / 1.05 | H100 | 3 | not logged | none | none | 250/250 |
| r_conc | 000 | TWZ40R.0 | 845Z8R.0 | 16 to 1 | True | 20 / 1.1 | H100 | 3 | single | in-flight | none | 261/500 |
| r_conc | 001 | MQF5RR.0 | 07VXYR.0 | 16 to 1 | True | 20 / 1.1 | H100 | 3 | single | in-flight | none | 293/500 |
| r_conc_real | 000 | KF19NR.0 | 14REFR.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | A to base | in-flight | compiled-artifact variant | 152/250 |
| r_conc_real | 001 | AZPJTR.0 | V19CVR.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | base to B | in-flight | compiled-artifact component B | 142/250 |
| r_conc_real | 002 | J6308R.0 | Z8T26R.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | A to B | in-flight | compiled-artifact component B | 146/250 |
| r_conc_real | 003 | 720Y8R.0 | 8GT2XR.0 | 16 to 1 | True | 20 / 1.05 | H100 | 3 | base | in-flight | none | 129/250 |
| r_seed | 000 | 1646DR.0 | A7M27R.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 001 | 0MV7XR.0 | EDMSER.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 002 | F822XR.0 | XMNJQR.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| r_seed | 003 | 1646DR.0 | ESJQMR.0 | 1 | True | 20 / 1.1 | H100 | 3 | not logged | none | none | 250/250 |
| seqref | 000 | HEARRR.0 | K4PMXR.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref | 001 | X6WK3R.0 | S25ZTR.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref | 002 | 76281R.0 | R4VB8R.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref | 003 | S5FAAR.0 | V4QP1R.0 | 1 | True | 20 / 1.1 | H100 | 3 | single | none | none | 250/250 |
| seqref_real | 000 | XTEJCR.0 | 5KAKKR.0 | 1 | True | 20 / 1.05 | H100 | 3 | base | none | none | 250/250 |
| seqref_real | 001 | MD6HCR.0 | 0F3W1R.0 | 1 | True | 20 / 1.05 | H100 | 3 | base | none | none | 250/250 |
| seqref_real | 002 | 7Y9BTR.0 | WRWJMR.0 | 1 | True | 20 / 1.05 | H100 | 3 | A to B | none | compiled-artifact component B | 139/250 |
| seqref_real | 003 | QWCKKR.0 | TCAD3R.0 | 1 | True | 20 / 1.05 | H100 | 3 | A to A+B | none | compiled-artifact component B | 142/250 |
| seqref_real_nopc | 000 | H29YBR.0 | JY3ZNR.0 | 1 | False | 20 / 1.05 | H100 | 3 | base | none | none | 250/250 |
| seqref_real_nopc | 001 | 17AEZR.0 | 3NVPJR.0 | 1 | False | 20 / 1.05 | H100 | 3 | B to base | none | compiled-artifact component B | 142/250 |
| seqref_real_nopc | 002 | 4P5JKR.0 | D7C5RR.0 | 1 | False | 20 / 1.05 | H100 | 3 | A to base | none | compiled-artifact variant | 250/250 |
| seqref_real_nopc | 003 | Q0CXQR.0 | EJ8VVR.0 | 1 | False | 20 / 1.05 | H100 | 3 | base to A+B | none | compiled-artifact component B | 143/250 |
