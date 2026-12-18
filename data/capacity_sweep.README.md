# Capacity sweep

- run: 2026-12-18 20:56 UTC
- grid: replicas [2, 4, 6], load [15, 35, 55, 75, 90] % of 103 rps per replica, 2 min warm-up + 4 min measurement per step
- cluster: v1.37.0

## Acceptance checks

- [x] replicas constant and equal to level
- [x] achieved rps within 5% of target
- [x] throttle ratio < 0.05
- [x] cpu per replica linear in rps per replica (R² = 0.990 > 0.9)
