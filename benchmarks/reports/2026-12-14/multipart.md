# Multi-part code retrieval with five results

[The supporting context review](hybrid-context/README.md) compares all 41 substitutions that left line coverage unchanged and tests the revised rule on an independent Python project.

[The recovery results](hybrid-recovery/README.md) track the 21 missed lines, gains and losses on two fresh sets, and every changed citation pair.

[The earlier retention study](hybrid-preservation/README.md) covers Rust path handling, channel protections and latency.

[Follow-up with live hybrid retrieval](hybrid/README.md) covers four additional repositories and separates retrieval depth from reranking.

The optional ranker found two additional source lines on 12 reserved questions and completed both questions. All the targets were already in the first 50 candidates. This tests selection within a shortlist. It says nothing about recovering a source missing from that shortlist.

| Frozen question set | Required lines in top five, default → opt-in | Questions with every required line, default → opt-in | Gained / lost lines |
| --- | ---: | ---: | ---: |
| [First attempt](multipart-pilot.json), 13 development questions | 21 → 20 of 27 | 8 → 7 of 13 | 0 / 1 |
| [Revised](multipart-code.json), same questions | 21 → 24 of 27 | 8 → 10 of 13 | 3 / 0 |
| [Reserved](multipart-holdout.json), 12 different questions | 20 → 22 of 24 | 8 → 10 of 12 | 2 / 0 |
| Four single-part controls in the development file | 3 → 3 of 4 | 3 → 3 of 4 | 0 / 0 |

## What changed

The first attempt at `5889802` displaced a correct filename-matching implementation with a second watcher passage. The parser also split some function signatures from their bodies. The revision at `5e705e6` protects the strongest visible match per clause and uses the innermost Tree-sitter `context_path` on the implementation chunk. It gives less weight to a bare signature. The reference remains the chunk actually shown. It never transfers a hit to a neighboring chunk.

A separate author fixed the [development questions](../../multipart_code_cases.json) before scoring. The [reserved questions](../../multipart_code_holdout.json) were written separately, before the revised adapter was scored on them. The two sets share no target files. We used the first set to change the code. Use the second set to judge transfer. Both sets are small and cover just one Python repository.

The two new reserved hits cover the dispatcher's file-size check and a duplicate-pair filter. The remaining missed lines in that set were at ranks 11 and 14. No ranked list changed for a single-part control. The unchanged miss at rank 6 is a control for the decision to skip those lookups.

## How to use it

Call `search_codebase` with one workspace, `multipart=true` and `k=5`, or `search_embedded_repository` with `multipart=true` and `limit=5`. The flag defaults to false. For example, try this question on an indexed checkout.

> Where is content_sha256 calculated for embedded repository chunks, and how does search verify a chunk before returning it?

[Shared scoring](../../../graphrag_core/multipart.py) splits explicit follow-ups, uses term frequency within each clause's candidates, then protects winners while allowing at most two replacements. [Code handling](../../../graphrag_core/code_evidence.py) uses a bounded prefix of each chunk and local symbol metadata. It excludes quoted and operator searches and limits eligible English questions to 512 characters and two to four parts. Each question still uses one search. No clause triggers a separate model request.

In the standard tool this runs after filters, duplicate handling and file/directory caps. In the embedded tool a qualifying request retrieves up to ten times the limit, capped at 100, before returning the requested count. Project, publication, encoder and hash checks still apply. A larger native pool can affect hybrid ordering. The leader protected by the reranker is the leader of the fetched pool. In these text runs, increasing the pool to 50 alone never changed the initial five.

## Reproduction

From a checkout containing Git object `e0f0a25476e55a3f7dfcef323bd8e9703b3a1c71`, use a Python environment with the repository's native embedded dependencies. The reports include exact package versions, fixture and corpus hashes, candidate-pool digests, citation IDs, line ranges and per-target outcomes.

```sh
python -m unittest test_multipart test_multipart_tools test_multipart_benchmark
python scripts/benchmark_multipart_code.py --output /tmp/multipart-code.json
python scripts/benchmark_multipart_code.py --holdout --output /tmp/multipart-holdout.json
```

The [runner](../../../scripts/benchmark_multipart_code.py) reads 133 tracked Python files from that Git object into a temporary directory. The embedded indexer builds 1,488 chunks via the native language pack. It uses a temporary Ladybug publication and LanceDB full-text search. Constant placeholder vectors satisfy the schema and do not participate in ranking. The two calls run before any target is scored. A hit needs the requested file, the one-based line within the specified function and its actual stripped text at the chunk offset. Partial boundary lines get no credit. All 55 targets appeared within the 50-row pools, including the four controls.

This measures retrieval of designated source lines. It does not measure answer correctness, speed, embedding quality or savings. Hybrid and standard search have integration tests using test doubles. Their retrieval quality still needs independent measurement before any default change.
