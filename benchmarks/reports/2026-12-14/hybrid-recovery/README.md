# Recovering implementation evidence within five citations

**10 of 21 previously missed lines recovered.** Each completed an additional question. All 172 required lines previously found on the original questions remained visible. The first result never changed. The default remains unchanged. A fresh evaluation found one additional line in 24 questions and showed why measuring only the answer key is insufficient.

| Multipart set | Default | Previous opt-in | Revised opt-in | All lines present, default → previous → revised |
| --- | ---: | ---: | ---: | ---: |
| [Gin](gin.json) | 21 | 23 | 23 / 24 | 9 → 11 → 11 of 12 |
| [Axum](axum.json) | 15 | 17 | 20 / 24 | 4 → 5 → 8 of 12 |
| [Spring Petclinic](petclinic.json) | 23 | 24 | 24 / 24 | 11 → 12 → 12 of 12 |
| [Pydantic AI](pydantic.json) | 15 | 17 | 19 / 24 | 4 → 6 → 8 of 12 |
| [Rest Proxy](proxy.json) | 38 | 44 | 48 / 51 | 12 → 18 → 22 of 25 |
| [Axum Core and Extra](axum_siblings.json) | 23 | 23 | 24 / 24 | 11 → 11 → 12 of 12 |
| [Pydantic AI models](pydantic_models.json) | 23 | 24 | 24 / 24 | 11 → 12 → 12 of 12 |
| **Original seven sets** | **158** | **172** | **182 / 195** | **62 → 75 → 85 of 97** |
| [uv client](uv_client.json) | 17 | 18 | 19 / 24 | 5 → 6 → 7 of 12 |
| [Pydantic Graph](pydantic_graph.json) | 16 | 20 | 20 / 24 | 5 → 8 → 8 of 12 |
| **Fresh sets** | **33** | **38** | **39 / 48** | **10 → 14 → 15 of 24** |
| **Combined** | **191** | **210** | **221 / 243** | **72 → 89 → 100 of 121** |

The three central columns count required implementation lines. A line qualifies only at the verified path and exact source offset within a single chunk. A complete answer here means every required line is present in the five returned chunks. It does not assess the quality of a generated explanation.

## Evidence retained and exchanged

The [audit](audit.json) identifies the original 21 by subtracting the previous opt-in hits from the 193 lines found within 50 candidates on the original seven sets. It lists all recoveries, all remaining misses and the source ranges and hashes exchanged in each revision. Eleven eligible lines are still missing. Two others, `gin-08` and `axum-12`, were outside the pool from the start. They require changes to candidate retrieval. The fresh questions stay out of this denominator.

