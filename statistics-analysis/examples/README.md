# Synthetic demo case (NOT an official case)

`measurements.csv` is invented: two arms of six subjects each, a response, and a
site label. It is not experimental data and must not be cited. It exists so the
pipeline's behaviour is visible end to end and as the minimal-call example.

```bash
python3 scripts/stats_analyze.py \
  --input-dir examples/tiny_case \
  --output-dir /tmp/stats-demo
```

What you should see (illustrative output from this synthetic input):

```text
{"status":"complete","tables":1,"comparisons":1,"correlations":0,
 "contingency":3,"selfcheck_passed":true}
```

- n = 6 per arm → **n < 20, so normality is not testable** and the rank-based
  test becomes primary (Mann-Whitney U, p ≈ 0.005). Welch t is still reported as
  the sensitivity check (p < 0.001). This is the policy, not an accident.
- Cohen's d ≈ −4.9 with a bootstrap 95% CI; mean difference ≈ −3.0 with a
  Welch–Satterthwaite CI [−3.81, −2.23].
- `arm × site` gives a chi-square with a "min expected < 5" note — the engine
  says the approximation is rough instead of hiding it.

> The numbers above are an illustration produced from synthetic input, not a
> formal case result.
