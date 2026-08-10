# RAG Tuning rag-v1-20260804

Split: acceptance | Cases: 40 | Scope: legacy
Embedding requests: 40

Vector baseline: Recall@5=0.7250, Recall@10=0.7500, MRR=0.4996, Leakage=0.0000

| Candidate | Factor | RRF K | Vector | Lexical | Lexical min | Recall@5 | Recall@10 | MRR | Leakage | Changed | Gate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| k5_l010 | 4 | 5 | 1.00 | 0.10 | 0.05 | 0.7250 | 0.7500 | 0.4996 | 0.0000 | 30 | PASS |

Selected candidate: k5_l010
