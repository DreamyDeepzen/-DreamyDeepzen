# SQL patterns that survive review

## Grain first

```sql
-- one row per arm (not one row per sample)
SELECT arm, COUNT(*) AS n, AVG(value) AS mean_value
FROM samples GROUP BY arm;

-- one row per sample: do not aggregate yet
SELECT sample_id, arm, value FROM samples WHERE value IS NOT NULL;
```

## Joining without row explosion

Check whether the key is unique in the table you join **to**:

```sql
SELECT COUNT(*) AS n, COUNT(DISTINCT site) AS n_site FROM sites;   -- n == n_site ?
```

If `n > n_site`, the join multiplies rows. Aggregate the many side to the key
first, then join:

```sql
WITH site_mean AS (
  SELECT site, AVG(value) AS mean_value FROM samples GROUP BY site
)
SELECT s.site, s.region, m.mean_value
FROM sites s JOIN site_mean m ON s.site = m.site;
```

The engine prints this check in `join_checks` with `unique: false` and the counts.

## NULL is not zero

```sql
SELECT COUNT(*) AS n, COUNT(value) AS n_value, COUNT(*) - COUNT(value) AS n_null
FROM samples;
```

`AVG(value)` ignores NULL. If the missing values are truly zero, use
`AVG(COALESCE(value, 0))` — and say which one you chose.

## Integer-coded labels

```sql
-- class = 1 / 2 / 3 is a category, not a magnitude
SELECT class, COUNT(*) AS n, AVG(strength) AS mean_strength FROM concrete GROUP BY class;
```

Never `AVG(class)`.

## Dates and ranges

```sql
SELECT * FROM measurements
WHERE datetime(date_col) >= datetime('2024-01-01')
  AND datetime(date_col) <  datetime('2024-02-01');
```

SQLite stores dates as text; compare with `datetime()` to make formats agree.
Check coverage: `SELECT MIN(date_col), MAX(date_col) FROM measurements;`

## Ranking and windows

```sql
SELECT arm, value,
       ROW_NUMBER() OVER (PARTITION BY arm ORDER BY value DESC) AS rn
FROM samples;
```

## Field explanation

The dictionary entry is the authority for meaning/unit. If the dictionary is
silent, the engine reports it as silent — write "meaning not given in the data
dictionary" rather than guessing from the column name.
