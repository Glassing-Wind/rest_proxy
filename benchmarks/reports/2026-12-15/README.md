# Should a library replace the code ranker?

December 15, 2026

**Keep the existing code evidence format and the optional multi-part ranker.** The best tested library setting improved the default by five lines but would lose 29 known hits from the opt-in search while finding three new ones. The extra recoveries are worth investigating as separate keyword signals. The test gives no reason to introduce either framework as a required runtime dependency.

## Same questions, five citations

We reran the 11 [frozen indexes](../2026-12-14/hybrid-context/README.md). All 177 questions reproduced their prior results, including the 32 one-part controls. We compared two depths per channel, with at most five final citations in every scored arm. A hit requires the actual requested line at its recorded position in the source excerpt.

| Method | Lines of 291 | Complete of 145 | Controls of 32 |
| --- | ---: | ---: | ---: |
| Vector search | 200 | 73 | 23 |
| Keyword search | 227 | 90 | 27 |
| Rest Proxy default | 230 | 89 | 29 |
| LangChain or LlamaIndex reciprocal rank, 5 per channel | 230 | 89 | 29 |
| LlamaIndex relative scores, 5 | 231 | 92 | 29 |
| LlamaIndex distribution scores, 5 | 235 | 95 | 29 |
| LangChain or LlamaIndex reciprocal rank, 50 | 229 | 92 | 28 |
| LlamaIndex relative scores, 50 | 229 | 92 | 29 |
| LlamaIndex distribution scores, 50 | 231 | 95 | 28 |
| Rest Proxy multi-part, opt-in | **261** | **118** | 29 |

Both reciprocal-rank implementations returned identical ordered IDs to each other at both depths. The opt-in search protects the native head, uses a wider hybrid pool and scores question clauses against code. Score fusion only sees channel ranks and values. The opportunity sets differ. The short union contained 254 of 291 lines, the wide union 290, and our 50-candidate hybrid pool 289. Those numbers are ceilings before selecting five. Even perfect selection from the short union cannot match 261. The wide arms give the library methods up to 100 distinct candidates.

These are development and previously inspected cohorts. On the 12 Freqtrade questions our option scored 20/24 versus 19/24 for short distribution scoring. On the 12 uv filename questions both scored 20/24. This tests [LangChain Classic's ensemble](https://reference.langchain.com/python/langchain-classic/retrievers/ensemble/EnsembleRetriever) and [LlamaIndex query fusion](https://developers.llamaindex.ai/python/framework-api-reference/retrievers/query_fusion/), without query rewriting or answer generation. It cannot establish superiority to either framework configured with a different corpus, reader, custom retriever, model or reranker. No graph traversal was isolated by this code experiment.

## Specific misses

Short distribution scoring found `code-13` (outline builder, line 50), `uv-05` (TLS environment, line 233) and `uv-08` (serialization, line 937) beyond the opt-in answer. Their text ranks were 3, 3 and 4. None were top-five vector hits. All three were already within ten positions in the wide hybrid pool. The next cheap comparison is a second lexical candidate when the relevant question clause lacks evidence. Measure losses alongside gains.

The [blind context review](../2026-12-14/hybrid-context/README.md) exposed three same-file Rust losses. Forbidding same-file swaps would restore all three, but it would also undo seven preferred replacements and lose three scored gains (`axum-08`, `siblings-02` and `pydantic-12`). The [frozen swap records](../2026-12-14/hybrid-recovery/audit.json) identify the line changes. Compare implementations, tests and calling context with a code-aware reranker before adding more file rules. Keep five citations and assess usefulness separately from exact-line coverage.

## Reproduction

[Capture](../../../scripts/capture_hybrid_fusion.py) checks the prior model artifact, response identity, identical query vectors, frozen inputs, ranks and line matches. It adds one deep vector and one deep keyword read per question to the existing experiment. It verifies that only the expected model request and vector counts changed. Use the [prior loopback setup and repository mapping](../2026-12-14/hybrid-context/README.md#reproduction) with the capture script in place of the prior runner, omit the timings flag and use a temporary output directory. The [frozen channels](channels/) contain citation IDs, scores and separate line relevance IDs. No source text, secret credentials or model vectors are required by the [offline comparison](../../../scripts/compare_hybrid_fusion.py).

Vector inputs use negative distance, text inputs use the native relevance score. We keep vector then text channel order, use equal weights, preserve citation IDs during deduplication, and disable multi-query expansion. Relevance IDs are used only after ranking. The artifacts record per-question selections and identities of all gained and lost line positions via [fusion.json](fusion.json). Framework packages were installed only in a temporary Python 3.13 environment. With the packages available locally the replay uses no model service.

```sh
set -eu
work=$(mktemp -d)
base=benchmarks/reports/2026-12-15
uv venv --python 3.13 "$work/venv"
py="$work/venv/bin/python"
uv pip install --python "$py" langchain-classic==1.1.0 langchain-core==1.9.5 llama-index-core==0.14.26
LANGCHAIN_TRACING_V2=false LANGSMITH_TRACING=false "$py" scripts/compare_hybrid_fusion.py \
  --inputs "$base/channels" --output "$work/replay.json"
cmp "$base/fusion.json" "$work/replay.json"
"$py" -m unittest test_hybrid_fusion
```
