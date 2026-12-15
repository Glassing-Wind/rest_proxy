# Supporting context within five citations

The optional embedded hybrid search restored **15 preferred original citations** and kept **19 preferred replacements**. The two choices tied in seven other cases. All 10 previously recovered lines on the original seven sets stayed visible, as did the extra recovery on the uv client set. On a separate Rust test, both reviewers preferred the displaced context in three of five swaps. Keep the feature opt-in.

## What the reviewers saw

The [last experiment](../hybrid-recovery/README.md) made 52 substitutions relative to the earlier clause and channel protections. Eleven added required source lines. This review covers every other substitution. A neutral line score can hide a useful example, definition or call site.

For each of the 41 questions, we reconstructed both alternatives and the four shared citations using the pinned Git blobs and the native Tree-sitter language pack with a 2,048 chunk size. We checked all 246 references against the recorded IDs, paths, ranges and SHA-256 digests. A and B were ordered by chunk digest. Each packet contained the question, both excerpts and the four shared excerpts, with source locations. Selector labels, expected lines and scores were hidden.

Three AI reviewers split the work with two independent judgments per pair. They agreed on 38 pairs (13 original, 19 replacement, six ties). A third assessment on the three disagreements favored the original for Gin's logger constructor and the graph storage declaration, and tied the two Axum redirect excerpts. The [82 judgments and reasons](reviews.json) were frozen at `d763b09` before revising the selector. These are AI judgments of marginal usefulness, with possible shared biases. The rule was developed on these pairs, so agreement here measures fit to the review.

| Decision | Pairs | Original shown | Replacement shown |
| --- | ---: | ---: | ---: |
| Prefer original | 15 | 15 | 0 |
| Prefer replacement | 19 | 0 | 19 |
| Tie | 7 | 2 | 5 |

