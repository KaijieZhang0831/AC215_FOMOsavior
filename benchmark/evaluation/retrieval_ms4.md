# Retrieval evaluation (Milestone 4, 2026-11-21)

Does the retriever find the documents an answer rests on? No LLM is called: `python -m agent retrieval-eval`
(src/agent/agent/retrieval_eval.py) asks each question as the user typed it and compares the documents of the
top 5 results with the question's `evidence_docs`.

- **Questions**: the 131 of 500 in `benchmark/questions/questions_ms3.json` that name evidence documents
  (230 document ids: 145 release notes, 47 READMEs, 38 HN stories), written before vector retrieval existed.
- **Corpus**: data version `fa1124059b1db141` (2026-10-28), 80,863 current documents; the same version the
  questions were written against.
- **Keyword** (`FOMO_RETRIEVER=corpus`): the deployed agent's retriever until now, whole documents ranked by
  the share of query words they contain.
- **Vector** (`http`): the retrieval service `fomo-rag-api` on Cloud Run, index
  `rag/vector_db_20261121T201024Z.tar.gz`: 139,307 chunks from every README and HN story and each
  repository's 10 most recent release notes (15,551 documents). That scope holds 218 of the 230 evidence
  documents; the rest are older release notes, which only the keyword side can reach.
- **Hybrid**: both, merged by reciprocal rank fusion per document (`HybridRetriever`).

| retriever | Hit@5 | Recall@5 | MRR |
|---|---|---|---|
| keyword | 0.176 | 0.144 | 0.139 |
| vector | 0.649 | 0.541 | 0.541 |
| hybrid 1:1, 2 chunks per document | 0.580 | 0.446 | 0.389 |
| hybrid 1:3, 2 chunks per document | 0.634 | 0.516 | 0.536 |
| hybrid 1:10, 2 chunks per document | 0.634 | 0.516 | 0.540 |
| hybrid 1:3, 1 chunk per document | 0.672 | 0.576 | 0.544 |
| **hybrid 1:10, 1 chunk per document (default)** | **0.672** | **0.576** | **0.549** |
| hybrid 1:3, 1 chunk per document, pool 40 | 0.687 | 0.581 | 0.528 |

Weights are keyword:vector; pool is how many results each side contributes (20 unless stated).

Hit@5 by question category, keyword / vector: release_content (47 questions) 0.15 / 0.60, what_is (37)
0.38 / 0.92, unanswerable_partial (10) 0.00 / 0.60, unanswerable (9) 0.00 / 0.56, decision_context (8)
0.12 / 0.62; the other categories have 6 questions or fewer.

## How the two rankings are merged

Hybrid retrieval uses weighted reciprocal rank fusion (RRF). Each retriever returns its own ranking of up to
20 results. A document's score is the sum of what each ranking gives it:

```
score(d) = w_keyword / (k + rank_keyword(d)) + w_vector / (k + rank_vector(d))

k         = 60        the constant from the RRF paper (Cormack et al., 2009)
w_keyword = 1
w_vector  = 10        set with FOMO_HYBRID_WEIGHTS="1:10"
```

- Ranks start at 1 and are counted per document: several chunks of one document count once, at the rank of
  the best chunk. A ranking that does not contain the document adds 0.
- The scores of the two retrievers are never compared (share of query words against cosine similarity);
  only the ranks are used.
- The five documents with the highest score are returned, one chunk each.

What the weights do, with k = 60:

| document | score |
|---|---|
| vector rank 1 only | 10 / 61 = 0.1639 |
| vector rank 20 only | 10 / 80 = 0.1250 |
| keyword rank 1 only | 1 / 61 = 0.0164 |
| vector rank 7 and keyword rank 1 | 10 / 67 + 1 / 61 = 0.1656 |

So every vector hit ranks above a document that only keyword search found, and agreement between the two
lists can lift a document a few places (here from 7th to 1st). Keyword-only documents fill the result when
the vector list is short or the retrieval service is down.

Code: `HybridRetriever.retrieve` in `src/agent/agent/retrieval.py`; tests in `src/agent/tests/test_hybrid.py`.

## Reading

- Keyword retrieval finds an evidence document for 23 of 131 questions, vector retrieval for 85; only 3 are
  found by keyword alone. Equal weights therefore make things worse than vector alone.
- One chunk per document matters more than the weight: with two, five results cover about three documents.
- The default (1:10, one chunk per document, pool 20) is better than vector alone on all three measures and
  keeps the keyword side as a fallback when the retrieval service fails. Pool 40 with 1:3 finds two more
  questions but ranks the evidence lower; with 131 questions that difference is not a reason to prefer it.

## End to end (85 test questions)

`python -m training evaluate --retriever hybrid --retriever-url <fomo-rag-api>` on 2026-11-21: the same models,
prompts, data version and rubric judge as the keyword run of 2026-11-12
([project history, "Run 2"](../../docs/project-history.md#run-2-2026-11-12-team-project-ac215-508704), deployed setup); only
the retriever differs. 27 of the 85 questions are among the 131 above.

| | keyword (2026-11-12) | hybrid (2026-11-21) |
|---|---|---|
| behaviour accuracy | 0.494 | 0.565 (48 / 85) |
| behaviour accuracy, lenient | not recorded | 0.600 (51 / 85) |
| rubric coverage | 0.306 | 0.337 |
| items passed | 14 | 11 |
| red flags | 12 | 12 |
| errors or timeouts | 2 | 0 |

- Behaviour improved by six questions. Of the 44 questions that should be answered, 7 were refused (16%);
  of the 11 that should be refused, 9 were.
- Answer coverage is within run-to-run noise of the keyword run, and three fewer answers passed every rubric item.
- Coverage is lowest where retrieval improved most: release_content 0.083 (10 questions), what_is 0.264 (11).
  The documents are found but the answers do not cover the rubric, so the next limit is what the planner and
  the answer step do with retrieved text, not retrieval.
- The two runs are nine days apart and not paired per question; a same-day keyword run would settle the small
  differences. The full report of the hybrid run is `gs://fomosavior-dvc-508704/evaluation/ms4/report_hybrid_20261121.json`.

Note, Nov 21: about ten minutes after this run finished, Google restricted Gemini access for the team project
(403 PERMISSION_DENIED on every call), the same kind of restriction as on Nov 6. Until the appeal is accepted,
the deployed app cannot answer and this run cannot be repeated. The retrieval service, the index and
`python -m agent retrieval-eval` do not call Gemini and still work.

## Limits

- These are the questions whose answers rest on text. Questions answered from the metrics database (SQL) are
  not measured here, so this is not the accuracy of the whole system.
- 93 of the 131 questions are in the fine-tuning train split. Retrieval was not trained on anything, so this
  does not bias the comparison, but these numbers must not be mixed with the tuned model's scores.
- Categories other than release_content and what_is have 10 questions or fewer.
- Latency (about 1.0 s per query for each side, measured from Cloud Shell against a one-CPU instance) and
  four timeouts of the vector service in one run of 131 back-to-back requests are why the service gets a
  warm instance and why the hybrid falls back to keyword results.
