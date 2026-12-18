# AIOps Essentials — Autoscaling Kubernetes with Prometheus Metrics

Lab code for the Pluralsight course **AIOps Essentials (Autoscaling Kubernetes with Prometheus Metrics)**.

You build a predictive scaler from raw Prometheus metrics, measure whether it beats reactive
scaling, and compare it with KEDA, Cluster Autoscaler and Karpenter:

```
Node Exporter + cAdvisor ─▶ Prometheus (relabeling, recording rules)
        ─▶ history via the HTTP API ─▶ Python linear regression forecast
        ─▶ forecast metrics ─▶ alerting rules ─▶ Alertmanager ─▶ webhook receiver
        ─▶ MachineDeployment / HPA floor
```

Everything runs locally: a kind management cluster with Cluster API and its Docker provider (CAPD),
so node scaling is real and costs nothing. The demo workload is `checkout-api`.

## What you need

| Tool | Version used | Notes |
|---|---|---|
| Docker | Docker Desktop / Engine 29.x | **6+ CPUs and 12+ GiB memory** for Docker |
| kind | v0.33.0 | |
| clusterctl | v1.14.4 | Cluster API v1.14.4 |
| kubectl | v1.37 | |
| Python | 3.12+ | `pip install -r requirements.txt` in a virtualenv |
| jq, curl | any | |
| amtool | 0.32 | modules 7–8 — `amtool` from the Alertmanager release tarball (Homebrew has no `alertmanager` formula), or `docker run --rm --entrypoint amtool quay.io/prometheus/alertmanager:v0.32.0 …` |
| GNU date | coreutils | macOS: `brew install coreutils`, then `alias date=gdate` (module 4) |

Kubernetes 1.37 (kind node image pinned by digest), Prometheus 3.13 LTS, Prometheus Operator v0.96.0,
KEDA 2.21.2. All versions are pinned in `setup/lib.sh` and the manifests.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
./setup/up.sh m1                                                  # ~10-15 minutes
export KUBECONFIG=$PWD/capi-checkout.kubeconfig:$HOME/.kube/config
kubectl get nodes                                                 # the workload cluster
kubectl --context kind-capi-mgmt get machinedeployment            # the management cluster
```

Every command in the course names its cluster: the workload cluster is the current context from
`capi-checkout.kubeconfig`, the management cluster is always `--context kind-capi-mgmt`.
Keep **both** files in `KUBECONFIG` — with only the workload file, `--context kind-capi-mgmt` fails.

`./setup/up.sh mN` builds the lab up to the start of module N (safe to run again).
`./setup/down.sh` removes everything.

## Repository layout

| Path | What it is |
|---|---|
| `setup/` | Lab build scripts (`up.sh`, `down.sh`, numbered steps) and their manifests |
| `app/checkout-api/` | The demo workload (CPU cost per request is fixed) + its image workflow |
| `load/` | Traffic: `profile.yaml` (the daily shape), k6 scripts, k6 Jobs for the management cluster |
| `scripts/` | Lab tools: timeline recorder, history reset/generator, capacity sweep, CA timing profiles |
| `m2/` … `m9/` | Files used in each module's demos |
| `forecaster/` | The forecaster service (image `localhost:5001/forecaster:0.1`) |
| `scaler/` | The Alertmanager webhook receiver (image `localhost:5001/scaler:0.1`) |
| `capacity.yaml` | Capacity model settings, shared by the forecaster and the KEDA ScaledObject |
| `data/`, `models/`, `runs/` | Created by the demos (git-ignored) |

## Module by module

| Module | Start with | Demo files |
|---|---|---|
| 1 – Why reactive autoscaling arrives late | `./setup/up.sh m1` | `load/k6-baseline-job.yaml`, `scripts/timeline.sh` |
| 2 – Collecting scaling signals | `./setup/up.sh m2` | `m2/` |
| 3 – Relabeling and aggregation | `./setup/up.sh m3` | `m3/` |
| 4 – Querying the Prometheus API | `./setup/up.sh m4` + `./scripts/reset-history.sh` | `m4/extract.py`, `m4/clean.py` |
| 5 – Forecasting and capacity | as module 4 | `m5/`, `forecaster/` |
| 6 – Validating forecast accuracy | as module 4 | `m6/backtest.py`, `scripts/prepare_backtests.py` |
| 7 – Scaling from forecast alerts | `./setup/up.sh m7` | `m7/`, `scaler/` |
| 8 – Validating end to end | as module 7 | `m8/` |
| 9 – KEDA, Cluster Autoscaler, Karpenter | `./setup/up.sh m9` | `m9/` (`scripts/render-scaledobject.sh` first) |

## The history

Modules 4–6 need 4 weeks of metrics. `./scripts/reset-history.sh` generates them from
`load/profile.yaml` (the same profile the live k6 background traffic plays) and writes them into
Prometheus as TSDB blocks. It **wipes Prometheus**. Run it on a weekday; with `--ramp-at HH:MM`
the generated history puts the weekday morning ramp at the time of your live run.

## Troubleshooting

See [Agent.md](Agent.md) — it lists every pitfall we hit while building and testing this lab.

## License

Apache 2.0, see [LICENSE](LICENSE).
