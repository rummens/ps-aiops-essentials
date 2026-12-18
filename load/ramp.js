// The morning ramp from profile.yaml, played on top of the background traffic.
// Every run in the course (baseline, predictive, KEDA) uses this same script.
//
// Writes /runs/<RUN_NAME>-k6.json - the runs/ folder of the repo, mounted into
// the management cluster's node.
import http from "k6/http";
import exec from "k6/execution";
import { Counter } from "k6/metrics";

const profile = JSON.parse(open("/scripts/profile.json"));
const TARGET = __ENV.TARGET_URL;
const RUN_NAME = __ENV.RUN_NAME || "baseline";
const SLOW_MS = 500; // a request slower than this counts against the SLO

const slowRequests = new Counter("slow_requests");

// The ramp only adds the difference between the peak and the weekday base at
// the ramp's clock time - the background job already plays the base.
// The live clock, not profile.ramp.at: reset-history.sh --ramp-at moves the ramp.
const hh = new Date().getUTCHours();
const baseAtRamp = profile.base.weekday[hh];
const extra = Math.max(0, profile.ramp.peak_rps - baseAtRamp);

// Per-minute latency without a huge raw output file: every request is tagged with
// its minute since start, and one always-passing threshold per minute makes k6 put
// that minute's p95 and slow-request count into the summary JSON.
const totalMinutes = profile.ramp.rise_minutes + profile.ramp.hold_minutes + profile.ramp.fall_minutes + 2;
const thresholds = {};
for (let m = 0; m < totalMinutes; m++) {
  thresholds[`http_req_duration{minute:${m}}`] = ["p(95)>=0"];
  thresholds[`slow_requests{minute:${m}}`] = ["count>=0"];
}

export const options = {
  thresholds,
  discardResponseBodies: true,
  // A new connection per request: kube-proxy balances connections, not requests, so
  // kept-alive connections would stay on the pods that existed before a scale-up.
  noConnectionReuse: true,
  scenarios: {
    ramp: {
      executor: "ramping-arrival-rate",
      startRate: 0,
      timeUnit: "1s",
      preAllocatedVUs: 100,
      maxVUs: 1500,
      stages: [
        { target: extra, duration: `${profile.ramp.rise_minutes}m` },
        { target: extra, duration: `${profile.ramp.hold_minutes}m` },
        { target: 0, duration: `${profile.ramp.fall_minutes}m` },
      ],
    },
  },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "p(99)", "max"],
};

export default function () {
  const minute = String(Math.floor((Date.now() - exec.scenario.startTime) / 60000));
  const res = http.get(TARGET, { timeout: "10s", tags: { minute } });
  if (res.timings.duration > SLOW_MS || res.status !== 200) {
    slowRequests.add(1, { minute });
  }
}

export function handleSummary(data) {
  // Absolute start time, so the k6 minutes line up with the timeline CSV.
  data.run = { name: RUN_NAME, start: new Date(Date.now() - data.state.testRunDurationMs).toISOString() };
  return {
    [`/runs/${RUN_NAME}-k6.json`]: JSON.stringify(data, null, 2),
    stdout: `run ${RUN_NAME}: p95 ${data.metrics.http_req_duration.values["p(95)"].toFixed(0)} ms, ` +
      `slow requests ${data.metrics.slow_requests ? data.metrics.slow_requests.values.count : 0}\n`,
  };
}
