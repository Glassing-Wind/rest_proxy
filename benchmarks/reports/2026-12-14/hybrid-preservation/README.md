# Preserving five-citation hybrid results

**Keep `multipart` opt-in.** On 97 multipart questions the revised search found 14 additional required lines and completed 13 more questions. It kept all 158 lines and all 62 complete answers found by the default. The fresh portion accounted for one additional line and one completion. The extra read costs time, and two answers from the [previous experimental version](../hybrid/README.md) are incomplete here.

## What changed

The earlier opt-in requested 50 candidates and treated the first five as if the user had asked for five. Reciprocal rank fusion changes when text and vector search look deeper. In the new embedded path both reads use the same embedding, publication, scope and encoder. All citations pass source and chunk hash checks before deduplication. The original five come first, followed by unseen results up to the 50-candidate limit.

The selector keeps the first result, explicit implementation hits and the best visible match for each clause. For each of the text and vector lists it also protects the first of the top two results absent from the other short list, if already visible. Reserving at most one such slot per list leaves room to answer an uncovered clause. The ranking logic never sees the answer key. No new embedding or search is issued per clause.

Unquoted Rust paths now pass the question filter. Single-colon field filters, quotes, exclusions and Boolean operators still bypass expansion. A locally installed Tree-sitter grammar can credit a method defined under the named type in the same Rust `impl`. Ordinary term matching remains available if the grammar is missing or a chunk cannot be parsed. This is bounded, chunk-local evidence. It does not resolve aliases or prove an implementation across separate chunks.

## Paired results

A hit requires a frozen source path, one-based line and the complete line at its exact position in a returned chunk. A complete question has every required line within five citations. [Comparison and individual gains and losses](comparison.json) include text, vector, both hybrid depths and the separate ranking steps.

| Source set | Required lines, default → revised | Complete questions, default → revised |
| --- | ---: | ---: |
| [Gin](gin.json) | 21 → 23 of 24 | 9 → 11 of 12 |
| [Axum](axum.json) | 15 → 17 of 24 | 4 → 5 of 12 |
| [Spring Petclinic](petclinic.json) | 23 → 24 of 24 | 11 → 12 of 12 |
| [Pydantic AI](pydantic.json) | 15 → 17 of 24 | 4 → 6 of 12 |
| [Rest Proxy](proxy.json) | 38 → 44 of 51 | 12 → 18 of 25 |
| **Original** | **112 → 125 of 147** | **40 → 52 of 73** |
| [Axum Core and Extra](axum_siblings.json) | 23 → 23 of 24 | 11 → 11 of 12 |
| [Pydantic AI models](pydantic_models.json) | 23 → 24 of 24 | 11 → 12 of 12 |
| **Fresh** | **46 → 47 of 48** | **22 → 23 of 24** |
| **All multipart** | **158 → 172 of 195** | **62 → 75 of 97** |

The fresh questions were written independently and [frozen before scoring](https://github.com/Glassing-Wind/rest_proxy/commit/a0e4940fe94f636a8e9e275b96d629c4dd19d95b). They use disjoint files from two existing repositories at the same revisions. The 48 Rust files cover `axum-core/src` and `axum-extra/src` excluding tests directories. The 22 Python files cover `pydantic_ai_slim/pydantic_ai/models` recursively. Both are separate indexes. The original five sets informed the design. Do not interpret their gains as a prospective estimate.

- All 97 multipart questions triggered the optional path. All 22 one-part controls retained identical order and 21 matched the required line. The default already missed `pydantic-control-02`.
- The default leader stayed first throughout. In 27 questions one citation changed, while the other 70 kept all five. The revised lists retained 458 of 485 original citation slots by identity. The answer key establishes retention of labeled lines only. Other removed citations could still be useful.
- With the Rust fix, ranking the wide list alone found 167 lines and completed 73 questions. Starting from the native five raised those counts to 170 and 74. The additional channel protections reached 172 and 75. The earlier eligibility check skipped expansion on three Rust queries.
- The new protections retained `combineHandlers` while adding `Next` in `gin-03` and preserved `as_part` in `pydantic-08`. The latter still lacks `get_parts`. On `axum-12` the implementation of `Next::run` moved from tenth in the wide list to fifth. The extractor's `poll` line was outside the 50.
- Relative to the previous opt-in on the original questions, the revision gained seven lines and lost two, completing four additional questions while losing two. The watcher map lookup at `watcher.py:152` and the `include_ai` validation at `research_evidence.py:42` were fifth and second in the wide list respectively. Neither was in the default five. Test how to recognize these deeper matches without displacing existing answers before enabling a broader rollout.
- The wide list contains 193 of 195 required lines. Only `gin-08` and `axum-12` have a required line outside it. Of 23 missing lines in the revised five, 21 are available deeper in the pool. That makes selection the larger remaining issue on these fixtures.

## Cost and reproducibility

[Paired timings](latency.csv) cover three local runs. Across 291 multipart pairs the default median was 32.58 ms and the revised median was 47.41 ms. The median paired increase was 14.76 ms. The 95th percentiles were 39.66 ms and 55.86 ms respectively. Median paired increases by run were 15.21, 14.35 and 14.57 ms.

The clock surrounds the embedded search call including the loopback query embedding. Indexing, scoring and diagnostics are excluded. Call order alternates by question within each source set. The CSV records elapsed nanoseconds for both calls, the first arm and whether expansion ran. Percentiles use nearest rank. Repeated queries are paired measurements on one machine under varying local load. They are not independent new questions or a production latency guarantee.

The [runner](../../../../scripts/benchmark_multipart_hybrid.py) builds temporary Ladybug and LanceDB databases from committed Git objects. Each run used 380 files and 4,094 chunks. The model audit checked 4,577 vectors including seven probes and four equal query embeddings per question across 119 questions. These four calls belong to the benchmark arms. One user search embeds once. All 89 earlier cases reproduced the default, vector, text and wide top-five lists, plus the digest of the full wide list. Three complete runs produced byte-identical per-project JSON, including a final pass with the generic receiver and parser-error checks. The JSON files omit embeddings and source text.

Use the [original setup and pinned repositories](../hybrid/README.md) with the current runner. Set `repos`, `py` and `artifact` as there. To replay the earlier version itself use commit `91e9a9f`. Use the local Jina v2 Base Code F16 instance at 8,192 context and 768 dimensions. The GGUF digest checks the local artifact. Loaded model identity and response dimensions are checked separately.

```sh
set -eu
out=$(mktemp -d)
base=benchmarks/reports/2026-12-14
for project in gin axum petclinic pydantic proxy axum_siblings pydantic_models
do
  case "$project" in
    gin) repo=gin-upstream ;;
    axum|axum_siblings) repo=axum ;;
    petclinic) repo=spring-petclinic-upstream ;;
    pydantic|pydantic_models) repo=pydantic-ai ;;
    proxy) repo=rest_proxy ;;
  esac
  "$py" scripts/benchmark_multipart_hybrid.py --project "$project" \
    --repo "$repos/$repo" --artifact "$artifact" --output "$out/$project.json" \
    --timings "$out/$project.time.json"
  cmp "$base/hybrid-preservation/$project.json" "$out/$project.json"
done
"$py" scripts/compare_multipart_hybrid.py --old "$base/hybrid" --new "$out"
"$py" -m unittest test_multipart_hybrid
```

The comparison script and report tests also run offline against the archived JSON. These results concern embedded code retrieval with the named model. They do not measure end-to-end coding success, document search quality, token use or performance on other storage backends.
