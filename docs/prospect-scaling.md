# Prospect scaling benchmark

Each run used synthetic business inboxes with one unconsented email per prospect, 20 possible state lists, and seven niches. The script posted 250,000-row CSV parts to the real upload endpoint and measured authenticated localhost HTTP requests. The test environment had a two-vCPU quota and SQLite 3.53.1. It used local disposable disk. Each result below is the median and nearest-rank p95 of five requests. Times include HTTP and JSON processing. The full-size baseline overlapped an earlier development run. The final optimized run and the upgrade timing ran in sequence.

## Request latency

All figures are milliseconds. Mission data is returned by the state request.

| Request | 1M before median / p95 | 1M after median / p95 | 5M before median / p95 | 5M after median / p95 |
| --- | ---: | ---: | ---: | ---: |
| state + mission | 418.3 / 442.6 | 2.5 / 2.6 | 4,345.9 / 4,481.4 | 3.0 / 4.4 |
| map | 1,547.5 / 1,573.5 | 3.8 / 5.5 | 16,204.2 / 16,702.7 | 3.7 / 4.9 |
| directory | 9,708.1 / 18,490.6 | 6.9 / 27.2 | 93,768.0 / 99,225.6 | 5.4 / 6.5 |
| search | 2,343.0 / 2,554.5 | 4.0 / 4.2 | 7,370.0 / 7,544.2 | 20.0 / 21.8 |
| territory | 4,634.1 / 4,761.2 | 2.7 / 2.8 | 24,428.5 / 25,857.9 | 3.1 / 4.3 |
| territory region | 135.2 / 141.8 | 38.9 / 45.8 | 1,020.5 / 1,243.7 | 39.5 / 40.9 |
| graph page | 29.1 / 31.5 | 30.3 / 37.1 | 27.8 / 52.6 | 30.5 / 35.0 |
| graph search | 1,288.6 / 1,487.9 | 2.9 / 6.4 | 5,866.2 / 6,197.6 | 11.8 / 15.5 |
| segment preview | 1,413.3 / 1,425.3 | 2.6 / 2.9 | 8,774.5 / 12,633.2 | 2.6 / 5.2 |
| segment facets | 5,180.5 / 5,542.2 | 2.7 / 2.7 | 30,646.9 / 31,643.3 | 3.2 / 4.0 |
| campaign list roster | 1,955.2 / 2,007.7 | 2.9 / 4.0 | 10,157.6 / 16,330.5 | 2.6 / 2.8 |
| campaign audience preview | 1,574.7 / 1,631.1 | 2.9 / 3.1 | 10,109.8 / 11,400.2 | 3.2 / 3.6 |

## Import throughput and database size

| Rows | Before rows/s | After rows/s | Before bytes/row | After bytes/row | Before DB | After DB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000,000 | 13,706 | 16,982 | 496.4 | 743.0 | 0.50 GB | 0.74 GB |
| 5,000,000 | 11,947 | 15,092 | 503.1 | 754.8 | 2.52 GB | 3.77 GB |

The highest measured p95 at five million was 40.9 ms on territory region.
The measured throughput met 10,000 rows per second at both checkpoints.
Import throughput includes upload and background processing. CSV fixture creation is outside that interval. Database size is measured after a WAL checkpoint and includes tables and indexes.

## Query-plan findings

- **State and Mission.** The previous list query aggregated list memberships joined to contacts on every load. The inbox also drove its message lookup from every contact. List totals now come from exact rollups, and the inbox starts with contacts that have matching messages.
- **Map and Territory.** The previous plans scanned prospects, repeated call, booking and message checks, and used temporary B-trees for grouping. The read models store effective stage and call contributions per scope. Territory reads sum those contributions by region and city.
- **Directory and facets.** Previously SQLite sorted the prospect/profile join and grouped the population and value domain for every facet. Default paging now reads the composite `scale_default_order` index. Exact facet counts come from the grouped dimension rows, and callers can request a single facet.
- **Search.** The old substring predicates scanned prospect rows and checked their linked contacts. The trigram index supplies candidate IDs for longer queries. The original predicate verifies each candidate, including phone and email matches.
- **Campaign audiences.** The prior roster driven from the channel/address index performed full counts and a temporary sort. List counts come from the corresponding rollup and list pages seek using membership. The eligible-recipient lookup reads a small consent-filtered index maintained transactionally.

The table reports the slowest traced SQL statement for each of these requests on the five-million-row fixture. The benchmark JSON from `--explain` contains the timings and full SQLite plan for each traced statement.

| Request | Before SQL (ms) | After SQL (ms) |
| --- | ---: | ---: |
| state + mission | 1,832.1 | 0.3 |
| directory | 13,798.0 | 0.5 |
| search | 7,845.6 | 10.5 |
| territory | 11,256.6 | 0.1 |
| segment facets | 3,358.4 | 0.1 |
| campaign list roster | 3,246.0 | 0.2 |

## Volume sizing and rollout

The optimized fixture used about **0.75 GB per million prospects**. At four million, that is about **3.0 GB** for the checkpointed database. Actual size depends on email and notes length, number of channels, list overlap, and activity. Allow additional space for the WAL, pending CSV uploads, normal growth, and any backup on the same volume.

The existing five-million-row synthetic database returned its first healthy response in 0.20 seconds. Its background rebuild reached readiness in 3.6 minutes and the indexed endpoint reported exactly 5,000,000 prospects.
The worker starts automatically. Its checkpoint survives restarts, and reads preserve their exact source-table behavior during the rebuild. Watch the Railway logs for the “Prospect read models ready” message.

The timings describe the measured fixture and request mix. Broad short search strings, deep legacy offsets, alternate sort columns, and very diverse filter combinations can require more work. The stage map caps the browser payload at 20,000 points and uses exact server totals.

See [README.md](../README.md#operating-a-large-prospect-catalog) for the benchmark command.