- In `siblings-01` the original [stream adapter](https://github.com/tokio-rs/axum/blob/309d1bd9530eec2217134cb262760af1df42ee3b/axum-core/src/body.rs#L41-L112) connects the reader to the body implementation. A JSON-lines adapter showed a different path.
- In `code-08` the original helper shows which topic and URL are removed before new documentation chunks are stored. In `code-07` the replacement shows the fallback order when crawling a page yields empty XML.
- In `graph-06` preserving the class declaration identifies which persistence implementation owns the storage code. The proposed replacement showed copying during retrieval.

The [audit](audit.json) lists the paired locators, hashes and final choice for every review. Across the 121 two-part or longer questions the new check reversed 17 substitutions, including two ties. That retained 570 of the 605 citations shown before the recovery pass, up from 553. The other 35 substitutions include all 11 gains, the 19 preferred replacements and five ties. There were no additional swaps or changes to the leader.

## What changed

The [selector](../../../../graphrag_core/code_evidence.py) can veto the last proposed replacement. It checks for relevant declarations and examples, named references, links through query-related identifiers, coverage of different files and new action terms. A veto preserves the full preceding order and ends the pass. It leaves every other citation alone. It uses the existing excerpts without an extra search or access to the answer key. Tests cover unrelated declarations and tests in the same file, and linked evidence in a new file. The heuristic can still misread a comment, a shared name or the role of a file.

| Nine reviewed sets | Required lines out of 243 | Complete questions out of 121 |
| --- | ---: | ---: |
| Default | 191 | 72 |
| Earlier opt-in before recovery (`previous`) | 210 | 89 |
| Recovery at `18f9339` | 221 | 100 |
| Context check at `fa87e2d` | 221 | 100 |

The original seven sets scored 182/195 lines and 85/97 complete questions. The two later sets scored 39/48 and 15/24. All 28 one-part questions kept their original order, including one miss. Each previously covered target retained its identity. Pool coverage is 241/243 across the nine sets. The two remaining out-of-pool targets still cannot be recovered by reranking.

## Independent questions and a failed veto

An independent AI author prepared [12 Python questions and two controls](../../../hybrid_persistence.json) at `c3a59e4` after the original review. The index used only the 11 Python files under `freqtrade/persistence/` at `b66b0c3c9be9584f75277ac704541cb6a18e2dfd`. The default found 19/24 lines and completed eight questions. The [pre-change recovery search](before/persistence.json), [first context check](first-pass/persistence.json) and [corrected context check](persistence.json) each found 20/24 lines and completed nine. Both controls stayed correct. All four misses were present in the wide pool.

A second blind review compared all four recovery substitutions on this set, using the same two-opinion procedure. The only veto on the first pass went against both reviewers.

| Question | Evidence preferred by the reviewers | First check → final check |
| --- | --- | --- |
| persistence-03 | Both preferred the accessors passing the trade ID to the data wrapper over a bare order-recalculation signature. | Original → replacement |
| persistence-10 | Both preferred the helpers populating the in-memory lists that the proxy filters. | Replacement → replacement |
| persistence-11 | One preferred the offline proxy, the other tied. The shared excerpts already explain order deferral and scalar execution. The offline path and separate performance query both add little to that answer. | Replacement → replacement |
| persistence-12 | Both preferred the nullable tag column and its maximum length. The column alone does not supply the required truncation or fallback implementation. | Replacement → replacement |

The first version treated a lone declaration as valuable if other results used the same file. We now verify that the parser puts a retained body under that declaration in the same file. That removed the mistaken veto on `persistence-03` and retained both relevant class declarations on the original review. All five citations on every Python holdout question now match the recovery version. The Python set informed this correction and is now a regression set.

### Unseen Rust questions

We froze [12 multipart Rust questions and two controls](../../../hybrid_uv_filename.json) at `d548320` after the last selector change. The index contains all nine Rust files in [uv-distribution-filename/src](https://github.com/astral-sh/uv/tree/9c0eec664d58281c532e91318a9ed5935b4b7602/crates/uv-distribution-filename/src). It shares the uv revision with the earlier client benchmark but no source files. No selector adjustment followed these results.

The default, [pre-change recovery](before/uv_filename.json) and [final search](uv_filename.json) all found **20/24 lines and nine complete questions**. The final check did not veto any of the five recovery swaps. Two AI reviewers agreed on each of the five blind comparisons. The final choices preserved useful material in one case and lost useful context in three relative to the earlier selection before recovery.

| Question | Both preferred | Final selection | Evidence |
| --- | --- | --- | --- |
| filename-02 | Replacement | Replacement | The source archive parser explains how a known name resolves hyphen ambiguity. |
| filename-04 | Tie | Replacement | Both excerpts discuss wheels. Neither clarifies egg metadata. |
| filename-05 | Original | Replacement | The six-component parsing branch isolates the optional build tag. The accessor shows how to read it later. |
| filename-08 | Original | Replacement | The test verifies both platform tags, including the final segment. |
| filename-10 | Original | Replacement | Three accessors supply the Python, ABI and platform slices used in the compatibility check. |

All three missed preferences involved a swap inside one file. The guard largely defers to the previous ranking within a file, and a shared identifier can outweigh an example. An independent test of how well a candidate explains the requested operation is warranted before broader adoption.

The two one-part controls both missed under every five-result hybrid variant. The correct lines for `filetype` and `parse_expanded_tag` ranked 6 and 11 in the wider retrieval. One-part questions bypass expansion, so this change cannot fix them. The four missed multipart lines were also in the pool at ranks 10–14. Neither the reviewed set nor the new sets showed a loss in required lines versus the existing recovery selector.

## Verification and cost

Across all 11 sets the default found 230 of 291 required lines and completed 89 of 145 multipart questions. The recovery and revised versions each found 261 lines and completed 118 questions. All 32 single-question controls kept their order, with 29 correct. These totals combine development and evaluation questions. Use the separate Rust results above for the test after the final revision.

The pre-change run reproduced all nine archived recovery reports byte for byte. Two full runs of the final selector with different hash seeds produced identical JSON on every set. Each final run covered 437 files, 5,022 chunks and 177 questions. The local Jina v2 Base Code F16 checks covered 5,741 vectors per run (11 probes, 5,022 chunk embeddings and four matching query vectors per question). The runner verifies the loaded identifier and 768 dimensions, checks the on-disk GGUF digest and builds temporary indexes from pinned sources. Candidate hashes, controls, all other ranking variants and every unchanged citation agree with the comparator. The offline audit rejects a different substitution in place of a veto.

The [timing log](latency.csv) records paired searches, with `before` for recovery, `a` and `b` for the first Python check, and `c` and `d` for the final version. For the 242 final paired multipart observations on the nine reviewed sets, the median was 33.31 ms with the default and 64.07 ms with the option. The median paired increase was 29.70 ms. The 95th percentiles were 43.49 and 82.82 ms. This measures the whole opt-in path, including the query embedding and extra retrieval. It does not isolate the context check. Call order alternated within each set. The clocks exclude indexing and diagnostic reads. The separate Rust measurements overlapped other indexing on the same Mac. Timing variation is expected. Each question counts once for accuracy regardless of repeats.

Both text-only code reports reproduced exactly. The historical reader uses the unchanged shared clause selector. Its adapter and synthetic passage tests passed. This experiment measures embedded hybrid code search, with no changes to the document reader, server configuration or deployed search defaults.

## Reproduction

Run the [offline comparison](../../../../scripts/audit_multipart_context.py) from the Rest Proxy root. It checks the two live results against each other, including all modes, target positions, pool fingerprints and citation identities. The only permitted change is a complete return to the previous selection for that question.

```sh
set -eu
base=benchmarks/reports/2026-12-14
out=$(mktemp -d)
"$py" scripts/audit_multipart_context.py --old "$base/hybrid-recovery" --new "$base/hybrid-context" > "$out/audit.json"
cmp "$base/hybrid-context/audit.json" "$out/audit.json"
"$py" -m unittest test_multipart_hybrid test_multipart test_multipart_tools
```

For a live run use the [pinned local model and dependencies](../hybrid/README.md) with the [nine source sets](../hybrid-recovery/README.md) and the Freqtrade and uv revisions in the new fixtures. Set `repos`, `artifact` and `py` to absolute paths. Run once per seed (37 and 731). To reproduce the pre-change holdout, use a temporary export of the same runner with only the original ranking module restored.

```sh
set -eu
base=benchmarks/reports/2026-12-14/hybrid-context
out=$(mktemp -d)
export PYTHONHASHSEED=37
for project in uv_client pydantic_graph axum pydantic gin petclinic axum_siblings pydantic_models proxy persistence uv_filename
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
  "$py" scripts/benchmark_multipart_hybrid.py --project "$project" \
    --repo "$repos/$repo" --artifact "$artifact" --output "$out/$project.json" \
    --timings "$out/$project.time.json"
  cmp "$base/$project.json" "$out/$project.json"
done
mkdir "$out/prior"
git archive d548320 | tar -x -C "$out/prior"
git show 18f9339:graphrag_core/code_evidence.py > "$out/prior/graphrag_core/code_evidence.py"
(cd "$out/prior" && PYTHONPATH="$out/prior" "$py" scripts/benchmark_multipart_hybrid.py \
  --project persistence --repo "$repos/freqtrade" --artifact "$artifact" --output "$out/before.json")
cmp "$base/before/persistence.json" "$out/before.json"
(cd "$out/prior" && PYTHONPATH="$out/prior" "$py" scripts/benchmark_multipart_hybrid.py \
  --project uv_filename --repo "$repos/uv" --artifact "$artifact" --output "$out/transfer-before.json")
cmp "$base/before/uv_filename.json" "$out/transfer-before.json"
git show 6a30726:graphrag_core/code_evidence.py > "$out/prior/graphrag_core/code_evidence.py"
(cd "$out/prior" && PYTHONPATH="$out/prior" "$py" scripts/benchmark_multipart_hybrid.py \
  --project persistence --repo "$repos/freqtrade" --artifact "$artifact" --output "$out/initial.json")
cmp "$base/first-pass/persistence.json" "$out/initial.json"
```
