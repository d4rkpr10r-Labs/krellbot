# Additional local comparisons on shared Linux

Each row covers all 30 paired cold and warm runs of the same 100,000-bar
workload, with a fresh population on the original 19cf7cae control.
Control ran first. The machine also ran other work during collection.
These samples cannot certify a dedicated workstation or establish a
causal speedup. Joe still needs to designate the fixed machine. The
[measurement instructions](https://github.com/d4rkpr10r-Labs/krellbot/blob/b6da33ae1f90a9da419c49b5037987c7d67eb435/bench/fixed-runner.md)
require a fresh complete run on the trusted integration.

| Snapshot | State | Control median, ms | Candidate median, ms | Reduction | Detail p95, ms | Worst detail, ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [49225970](local-49225970.json) | cold | 32,300.5 | 15,238.5 | 52.82% | 175 | 229 |
| [49225970](local-49225970.json) | warm | 35,497.0 | 18,439.0 | 48.05% | 196 | 229 |

The timing gate requires at least 25% lower medians for **each** state,
detail p95 strictly below 250 ms, and unchanged ordered events, receipts,
fills and final cash. The 29th sorted detail time is p95. A slower maximum
remains part of the population. No samples were removed. The two roles in
each pair use matching browser, hardware and workload fingerprints.
The Python lock of the original application predates WebSocket support.
These experiments do not alter the checked-in baseline.

## 49225970

Includes the spot fill inspector and the exact reference checkouts. Predates the #1024 keyboard and client corrections, the #1005 stop handoff, the #946 clock fixtures and #1132.

- Candidate commit `49225970ff59e035a184bc8155e7bef3a5597fcd`
- Application tree `0d41c6a7d911d0974b80274518e15784448b949d`
- Comparison SHA-256 `787ce5cc2bbbca6db2d0744fd9fddab7d0ee0f1d2f8f87c2413b8707784864f9`
- Local package file `local-candidate.bundle` has SHA-256 `2f84fbd694672863b914866d162af9c65a614722fccfc75da7c887eda7ae4e25`
- [Summary and raw file identities](local-49225970.json)