- Both previously displaced experimental hits returned. `code-03` now includes `watcher.py:152` and `code-09` includes `research_evidence.py:42`. All lines labeled as hits under either the default or the previous opt-in were retained in both the original and fresh sets.
- Of 605 previous citation slots across the 121 questions, 553 retained the same citation. The other 52 changed one per question. Eleven changes added a scored line. The remaining 41 did not improve coverage. All 28 separate one-part controls retained the same order. One previously missed control stayed missing.
- A manual spot check found a tradeoff on `siblings-01`. Both required implementation lines stayed in place, but the [streaming context in body.rs](https://github.com/tokio-rs/axum/blob/309d1bd9530eec2217134cb262760af1df42ee3b/axum-core/src/body.rs#L41-L112) was replaced by a [JSON-lines adapter](https://github.com/tokio-rs/axum/blob/309d1bd9530eec2217134cb262760af1df42ee3b/axum-extra/src/json_lines.rs#L68-L133). The original context is more directly related to the question. The audit checks labeled evidence exhaustively. It does not establish that all other citations are equally useful.

The new pass is confined to eligible opt-in embedded hybrid searches. It reuses the verified short and wide reads with one query embedding and no additional database calls. It scores nearby implementation terms, action lines, local symbols, and definitions referenced by the original results. It discounts test scaffolding and skips common comment and import lines using heuristics. It preserves earlier clause winners, explicit hits, channel protections and promotions. One additional replacement at most is allowed, with at most two changes overall from the default. To displace a citation the candidate must score at least 50% higher for that question part and pass the other support checks. Neither citation ranges nor the five-result budget are expanded.

## Reliability and cost

The original seven sets were used to develop the rule. Trials that gained lines but lost existing ones were rejected. Two independently authored [fixtures were frozen](https://github.com/Glassing-Wind/rest_proxy/commit/b6df8a11a9cd755c76980ea5d2b0f249154eabe8) before scoring. The [selector](https://github.com/Glassing-Wind/rest_proxy/commit/46b495822afcdd0c310e6dbfe886657afab9cd6c) was committed before evaluating those fixtures. They cover all Rust sources in [uv-client/src](https://github.com/astral-sh/uv/tree/9c0eec664d58281c532e91318a9ed5935b4b7602/crates/uv-client/src) and all Python sources under [pydantic_graph/pydantic_graph](https://github.com/pydantic/pydantic-ai/tree/ec355a26da0053ac171a20ce407502171739fd7c/pydantic_graph/pydantic_graph) in separate indexes. The fresh gain came from `uv-12`. Treat that one gain as limited evidence of generalization.

Both live runs produced byte-identical JSON for all nine source sets, with different Python hash seeds. Across [242 paired multipart timings](latency.csv) the default median was 32.76 ms and the revised median was 62.86 ms. The median paired increase was 29.88 ms. The 95th percentiles were 43.31 and 87.13 ms respectively. Timings include the local query embedding and both retrieval stages when active. They exclude indexing, diagnostic searches and scoring. The order of the two calls alternated by question within each set. The CSV records elapsed nanoseconds separately from deterministic results. These are repeated observations on one Mac under varying load.

Each run covered 417 files, 4,842 chunks and 149 questions. The runner checked 5,447 vectors, comprising nine probes, all chunk embeddings and four equal query vectors for the live default, revised hybrid, wide hybrid and vector searches per question. The prior opt-in is a deterministic replay using the native short and wide candidates and separately retrieved text and vector ranks. The original 119 queries also matched the [archived reports](../hybrid-preservation/README.md) on every previous citation and target position, default, text and vector lists, wide leaders and candidate digests. The reports contain locators and hashes without code excerpts or embeddings.

Keep the default off until testing can distinguish useful context from incidental matches on new material. An appropriate next evaluation would have independent reviewers compare the changed citation pairs without seeing which selector proposed them, then test a stricter replacement rule on unseen repositories.

## Reproduction

Use the [same loopback model, artifact, environment and repositories](../hybrid-preservation/README.md) with the two extra pinned Git checkouts. Set `repos`, `py` and `artifact` as in that report. To reproduce the earlier selector itself use commit `fe6fa0e`. Run this from the current Rest Proxy root.

```sh
set -eu
base=benchmarks/reports/2026-12-14
out=$(mktemp -d)
for project in uv_client pydantic_graph axum pydantic gin petclinic axum_siblings pydantic_models proxy
do
  case "$project" in
    uv_client) repo=uv ;;
    gin) repo=gin-upstream ;;
    axum|axum_siblings) repo=axum ;;
    petclinic) repo=spring-petclinic-upstream ;;
    pydantic|pydantic_models|pydantic_graph) repo=pydantic-ai ;;
    proxy) repo=rest_proxy ;;
  esac
  "$py" scripts/benchmark_multipart_hybrid.py --project "$project" \
    --repo "$repos/$repo" --artifact "$artifact" --output "$out/$project.json" \
    --timings "$out/$project.time.json"
  cmp "$base/hybrid-recovery/$project.json" "$out/$project.json"
done
"$py" scripts/audit_multipart_recovery.py --old "$base/hybrid-preservation" --new "$out" > "$out/audit.json"
cmp "$base/hybrid-recovery/audit.json" "$out/audit.json"
"$py" -m unittest test_multipart_hybrid test_multipart test_multipart_tools
```

The [offline audit](../../../../scripts/audit_multipart_recovery.py) also accepts the checked-in report directories. It requires neither a model nor a running search service.
