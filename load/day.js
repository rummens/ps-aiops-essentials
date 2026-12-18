// Background traffic: plays the quiet base curve from profile.yaml in real time,
// around the clock, for 7 days. The morning ramp is NOT included here - ramp.js
// adds it on top when a run needs it.
import http from "k6/http";

const profile = JSON.parse(open("/scripts/profile.json"));
const TARGET = __ENV.TARGET_URL;
const STEP_MIN = 5;

function baseAt(date) {
  const weekend = date.getUTCDay() === 0 || date.getUTCDay() === 6;
  const curve = weekend ? profile.base.weekend : profile.base.weekday;
  const h = date.getUTCHours();
  const next = curve[(h + 1) % 24];
  const frac = date.getUTCMinutes() / 60;
  return curve[h] + (next - curve[h]) * frac; // linear between hourly points
}

function buildStages() {
  const stages = [];
  const now = new Date();
  for (let m = STEP_MIN; m <= 7 * 24 * 60; m += STEP_MIN) {
    const t = new Date(now.getTime() + m * 60000);
    stages.push({ target: Math.round(baseAt(t)), duration: `${STEP_MIN}m` });
  }
  return stages;
}

export const options = {
  discardResponseBodies: true,
  // A new connection per request: kube-proxy balances connections, not requests, so
  // kept-alive connections would stay on the pods that existed before a scale-up.
  noConnectionReuse: true,
  scenarios: {
    background: {
      executor: "ramping-arrival-rate",
      startRate: Math.round(baseAt(new Date())),
      timeUnit: "1s",
      preAllocatedVUs: 20,
      maxVUs: 200,
      stages: buildStages(),
    },
  },
  summaryTrendStats: ["avg", "p(95)"],
};

export default function () {
  http.get(TARGET, { timeout: "5s" });
}

export function handleSummary() {
  return {}; // a background job has nothing worth summarizing
}
