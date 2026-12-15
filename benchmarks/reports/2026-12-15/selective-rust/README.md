# Can Rust fill missing parts of a five-citation answer?

December 15, 2026

**Keep the current defaults.** On new questions, selective Rust changed three lists of five citations without recovering any additional target lines. It also preserved every previously found target and all single-part results. The existing optional multipart selector still accounts for all five gains over default search.

## New code questions

We froze [18 Rust questions and three controls](../../../hybrid_fresh.json) and [16 Python questions and three controls](../../../hybrid_fresh_python.json) at `aed1aa9`. Separate question authors checked the exact source lines and enclosing functions without seeing ranked results. These are new modules in familiar projects. The policy was frozen in `adcfde3` before scoring this comparison. The fresh sample has 34 multipart questions, 75 target lines and six single-part controls. No question was excluded, including two that bypassed the selector because the text contained `-e` or `-1`.

| Method | Lines / 75 | Complete / 34 | Controls / 6 |
| --- | ---: | ---: | ---: |
| Default search | 59 | 20 | 5 |
| Existing optional multipart | 64 | 24 | 5 |
| With gap rules alone | 64 | 24 | 5 |
| With gap rules and Rust | 64 | 24 | 5 |

With Rust, uv scored 32/39 lines and 12/18 complete, and Freqtrade scored 32/36 and 12/16. The three native calls considered five, three and two eligible challengers. The rules alone chose different citations on two of those questions. None changed a hit.

- On `resolver-05` two index diagnostics traded places. The missing filter in `candidate_selector.rs` stayed out.
- On `resolver-10` an error declaration replaced an installable graph excerpt. Neither ordering implementation was in the pool.
- On `fresh-python-05` the pair list manager initializer replaced introductory code from the spread filter. Both requested lines remained visible.

These spot checks establish retention of the graded lines. They do not establish that all three changes improved supporting context. Nine missed lines already ranked fourth through ninth in the wide hybrid results. Both missing lines for `resolver-10` were outside the 50 candidates. See the [paired summary](fresh.json), [per-question receipts](fresh.jsonl), [uv inputs](corpus-fresh.json) and [Freqtrade inputs](corpus-fresh_python.json).

## Previously reviewed questions

| Method | Lines / 291 | Complete / 145 | Controls / 32 | Preferred context / 34 |
| --- | ---: | ---: | ---: | ---: |
| Default search | 230 | 89 | 29 | 15 |
| Existing optional multipart | 261 | 118 | 29 | 34 |
| With gap rules alone | 263 | 120 | 29 | 34 |
| With gap rules and Rust | 262 | 119 | 29 | 34 |

An early development pass displaced two preferred helpers. Pinning local definitions with bodies retained all 34 preferences from the [prior review](../../2026-12-14/hybrid-context/README.md) and all 11 previously recovered lines. The three separately flagged filename context losses predate this experiment. They were outside those 34 checks. Seven native calls produced six swaps and one veto. Only `filename-07` gained a line, in `wheel.rs` at 261. Rules alone also found `axum-04` in `state.rs` at 314. These sets informed the design and are regression checks. See the [summary](reviewed.json) and [receipts](reviewed.jsonl).

## Method and limits

The [experimental API](../../../../graphrag_core/selective_rust.py) takes a verified multipart answer and its authorized candidates. No server path enables it. It pins the first two, earlier promotions, channel protections, clause leaders, unique implementation cues and local definitions with bodies. Only a weak slot scoring at most 60% of the visible leader on every clause is eligible. A new candidate needs new cues and at least 75% of the leader's support with a score floor of five. At most 12 contenders within 75% of the strongest challenger compete for one slot.

The rules comparator proposes the strongest eligible support. The Rust arm uses the same gates, the five visible rows as context, a single clause, paths and original hybrid scores. Native exact-only diversity ranking can nominate one eligible challenger. It cannot reorder the retained citations. A context veto ends the attempt. The benchmark requires a verified native trace on every native call and fails on fallback. Unlike the [whole-list experiment](../rust/README.md), no implementation score adjustments enter Rust. The evaluation checks source lines and hashes and repeats with a second Python hash seed. It does not measure generated answer quality or claim a latency improvement.

**Next test.** Track which early hybrid results disappear when the short and wide lists are combined. Compare clause-specific retrieval for the two missing fork implementations against the existing shortlist, using new questions for the decision.

## Reproduction

Follow the [prior local setup](../rust/README.md#reproduction) to capture the 11 reviewed pools outside Git. The pinned uv and Freqtrade commits must be locally available. The harness reads committed blobs into temporary indexes and checks identical query embeddings. The local encoder's file fingerprint does not attest to resident weights. Use a new private work directory for captures.

```sh
set -eu
umask 077
work=$(mktemp -d)
mkdir "$work/fresh"
export PYTHONHASHSEED=37
"$py" scripts/benchmark_selective_rust.py --set fresh --repos "$repos" --artifact "$artifact" \
  --directory "$work/fresh" --output "$work/replay"
"$py" scripts/benchmark_selective_rust.py --set reviewed --directory "$reviewed_pools" --output "$work/replay"
for f in fresh.json reviewed.json fresh.jsonl reviewed.jsonl corpus-fresh.json corpus-fresh_python.json
do
  cmp "$work/replay/$f" "benchmarks/reports/2026-12-15/selective-rust/$f"
done
"$py" -m unittest test_selective_rust test_rust_rerank test_multipart_hybrid
```
