# Rust reranking under a five-citation limit

December 15, 2026

**Leave the default unchanged.** The existing optional multipart selector still found the most target lines and completed the most questions. Neither switching to stage3 nor moving the duplicate thresholds changed any of the five citations on this sample. The useful lead is how Rest Proxy adjusts relevance before calling Rust.

## Results

All 177 questions returned five distinct citations per method. The 145 multipart questions requested 291 lines of code. The other 32 were single-part controls. Gains and losses count individual multipart targets relative to the current opt-in selector.

| Method | Lines / 291 | Complete / 145 | Controls / 32 | Gained | Lost |
| --- | ---: | ---: | ---: | ---: | ---: |
| Embedded default | 230 | 89 | 29 | 0 | 31 |
| Existing multipart, opt-in | **261** | **118** | **29** | 0 | 0 |
| LangChain and LlamaIndex reciprocal rank, five per channel | 230 | 89 | 29 | 0 | 31 |
| LlamaIndex relative scores, five | 231 | 92 | 29 | 5 | 35 |
| LlamaIndex distribution scores, five | 235 | 95 | 29 | 3 | 29 |
| LangChain and LlamaIndex reciprocal rank, 50 per channel | 229 | 92 | 28 | 4 | 36 |
| LlamaIndex relative scores, 50 | 229 | 92 | 29 | 3 | 35 |
| LlamaIndex distribution scores, 50 | 231 | 95 | 28 | 5 | 35 |
| Rust stage2 | 149 | 41 | 19 | 6 | 118 |
| Rust stage3 | 149 | 41 | 19 | 6 | 118 |
| Rust exact only or any of five threshold variants | 149 | 41 | 19 | 6 | 118 |
| Each of the eight Rust policies with multipart | 234 | 100 | 19 | 9 | 36 |

With multipart, Rust identified nine lines the existing selector missed but dropped 36 it had found. It retained 6 of 11 [previously recovered lines](../../2026-12-14/hybrid-context/README.md) and 9 of the 34 preferred contextual citations from the prior paired review. The existing selector retained all 11 and 34 respectively. The three separately flagged uv filename context losses remain unresolved in that selector. Rust with multipart brought back one of those original IDs. ID retention does not grade alternative excerpts for equivalent context.

## Where the difference comes from

These follow-up comparisons were chosen after seeing the first results. Each cell gives lines, complete answers and controls, in that order. All rows start with the same wide hybrid candidates.

| Operation | Without multipart | With multipart |
| --- | ---: | ---: |
| Original order | 229 / 92 / 28 | 250 / 108 / 28 |
| Remove stage2 duplicates, preserve original order | 229 / 92 / 28 | 250 / 108 / 28 |
| Sort by adjusted implementation score alone | 164 / 50 / 22 | 244 / 107 / 22 |
| Rust with adjusted scores | 149 / 41 / 19 | 234 / 100 / 19 |
| Rust with original hybrid scores | 209 / 73 / 28 | 248 / 107 / 28 |

1. **Suppression made no difference to the five visible results.** Each policy removed the same 42 exact duplicate occurrences across 27 questions. No additional suppression fired. Restoring original order after filtering reproduced every wide result, both with and without multipart.
2. **Score adjustments mattered.** The adapter changed 7,163 of 8,805 candidate scores across 167 questions. Passing the original scores to Rust, with the same query, metadata and candidates, recovered 29 targets and lost 15 versus adjusted Rust with multipart. Single-part successes rose from 19 to 28. All eight policies again agreed within this score path.
3. **Ordering also mattered.** With original scores and multipart, Rust gained six lines and lost eight versus applying multipart directly to that same wide pool. The existing selector also starts from a short hybrid result, improving on wide-only multipart by another 11 net lines. The entire difference cannot be attributed to a single Rust setting.

The [synthetic controls](../../../../test_rust_rerank.py) show why zero experimental suppressions should be interpreted cautiously. Stage3 removed a renamed helper retained by stage2. Both stages also discarded one of two arithmetic helpers that used different divisors, 10 and 20. The strict profile kept both. These are diagnostic examples outside the 177 questions.

**Next experiment.** Preserve the existing short head and use Rust with original scores only to propose evidence for an uncovered clause. Test on fresh questions with genuine helper clones and similar functions that behave differently. Track current hits, contextual preferences and single-part controls before considering any rollout.

## What ran

