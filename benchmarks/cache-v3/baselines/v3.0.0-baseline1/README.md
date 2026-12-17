# cache-v3 pre-optimisation baseline (CCO-P1)

Fixed-trajectory baseline captured before CCO-P2..P6 change context assembly
or cache strategy. Replay it with:

```powershell
cd backend
uv run --locked python scripts/evaluate.py context run `
  --suite ../benchmarks/cache-v3/suite.json --mode offline --profile full `
  --output-dir .artifacts/cache-v3-baseline/repro
```

The run must reproduce the deterministic call records and the trajectory
fingerprints in `baseline.json` (volatile fields such as latency, run ids,
model call ids and provider usage are excluded by design).
