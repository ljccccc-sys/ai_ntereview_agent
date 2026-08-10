# RAG Tuning question-scope-v1-20260805

Split: acceptance | Cases: 20 | Scope: legacy
Embedding requests: 20

Vector baseline: Recall@5=0.9000, Recall@10=0.9500, MRR=0.8412, Leakage=0.0000

| Candidate | Factor | RRF K | Vector | Lexical | Lexical min | Recall@5 | Recall@10 | MRR | Leakage | Changed | Gate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| k5_l010 | 4 | 5 | 1.00 | 0.10 | 0.05 | 0.9000 | 0.9500 | 0.8412 | 0.0000 | 12 | PASS |

Selected candidate: k5_l010