The [eight policies](../../../rust_rerank_profiles.json) were frozen in `1b50b38` before scoring. The [environment parser](../../../../memory/retrieval_telemetry.py) ran in a temporary process environment. The installed Rust extension accepted each configuration and echoed the candidate scores. No service configuration, dependencies or defaults changed.

| Code profile | Structure minimum | Lexical minimum | Query distinction maximum |
| --- | ---: | ---: | ---: |
| Exact only, stage2, stage3 | 0.85 | 0.72 | 0.22 |
| Stage3, structure only | 0.75 | 0.72 | 0.22 |
| Stage3, lexical only | 0.85 | 0.62 | 0.22 |
| Stage3, distinction only | 0.85 | 0.72 | 0.34 |
| Stage3, stricter | 0.92 | 0.82 | 0.10 |
| Stage3, looser | 0.75 | 0.62 | 0.34 |

The three standard profiles pass null overrides and rely on native defaults. Exact only still reorders candidates for diversity. Stage2 enables helper boilerplate suppression in code mode. Stage3 also enables helper clone suppression. All other eligibility checks stayed in place. This code test cannot assess the documentation mirror rule.

- The [capture](../../../../scripts/capture_rust_pool.py) reproduced all 11 [archived runs](../../2026-12-14/hybrid-context/README.md), including model and fixture checks. The benchmark used 8,805 candidate occurrences, up to 50 per question. Source text stayed in temporary files. A hit requires the actual source line in a cited chunk. Complete means every requested line was present.
- The [runner](../../../../scripts/benchmark_rust_rerank.py) maps LanceDB `_relevance_score` to `relevance_score`, then uses the [Rest Proxy adapter](../../../../memory/retrieval_duplicates.py). Implementation queries can receive an adjusted `rank_score` before the Rust step. We checked the native call against the adapter's complete trace for each policy on the first question of every project, 88 checks. A second pass reproduced every original survivor-order hash and top five. This tests the Rust ranking step on embedded results. It does not replay a PostgreSQL deployment.
- With multipart enabled, the [selector](../../../../graphrag_core/code_evidence.py) sees the ordered survivors, original wide ranks and short-channel protected references before truncation. It cannot reintroduce suppressed rows. Single-part queries must keep their exact ordering. The existing opt-in path starts with the short hybrid top five and augments from the wide pool. The separate wide-only comparator uses the same starting candidates as Rust.
- We reran the [LangChain and LlamaIndex comparison](../README.md) from frozen channel lists and reproduced [fusion.json](../fusion.json) byte for byte. Libraries fuse up to five or 50 candidates per channel and may see a different union. Only the final budget is identical. This comparison covers specific fusion methods on previously inspected code questions. It does not establish general framework quality, performance on historical sources or the value of graph traversal.

## Reproduction

Follow the [pinned local setup and corpus mapping](../../2026-12-14/hybrid-context/README.md#reproduction) and the [isolated library replay](../README.md). Use the Rust-enabled project Python for the following steps. The [summary](summary.json) records the installed binary hash, input hashes, settings and changes to individual target lines. The [case file](cases.jsonl) groups identical results per question. Positions are one-based in frozen target order, with null for a miss. The [timings](timings.csv) are local diagnostics. Preparation is shared per question within each pass, native calls include trace generation, and selector times exclude retrieval. Do not add repeated preparation times or compare them to library end-to-end latency.

```sh
set -eu
umask 077
work=$(mktemp -d)
mkdir "$work/pools"
export PYTHONHASHSEED=57
for project in axum axum_siblings gin petclinic proxy pydantic pydantic_graph pydantic_models uv_client persistence uv_filename
do
  case "$project" in
    uv_client|uv_filename) repo=uv ;;
    gin) repo=gin-upstream ;;
    axum|axum_siblings) repo=axum ;;
    petclinic) repo=spring-petclinic-upstream ;;
    pydantic|pydantic_models|pydantic_graph) repo=pydantic-ai ;;
    proxy) repo=rest_proxy ;;
    persistence) repo=freqtrade ;;
  esac
  "$py" scripts/capture_rust_pool.py --project "$project" --repo "$repos/$repo" \
    --artifact "$artifact" --directory "$work/pools"
done
"$py" scripts/benchmark_rust_rerank.py --directory "$work/pools" --output "$work/output"
cmp "$work/output/cases.jsonl" benchmarks/reports/2026-12-15/rust/cases.jsonl
"$py" -m unittest test_rust_rerank test_hybrid_fusion
```
