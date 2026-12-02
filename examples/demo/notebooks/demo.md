# Card payments

This notebook reads the `transactions` source, a synthetic year of card payments and transfers with a few patterns planted in it. Run all to fill it in.

The first cell picks the card payments. The cells below read it by its id, `card_payments`, so they run again whenever it does.

```sql {#card_payments}
select txn_id, ts, customer_id, merchant_id, amount, country
from transactions
where channel = 'card'
```

## Monthly totals

```sql {#monthly_totals}
select
  date_trunc('month', ts)::date as month,
  count(*) as payments,
  round(sum(amount), 2) as total
from card_payments
group by 1
order by 1
```

```vega-lite {#monthly_chart data=monthly_totals}
{
  "title": "Card payments by month",
  "mark": "bar",
  "encoding": {
    "x": {"field": "month", "type": "temporal", "timeUnit": "yearmonth", "title": "Month"},
    "y": {"field": "total", "type": "quantitative", "title": "Total"}
  }
}
```

## The burst week

Most weeks have about the same number of payments. One week in March has far more.

```sql {#weekly_counts}
select date_trunc('week', ts)::date as week, count(*) as payments
from card_payments
group by 1
order by 1
```

```sql {#burst_week}
select week, payments, round(payments / (select median(payments) from weekly_counts), 1) as times_a_normal_week
from weekly_counts
order by payments desc
limit 1
```

## Top customers

```sql {#top_customers}
select customer_id, count(*) as payments, round(sum(amount), 2) as total
from card_payments
group by 1
order by total desc
limit 10
```

A Python cell reads other cells as pandas DataFrames. It runs only when you run it.

```python {#top_share}
top = stelle.cell("top_customers")
year = stelle.sql("select sum(total) as total from monthly_totals")["total"][0]
print(f"The top ten customers made {top['total'].sum() / year:.1%} of the year's card spend.")
top.assign(share=(top["total"] / year).round(4))
```

## What the generator planted

This cell reads `transactions` itself, not `card_payments`, so changing the first cell leaves it alone.

```sql {#planted}
select coalesce(planted_pattern, 'none') as pattern, count(*) as transactions
from transactions
group by 1
order by 2 desc
```
