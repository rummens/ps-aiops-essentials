# Agent.md — pitfalls and working notes

Notes for anyone (human or AI agent) who builds, changes or debugs this lab. Every item
below actually happened while building and testing it (December 2026, kind v0.33.0,
Kubernetes 1.37.0, Cluster API v1.14.4, Prometheus Operator v0.96.0, Prometheus 3.13.5).

## Clusters and contexts

- **Keep both kubeconfigs in `KUBECONFIG`.**
  `export KUBECONFIG=$PWD/capi-checkout.kubeconfig:$HOME/.kube/config` — the workload file first
  (so it's the current context), kind's file second (so `--context kind-capi-mgmt` still exists).
  `export KUBECONFIG=capi-checkout.kubeconfig` alone breaks every management-cluster command with
  `context was not found for specified context: kind-capi-mgmt`. Use an absolute path (`$PWD/...`),
  a relative one breaks as soon as you `cd`.
- **The setup scripts never rely on `KUBECONFIG`.** `setup/lib.sh` has `mgmt` (kind's kubeconfig +
  `--context`) and `wl` (`--kubeconfig capi-checkout.kubeconfig`). Use them in new scripts.
- **macOS: the workload kubeconfig needs the load balancer's published port.**
  `clusterctl get kubeconfig` writes the container IP, which the Mac can't reach.
  `setup/02-workload-cluster.sh` rewrites it to `https://127.0.0.1:<port>`. Pods in the
  management cluster (Cluster Autoscaler) use the original Secret `capi-checkout-kubeconfig` instead.
- **`clusterctl init` returns before the provider webhooks answer.** Applying the cluster manifest
  right after can fail with `failed calling webhook ... connection refused`. `02-workload-cluster.sh`
  retries the apply; `01-management-cluster.sh` waits for all 4 controller deployments.

## Cluster API / CAPD

- **MachineDeployment name.** ClusterClass names MachineDeployments
  `<cluster>-<topology name>-<random>` by default. The ClusterClass in
  `setup/manifests/capi-checkout.yaml` sets `naming.template` (v1beta2 field; `namingStrategy`
  in v1beta1) so it's exactly `capi-checkout-md-0`, which every demo uses.
- **Worker replicas must stay unset** in `Cluster.spec.topology.workers.machineDeployments[]`,
  or the topology controller overwrites what Cluster Autoscaler sets. With the min/max
  annotations present, Cluster API defaults replicas to the min (2).
- **Annotations and labels go on the topology,** not on the MachineDeployment: Cluster API
  propagates them. Node labels propagate only for the `node.cluster.x-k8s.io/` and
  `node-role.kubernetes.io/` prefixes — that's why the pool label is `node.cluster.x-k8s.io/pool`.
- **`deletion.order: Newest` on md-0.** Prometheus's volume is a local-path PV, pinned to the worker
  it was created on. With the default `Random` order, `kubectl scale machinedeployment … --replicas=2`
  (the reset between comparison runs) can delete that worker: Prometheus and the history loader then
  stay Pending (`didn't match PersistentVolume's node affinity`) and `reset-history.sh` times out.
  Seen on the Mac 2026-12-18 (6 → 2 deleted both original workers). `Newest` keeps the oldest
  workers. Recovery if it happens: delete the PVC and PV, scale Prometheus to 1, rerun `reset-history.sh`.
- **CAPD workers report the whole Docker host as allocatable.** Without a fix, every worker
  on a 10-CPU Mac offers 10 CPU, and nothing ever goes Pending. `02-workload-cluster.sh` reserves
  `docker info` CPU/memory minus 2 CPU / 4 GiB through kubelet `system-reserved`, so each worker
  offers ~2 CPU / ~4 GiB. Changing the kubelet args in the ClusterClass templates later does NOT
  roll existing workers — recreate the cluster.
- **Node Exporter on CAPD sees the host, not the node.** Every node container shares the Docker
  host's kernel, so `node_cpu_seconds_total` is the host's CPU on every node.
  `nodepool:node_cpu_seconds:rate1m{nodepool="workers"}` = 2 × host usage, and the utilization
  ratio can go far above 1 on a big host. Requests/allocatable-based numbers are correct.
- **Measured CAPD node join:** scale-up decision → Machine Running ~40 s → Node Ready ~60 s
  (cloud sandbox, 2 CPU). Expect 1–2 min on a Mac. `reset-history.sh` uses
  `NODE_JOIN_MINUTES` (default 2) for the simulated reactive response — set it to your number.
- **Calico without encapsulation.** All CAPD nodes share one Docker network, so
  `02-workload-cluster.sh` sets the default IPPool to `ipipMode: Never`. With IPIP, cross-node pod
  traffic silently fails on hosts without the `ipip` kernel module (symptom: `metrics.k8s.io`
  `FailedDiscoveryCheck`, NodePorts refuse connections).
- **The local registry** (`localhost:5001`) works on CAPD nodes only because the kubeadm templates
  write `/etc/containerd/certs.d/localhost:5001/hosts.toml` and set containerd's `config_path`
  before kubeadm runs. kind's own `containerdConfigPatches` don't apply to CAPD nodes.

## Pod Security

- The ClusterClass enables Pod Security admission: **enforce `baseline`, warn `restricted`**.
  - `monitoring` and `local-path-storage` are labeled `privileged` (Node Exporter needs host
    access; local-path helper pods mount hostPath). Symptom without the label: the Prometheus PVC
    stays Pending with `violates PodSecurity "baseline:latest": hostPath volumes`. The provisioner
    retries with backoff, so after fixing the label, delete the PVC and the pod.
  - Our own workloads (`checkout-api`, forecaster, scaler, kube-state-metrics) set a full
    `restricted` securityContext. Without it every `kubectl apply` prints a long PodSecurity
    warning — ugly on camera.

## macOS notes (tested on the author's Mac, December 2026)

- **Keep the Mac awake for timed runs.** On battery with the lid closed it sleeps despite `caffeinate -i`, and
  the Docker VM clock pauses. k6 then loses minutes and the timeline vs k6 alignment breaks (seen 2026-12-17:
  11.5 min VM clock lag after wake). Ramps, the sweep and the comparison session need AC power and an open lid.
  After a sleep, the workload kube-controller-manager may hold expired service-account tokens. Its controllers
  then log `Unauthorized`, and a new node's CSR waited 3 min (node join 229 s instead of 30 s). Restart it before
  a take: `docker exec capi-checkout-<cp> sh -c 'crictl stop $(crictl ps -q --name kube-controller-manager)'`.
- **Image publishing:** `scripts/push-checkout-api.sh` builds and pushes `ghcr.io/rummens/pluralsight-aiops-checkout-api:v1`
  (amd64 + arm64) with a token. A new GHCR package is private, so make it public once.

- **amtool:** Homebrew has no `alertmanager` formula. Use the darwin tarball from the Alertmanager
  release page, or the container: `docker run --rm --entrypoint amtool quay.io/prometheus/alertmanager:v0.32.0
  --alertmanager.url=http://host.docker.internal:9093 …` (the port-forward on the Mac is reachable as
  `host.docker.internal` from Docker Desktop).
- **`alias date=gdate` doesn't reach `xargs`.** `… | xargs -I{} date -u -d @{}` runs the BSD binary
  (`date: illegal option -- d`). Use `gdate` there, or command substitution.
- **File modes of a copied (not cloned) repo.** A working copy whose files are `0600` builds images that
  crash with `python: can't open file '/app/forecaster.py': [Errno 13] Permission denied` — the
  containers run as UID 65534 and `COPY` keeps the mode. A `git clone` checks out `0644`;
  for a copy run `chmod -R go+rX .` before building.
- **Homebrew's kubectl can be shadowed** by Docker Desktop's older `/usr/local/bin/kubectl` (v1.34 is out
  of the supported skew for 1.37). Check `kubectl version --client`.
- **Measured CAPD node join on a Mac (15 Docker CPUs):** CA scale-up decision → Node Ready ~45–48 s;
  receiver write → Node Ready ~31 s. `NODE_JOIN_MINUTES=1`.

## checkout-api and load

- **Publish the image before the first `./setup/up.sh`.** The manifests pull
  `ghcr.io/rummens/pluralsight-aiops-checkout-api:v1`. Push the tag `checkout-api-v1` (the GitHub
  Actions workflow in `.github/workflows/checkout-api-image.yaml` builds amd64 + arm64) and set the
  GHCR package to **public**, or every pull ends in `ImagePullBackOff`. The workflow file is not in the repo
  yet; `scripts/push-checkout-api.sh` does the same build + push by hand (token with `write:packages`).

- **No liveness probe on checkout-api, lenient readiness.** It's a Python app: under overload the
  `/healthz` request waits behind busy request threads. With a 1 s liveness probe the pods were
  restarted in the middle of the ramp, which ruins the measurement.
- **k6 runs in the management cluster** and hits the NodePort `30080` on the workload
  **control-plane** node (stable — workers come and go). `scripts/load-k6-config.sh` writes the
  URL into the ConfigMap `k6-target`; rerun it after rebuilding the workload cluster or editing
  anything in `load/`.
- **k6 results land in `runs/`** through a hostPath mount (`runs/` is mounted into the kind
  node as `/runs`). That's why the k6 Jobs run as root.
- **CPU limit = request (500m).** Without a limit, overloaded pods borrow spare host CPU and no ramp
  ever shows throttling (measured: 0 slow requests, `throttle_ratio` NaN in the sweep). With the limit,
  the pressure shows up as throttling and tail latency, which is what the course talks about.
  CFS throttling starts at ~0.33–0.38 cores per pod (well below the limit), so `capacity_sweep.py`'s
  probe stops at the last unthrottled step (~103 rps/replica), and no step targets less than the
  k6-background rate (~65 rps in the evening). Sweep 2026-12-18 20:56 UTC: all 4 checks, 94 rps/replica.
- **k6 opens one connection per request (`noConnectionReuse: true`).** kube-proxy balances
  *connections*, not requests. With keep-alive, the connections opened before a scale-up stayed on the
  old pods: 2 pods throttled at ~100 % for the whole plateau while new pods served ~40 rps, and the HPA
  average (63 %) never asked for more (127,747 slow requests, p95 1.17 s — an artifact). Real users open
  new connections all the time, so per-request balancing is the honest model. The cost: ~27k TIME_WAIT
  sockets in the k6 pod at 600 rps, right at the default ephemeral port range (~28k), so
  every k6 Job sets the safe sysctl `net.ipv4.ip_local_port_range: 1024 65535`. Tested: 600 rps for
  2 min, 0 failed of 72,000.
- **Don't use `k6 --out csv`.** At ramp rates it writes ~150 MB per 7 minutes. `ramp.js` tags every
  request with its minute and adds always-passing thresholds per minute, so the summary JSON holds
  per-minute p95 and slow-request counts (that's what `m8/compare.py` plots).
- **Ramp peak 600 rps** is sized for ~94 rps per replica (sweep with the CPU limit) and 2 replicas per worker: 2 workers can't
  hold it, so at least 1 node gets added. If you change `WORK_MS`, the worker size or the profile,
  check that the baseline still leaves pods Pending.

## Prometheus and the operator

- **Config changes take 60–75 s to arrive.** The operator renders the config into a Secret, and
  the kubelet refreshes mounted Secrets about once a minute. "Within one scrape interval" is
  wrong; wait ~75 s after applying a ServiceMonitor, ScrapeConfig, PrometheusRule or
  AlertmanagerConfig.
- **The CRDs need server-side apply** (`kubectl apply --server-side`), they're too big for the
  last-applied annotation. Same for KEDA.
- **kube-state-metrics needs `honorLabels: true`.** Without it, its `namespace`/`pod` labels
  collide with the target labels and arrive as `exported_namespace`, and the requests recording
  rule matches nothing.
- **Generated job labels:** ServiceMonitor → the Service name (`node-exporter`);
  ScrapeConfig → `scrapeConfig/monitoring/kubelet-cadvisor`.
- **`prometheus_tsdb_lowest_timestamp_seconds` returns nothing** — this Prometheus doesn't scrape
  itself. Use `min_over_time(timestamp(<recorded series>)[35d:10m])`.
- **Gaps shorter than 5 minutes are invisible in range queries** (lookback). The generated history
  uses an 8-minute "short" gap so the cleaning demo has something to find.
- **`interpolate(limit=5)` partially fills long gaps.** `m4/clean.py` measures gap runs and only
  fills runs ≤ 5 min.
- **AlertmanagerConfig is `v1alpha1`.** Operator v0.96.0 serves `v1beta1` only with its conversion
  webhook installed, which this lab doesn't do.
- **The operator adds a `namespace="monitoring"` matcher** to AlertmanagerConfig routes. Alerts
  (and `amtool` test alerts) need the label `namespace=monitoring`, or they never reach the receiver.

## The history (`scripts/reset-history.sh`)

- It **wipes Prometheus** (scale to 0, `rm -rf` the TSDB, promtool blocks, scale to 1). Anything a
  comparison run needs must be in `runs/` first.
- The loader pod mounts the PVC with `subPath: prometheus-db` — the operator uses the same sub path.
- Recorded series in the history have **exactly the label sets** the live recording rules produce, so
  history and live data form one series. `kube_deployment_spec_replicas` and `node:nodepool:info` in
  the history don't carry kube-state-metrics' target labels — wrap them in `max()`/`count()`
  (as `scripts/prepare_backtests.py` does).
- The 2 real worker names are used for the first 2 workers in the history, so `count(node:nodepool:info)`
  doesn't double for 5 minutes after a reset.
- Run it on a **weekday**: the calendar features know the day.
- The generated traffic has day-to-day level changes, weekly growth and slow wander
  (`load/profile.yaml`). Without them `same_time_last_week` predicts everything and the model
  looks unrealistically good. Even with them, the error barely grows from 15 to 60 minutes.

## Forecaster and receiver

- **`imagePullPolicy: Always`** on both: every retrain rebuilds the same tag, and nodes keep the
  cached old image with `IfNotPresent`.
- **The receiver runs with `strategy: Recreate`.** With a rolling update, `kubectl logs deploy/scaler`
  right after `rollout status` can show the terminating old pod.
- **Re-applying `m7/scaler-deployment.yaml` resets `DRY_RUN=true`.** Check
  `kubectl -n monitoring get deploy scaler -o jsonpath='{.spec.template.spec.containers[0].env}'`
  before a live run.
- **Alertmanager doesn't re-send an unchanged alert** before `repeatInterval` (5m). An `amtool` repeat
  of the same alert produces no delivery. A changed *annotation* (same labels) is not a change for
  Alertmanager either: it goes out only with the next repeat (5m) — and an `amtool` alert without
  `--end` auto-resolves after `resolve_timeout` (5m), so in practice it may never be delivered as
  firing (tested on the Mac: `desired=3` then `desired=99` → only `2 -> 3`, then `resolved`).
  To show the 99-node clamp, restart `alertmanager-scaling-0` first or send it as the first alert.
- **A group whose delivery failed can sit in retry backoff** for minutes, even after the receiver is
  fixed. For clean takes, restart `alertmanager-scaling-0`.
- **Cluster Autoscaler removes pre-provisioned nodes** that are still empty. With
  `scripts/ca-profile.sh fast` (1 min) it removed forecast-added nodes before the ramp arrived. Use
  the `comparison` profile (20 min unneeded) for predictive runs.
- **The real forecast alerts fire on their own every weekday morning** (ramp at 09:00 UTC by default).
  Record demos that send alerts by hand outside that window, or move the ramp with
  `reset-history.sh --ramp-at`.

## KEDA (2.21.2)

- Deployment names are `keda-operator`, `keda-metrics-apiserver` and `keda-admission`
  (not `keda-operator-metrics-apiserver`).
- `transfer-hpa-ownership` + `horizontalPodAutoscalerConfig.name: checkout-api` keeps the existing
  HPA name; tested. The forecast trigger shows up as External metric `s0-prometheus`
  (AverageValue = `rps_per_replica`).
- `READY`/`ACTIVE` read `Unknown` for up to a minute after the apply.
- Fallback tested: forecaster scaled to 0 → guarded query returns nothing →
  `ignoreNullValues: "false"` makes it an error → `FALLBACK True` after ~3.5 min, replicas held
  (`currentReplicasIfHigher`).
- `m9/checkout-scaledobject.yaml` is rendered from the template by `scripts/render-scaledobject.sh`
  (git-ignored) — rerun it whenever `capacity.yaml` changes.

## Failure-mode testing

- **`kubectl set env` restarts the pod.** To show a forecaster that runs but can't forecast, cut its
  network instead: `m8/break-forecaster-prom-url.sh` applies an egress NetworkPolicy (DNS only).
  The forecast gauges then stay at their last value while `forecast_last_success_timestamp_seconds`
  ages — that's the stale-but-healthy case the freshness guard exists for. A restarted pod has no
  last values at all.

## Testing notes (cloud sandbox only)

The lab was tested in a Linux cloud sandbox, not on the author's Mac. The sandbox needed extras
that are **not** part of the repo: kubelet `failCgroupV1: false` (cgroup v1 host), containerd
`restrict_oom_score_adj = true`, and an HTTPS proxy + CA inside the nodes. If you test in a
similar sandbox, keep those in a separate test harness — never in the learner-facing manifests.
