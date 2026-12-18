// Constant extra traffic for a fixed time, on top of the background load.
// Used by the short burst (RATE=150, DURATION=3m) and the capacity sweep steps.
import http from "k6/http";

const TARGET = __ENV.TARGET_URL;
const RATE = Number(__ENV.RATE || 150);
const DURATION = __ENV.DURATION || "3m";

export const options = {
  discardResponseBodies: true,
  // A new connection per request: kube-proxy balances connections, not requests, so
  // kept-alive connections would stay on the pods that existed before a scale-up.
  noConnectionReuse: true,
  scenarios: {
    constant: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: 50,
      maxVUs: 1000,
    },
  },
  summaryTrendStats: ["avg", "p(95)"],
};

export default function () {
  http.get(TARGET, { timeout: "10s" });
}
