# Charts

A ` ```chart ` fence holds a Chart.js 4 config as JSON. No functions — JSON cannot carry them. Invalid JSON gives a WARN and an inline error box.

- Bar: comparisons between categories. More than ~8 categories or long labels (queries, store names) — horizontal bar, `"indexAxis": "y"`.
- Stacked bar: parts of one total per category (relevant + junk per variant, new names per month by source) — `"stacked": true` on both `scales.x` and `scales.y`.
- Line: time series.
- Pie/doughnut: at most 5 slices; otherwise use bar.
- Axes: units go in `scales.<axis>.title`; a percentage axis gets `"max": 100`. A bar axis starts at zero; to show close values (NDCG 0.84 vs 0.86) use a line with `min`/`max` or value labels.
- Text and grid follow the page theme; series use the Chart.js default palette. Set `backgroundColor`/`borderColor` only when a series needs a fixed colour.
- The title states the conclusion ("p95 dropped 4×"), not the metric name. Thresholds and incidents are annotations.
- The fence line takes an `id` (`chart id=cap`).

## Annotations, value labels, zoom

Plugin configs go under `options.plugins`; a plugin is inlined only for charts that use it. `zoom` adds a reset button.

````
```chart id=latency
{
  "type": "line",
  "data": { "labels": ["Mon", "Tue", "Wed"], "datasets": [{ "label": "p95, ms", "data": [820, 790, 190] }] },
  "options": {
    "plugins": {
      "title": { "display": true, "text": "p95 dropped 4× after the cache" },
      "annotation": { "annotations": { "slo": { "type": "line", "yMin": 300, "yMax": 300, "borderColor": "red", "label": { "display": true, "content": "SLO 300 ms" } } } },
      "datalabels": { "align": "top" },
      "zoom": { "zoom": { "wheel": { "enabled": true }, "mode": "x" } }
    }
  }
}
```
````

## Click to rows

A top-level `drill` key maps a point to the same entry as a diagram node; a click opens the side panel. Keys are `"<label>"` or `"<dataset label>/<label>"`; a key missing from the data fails the build.

````
```chart id=errors
{
  "type": "bar",
  "data": { "labels": ["Mon", "Tue"], "datasets": [{ "label": "errors", "data": [3, 5] }] },
  "drill": { "points": { "Tue": { "hint": "Deploy day", "tabs": [{ "title": "Rows", "rows": [{ "time": "10:02", "error": "timeout" }] }] } } }
}
```
````

## Bar

````
```chart
{
  "type": "bar",
  "data": {
    "labels": ["before", "after"],
    "datasets": [{ "label": "p95, ms", "data": [820, 190] }]
  }
}
```
````

## Horizontal stacked bar

````
```chart id=variants
{
  "type": "bar",
  "data": {
    "labels": ["synonyms", "synonyms + e5-small sort", "LLM rewrite"],
    "datasets": [
      { "label": "relevant", "data": [14, 16, 15] },
      { "label": "junk", "data": [3, 2, 6] }
    ]
  },
  "options": {
    "indexAxis": "y",
    "scales": {
      "x": { "stacked": true, "max": 20, "title": { "display": true, "text": "products on the first page" } },
      "y": { "stacked": true }
    },
    "plugins": { "title": { "display": true, "text": "LLM rewrite doubles the junk" } }
  }
}
```
````

## Line

````
```chart
{
  "type": "line",
  "data": {
    "labels": ["Mon", "Tue", "Wed", "Thu"],
    "datasets": [{ "label": "errors/min", "data": [12, 9, 15, 3] }]
  }
}
```
````

## Pie

````
```chart
{
  "type": "pie",
  "data": {
    "labels": ["gRPC", "REST", "RabbitMQ"],
    "datasets": [{ "data": [60, 30, 10] }]
  }
}
```
````
