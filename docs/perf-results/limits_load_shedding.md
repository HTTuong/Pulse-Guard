# Load shedding (F-24, lesson 37/04): the same series after the change

Box: 2 cores, the load generator on the same box; 40 s a run. Limits tried in flight (ingest / reads / writes): 16/20/4 first, 28/8/4, 32/4/4, and **30/6/4 chosen** (they add up to the 40 threads of the pool). A refused request is counted as failed by Locust: the "failed" column of the overview is 503 OVERLOADED, not an error of the code.

| run (30/6/4) | monitors | viewers | batches/s | ingest p50 / p95 ms | ingest refused | overview req/s | overview p50 / p95 ms | overview refused |
|---|---|---|---|---|---|---|---|---|
| ward50_v20 | 50 | 20 | 33.5 | 500 / 810 | 21 | 8.2 | 250 / 460 | 27 |
| ward50_v160 | 50 | 160 | 30.7 | 690 / 1000 | 102 | 68.9 | 51 / 480 | 1717 |

Before (docs/perf-results/limits_viewers_after_auth_release.md and limits_final.md): 160 views gave p50 5500 / p95 35000 ms with 20 failed, 240 views p50 35000 ms; 50 monitors with 20 views gave 22.6 batches/s with ingest p95 2100 ms.

Tries with other limits, the same ward50_v160 run:

| ingest/reads/writes | ingest refused of ~1000 | overview p95 ms |
|---|---|---|
| 16/20/4 | 768 | 990 |
| 28/8/4 | 216 | 670 |
| 32/4/4 | 42 to 67 | 370 to 230 |
| 30/6/4 | 102 | 480 |
