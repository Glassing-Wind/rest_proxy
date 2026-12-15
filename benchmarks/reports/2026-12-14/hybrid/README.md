# Live hybrid search with five citations

**Keep `multipart` opt-in.** On four additional projects the flag covered every required source line for 32 of 48 multi-part questions, up from 28. It completed five previously incomplete questions and lost one previously complete question. Across the four projects it gained six lines and lost three.

A separate replay started from the original five results and promoted candidates from the deeper search. It completed 33 of 48 while keeping all 28 previously complete questions intact. It still lost two individual targets on incomplete questions. This replay used two retrieval depths, so it needs a cost measurement before considering it for the live path.

## What we measured

Each cell counts required source lines in five results. The last column counts questions with all required lines for the default and current opt-in. The frozen Rest Proxy questions have been used before. The four outside projects were new to this benchmark.

| Project and language | Lines | Text | Vector | Hybrid default | First five of deeper hybrid search | Hybrid with flag | Start from original five | Complete questions with flag off → on |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [Gin, Go](gin.json) | 24 | 17 | 20 | 21 | 20 | 22 | 22 | 9 → 10 of 12 |
| [Axum, Rust](axum.json) | 24 | 16 | 14 | 15 | 14 | 15 | 16 | 4 → 5 of 12 |
| [Spring Petclinic, Java](petclinic.json) | 24 | 22 | 23 | 23 | 23 | 24 | 24 | 11 → 12 of 12 |
| [Pydantic AI, Python](pydantic.json) | 24 | 13 | 13 | 15 | 14 | 16 | 16 | 4 → 5 of 12 |
| **Four new projects** | **96** | **68** | **70** | **74** | **71** | **77** | **78** | **28 → 32 of 48** |
| [Rest Proxy, Python](proxy.json) | 51 | 41 | 25 | 38 | 39 | 43 | 44 | 12 → 18 of 25 |
| **Combined** | **147** | **109** | **95** | **112** | **110** | **120** | **122** | **40 → 50 of 73** |

We kept all 73 multi-part questions in the denominator. The query guard treated Rust `::` as an operator in `axum-03`, `axum-09` and `axum-12`, so only 70 triggered reranking. All 16 single-part controls retained their exact baseline order, with 15 of 16 targets found. A line is credited only if the correct file, line range and actual line at the chunk offset agree. This measures retrieval of specified evidence. Answer quality and the sufficiency of alternative evidence remain unmeasured.

## What caused the losses

The [embedded runtime](../../../../memory/embedded_runtime.py) normally asks for five results. For an eligible multi-part question it asks for 50, then applies the shared ranker. [LanceDB](../../../../memory/embedded_lance_runs.py) combines text and vector candidates with reciprocal rank fusion. Requesting 50 can change even the first five results.

1. **Retrieval depth** gained five lines and lost seven across all projects, changing the first result for five questions.
2. **Reranking the same wider pool** gained ten lines, lost none and preserved every first result. It recovered one of the seven displaced lines.
3. **Net effect** was 14 gained and six lost lines. Thirteen questions became complete, and three became incomplete. The six displaced targets were at ranks 6–15 in the wider pool. Of all 147 targets, 145 were reachable at depth 50. Both remaining targets, `gin-08` and `axum-12`, existed in the parsed chunks.
4. **Starting from the original five** gained 12 and lost two lines. It completed 51 of 73 questions, including all 40 previously complete ones. It kept the original leader in every case. This is a diagnostic in the runner. Production code still follows the opt-in path above.

For example, `gin-03` asks how the router orders middleware and where it invokes the next handler. The default found `combineHandlers` at rank four. Widening the search moved it to six. Reranking recovered `Next` from ten but did not restore `combineHandlers`. Even the diagnostic dropped the latter when choosing which result to replace.

The first three new projects and Rest Proxy exposed the depth issue. We then added the diagnostic and tested it against separately prepared Pydantic AI questions. There, starting from the original five retained every previously complete question but dropped the `as_part` line on `pydantic-08`. Keep this distinction when assessing how well the method transfers.

## Reproduction and scope

The [runner](../../../../scripts/benchmark_multipart_hybrid.py) reads only committed Git blobs. It builds separate temporary Ladybug and LanceDB stores with the installed native Tree-sitter language pack. Scoring uses the frozen targets only after retrieval. The first three external fixtures were frozen at `071a62c` and Pydantic AI at `aad1f92`. Each JSON file includes the corpus digest, fixture checksums, model settings, package versions, ranked citation hashes and target positions.

| Pinned source | Source scope | Files | Chunks |
| --- | --- | ---: | ---: |
| [Gin](https://github.com/gin-gonic/gin/tree/d3ffc9985281dcf4d3bef604cce4e662b1a327a6) | Go files excluding test files, test helpers, examples and test data | 57 | 195 |
| [Axum](https://github.com/tokio-rs/axum/tree/309d1bd9530eec2217134cb262760af1df42ee3b) | Rust files under axum/src excluding tests directories | 52 | 413 |
| [Spring Petclinic](https://github.com/spring-projects/spring-petclinic/tree/edf4db28affcc4741c79850a3d95bc3f177b5ff9) | src/main/java | 30 | 47 |
| [Pydantic AI](https://github.com/pydantic/pydantic-ai/tree/ec355a26da0053ac171a20ce407502171739fd7c) | Direct Python files under pydantic_ai_slim/pydantic_ai | 38 | 730 |
| [Rest Proxy](https://github.com/Glassing-Wind/rest_proxy/tree/e0f0a25476e55a3f7dfcef323bd8e9703b3a1c71) | Python under memory, tools/brain and graphrag_core | 133 | 1,488 |

The two complete runs produced byte-identical reports. Each run checked 3,234 live vectors, including one probe per project, all 2,873 chunks and four matching query embeddings per question across 89 questions. The runner checks response model identity, dimension, loaded-instance configuration and the local GGUF fingerprint. The fingerprint does not independently attest to resident weights. Inputs stay on the loopback service. The reports exclude embeddings and source text.

With the pinned commits available locally, set `artifact` to the Jina Embeddings v2 Base Code F16 GGUF, `repos` to the parent of the local repositories, and `py` to the Python executable with embedded dependencies. Use a running LM Studio server on loopback port 1234 and one loaded instance of `text-embedding-jina-embeddings-v2-base-code` with 8,192 context and 768 dimensions.

```sh
set -eu
out=$(mktemp -d)
for project in gin axum petclinic pydantic proxy
do
  case "$project" in
    gin) repo=gin-upstream ;;
    axum) repo=axum ;;
    petclinic) repo=spring-petclinic-upstream ;;
    pydantic) repo=pydantic-ai ;;
    proxy) repo=rest_proxy ;;
  esac
  "$py" scripts/benchmark_multipart_hybrid.py --project "$project" \
    --repo "$repos/$repo" --artifact "$artifact" --output "$out/$project.json"
  cmp "benchmarks/reports/2026-12-14/hybrid/$project.json" "$out/$project.json"
done
"$py" -m unittest test_multipart_hybrid
```

These results apply to the embedded runtime using Jina v2 Base Code and this set of repositories. They do not establish results for the standard PostgreSQL search, remote servers, other encoders or historical documents. Runtime and token savings were outside the benchmark.
