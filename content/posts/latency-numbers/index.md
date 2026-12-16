---
title: "Latency numbers every engineer should know"
date: 2026-12-14
draft: false
description: >-
  A cheat sheet of latencies from an L1 cache hit to a round trip across the
  Pacific, drawn on a log scale, and the five design rules that fall out of
  them: cache hot data, count round trips, respect distance, read
  sequentially and watch the tail.
tags: ["performance", "latency", "system-design", "cheat-sheet"]
images: ["social.png"]
---

**TL;DR:** An L1 cache hit takes about a nanosecond, a round trip across an
ocean about 100 milliseconds. That is eight orders of magnitude, and most
performance advice (cache it, batch it, move it closer) is a consequence of
that gap.

## The numbers

These are orders of magnitude, not benchmarks. Your hardware will differ by
a factor of two or three; it will not differ by a factor of a thousand.

| Operation | Latency |
| --- | --- |
| L1 cache access | ~1 ns |
| Branch misprediction | ~3–5 ns |
| L2 cache access | ~4–7 ns |
| Uncontended mutex lock/unlock | ~15–25 ns |
| RAM access | ~100 ns |
| Compress 1 KB with a fast algorithm | ~2–10 µs |
| Random 4 KB read from NVMe SSD | ~20–100 µs |
| Sequential 1 MB read from memory | ~50–250 µs |
| Round trip within a data center | ~0.1–0.5 ms |
| Sequential 1 MB read from SSD | ~0.2–1 ms |
| Round trip across zones in a cloud region | ~0.5–2 ms |
| Hard disk seek | ~5–10 ms |
| Sequential 1 MB read from hard disk | ~5–20 ms |
| Round trip, same continent | ~20–60 ms |
| Round trip, US ↔ Europe | ~70–150 ms |
| Round trip, US ↔ Asia or Australia | ~150–250+ ms |

## The numbers as a picture

The same data on a log scale, where every tick on the axis is ten times
slower than the one before. On a linear axis every bar before the hard disk
would be invisible.

![Hand-drawn log-scale bar chart of fifteen operations from L1 cache at 1 ns to a US to Asia round trip at 200 ms, bars coloured from blue for nanoseconds to red for hundreds of milliseconds](excalidraw-bars.png)

Grouped by tier, every step down the ladder costs roughly a hundred times
more than the one above it.

![Hand-drawn staircase of five latency tiers stepping down from nanoseconds in blue to hundreds of milliseconds in red, each arrow labelled with its slowdown factor](excalidraw-ladder.png)

Nanoseconds mean nothing to a human, so scale them up: if an L1 cache hit
took one second, the rest of the list would take this long.

![A hand-drawn log-scale time axis with six circles growing from blue to red: L1 cache hit 1 second, RAM 2 minutes, NVMe SSD read half a day, data-center round trip 6 days, disk seek 4 months, US to Europe round trip 3 years](human-time.png)

Inside one server, every part sits on its own rung of the ladder.

![Hand-drawn exploded view of a server: CPU with L1 at 1 ns and L2 at 5 ns, RAM sticks at 100 ns, an M.2 NVMe SSD at 50 µs per 4 KB read, a network card at 0.5 ms per data-center round trip, and a hard disk at 8 ms per seek, each lifted above its slot on the motherboard](excalidraw-server.png)

Network latency grows with distance: a hop between racks, a hop between
zones, and a hop across an ocean.

![Hand-drawn map: two racks in one hall at 0.1 to 0.5 ms, a second zone building at 0.5 to 2 ms, and a red arc across the Atlantic to a European data center at 70 to 150 ms](excalidraw-region.png)

## Lesson 1: memory beats disk, so cache hot data

RAM is **hundreds of times faster than a random SSD read**, and an SSD
is about a hundred times faster than a disk seek. A cache in process memory
or in Redis next to the service pays off whenever the same data is read more
than once.

![Hand-drawn service reading a RAM cache in about 100 ns over a short green arrow, while a cache miss travels a longer arrow to an SSD read at about 50 µs, roughly 500 times slower, or a still longer one to a disk seek at about 8 ms](excalidraw-cache.png)

## Lesson 2: round trips add up

A round trip inside one data center costs about as much as reading hundreds
of kilobytes from memory. The classic victim is the N+1 query: one query for
a list, then one more per row. With 100 rows that is **101 round trips × 0.5
ms ≈ 50 ms** of pure network waiting before the database does any work.

![Hand-drawn comparison of App and DB lifelines: on the left, N+1 queries make 101 round trips for about 50 ms; on the right, batching makes 2 round trips for about 1 ms](excalidraw-n-plus-one.png)

Batch calls, run independent ones in parallel, and prefer one coarse API
call to ten chatty ones.

## Lesson 3: distance is physics

Light in fiber covers about 5 µs per kilometer one way. New York to London
is about 5,600 km, so **no round trip between them can beat ~56 ms**, no
matter how fast the servers are. Keep data close to the compute that reads
it, and put content close to users with a CDN.

![Hand-drawn light pulse crossing the Atlantic from New York to London and back, with the arithmetic 5,600 km × 5 µs × 2 ≈ 56 ms as the minimum round trip that no server upgrade can beat](excalidraw-distance.png)

## Lesson 4: sequential beats random

Reading 1 MB sequentially from a hard disk takes about as long as one random
seek. On SSDs the gap is smaller but still there. This is why databases
write append-only logs, why LSM trees exist, and why columnar formats read
whole column chunks at once.

![Hand-drawn comparison of two hard disk platters: on the left the head jumps between scattered blocks, 256 seeks × ~8 ms ≈ 2 s to read 1 MB; on the right one seek and one sweep over contiguous blocks reads 1 MB in about 5 to 20 ms](excalidraw-sequential.png)

## Lesson 5: the tail matters at scale

If a page calls 50 backends and each has a 1% chance to take longer than a
second, then **1 − 0.99⁵⁰ ≈ 40% of page loads** hit at least one slow call.
Averages hide this, so track p95 and p99, and use timeouts, hedged requests
or fewer fan-out calls.

![Hand-drawn page request fanning out to 50 backend calls, one of them slow; with a 1% chance per call to take over a second, 1 − 0.99⁵⁰ ≈ 40% of page loads hit at least one slow call, against 1% for one call, about 10% for ten and about 63% for a hundred](excalidraw-tail.png)

## Do the math before you design

Add up the budget before writing code. An API with a p95 target of 100 ms
fits a few in-region calls easily. One synchronous call to a service on
another continent eats the whole budget on its own.

![Hand-drawn 100 ms budget chart: in-region steps end at 41 ms with 59 ms spare, while a request to another continent runs to 155 ms, 55 ms over the p95 target](excalidraw-budget.png)

## Conclusion

- Latencies span eight orders of magnitude; learn the order, not the exact
  value.
- Memory is hundreds of times faster than an SSD read: cache what is read
  often.
- Every network round trip costs about half a millisecond in a data center
  and up to a quarter of a second across the world: batch and parallelize.
- The speed of light sets a floor no hardware upgrade removes: move data and
  content closer.
- At scale the slowest call decides the page time: measure p99, not the
  average.

## Links

- [Latency numbers every engineer should know](https://qyvera.tech/blog/latency-numbers-every-engineer-should-know)
