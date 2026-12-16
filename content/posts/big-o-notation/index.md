---
title: "Big O notation every engineer should know"
date: 2026-12-16
draft: false
description: >-
  A Big O cheat sheet for everyday data structures and sorting algorithms,
  drawn as heatmaps, and five practical rules that follow from it: spot
  hidden nested loops, buy time with memory, keep data sorted, know your
  amortized costs and measure at small n.
tags: ["performance", "algorithms", "data-structures", "cheat-sheet"]
images: ["social.png"]
---

**TL;DR:** Big O tells you how the work grows when the input grows. At a
million elements an O(n log n) algorithm finishes in about 20 ms and an
O(n²) one needs about 17 minutes, so the complexity class usually matters
more than any tuning you do afterwards.

## The classes

This is how long each class takes if one step costs one nanosecond.

| Class | Typical example | n = 10 | n = 20 | n = 1,000 | n = 1,000,000 |
| --- | --- | --- | --- | --- | --- |
| O(1) | hash table lookup | 1 ns | 1 ns | 1 ns | 1 ns |
| O(log n) | binary search | 3 ns | 4 ns | 10 ns | 20 ns |
| O(n) | scan a list | 10 ns | 20 ns | 1 µs | 1 ms |
| O(n log n) | a good general sort | 33 ns | 86 ns | 10 µs | 20 ms |
| O(n²) | compare every pair | 100 ns | 400 ns | 1 ms | 17 min |
| O(2ⁿ) | try every subset | 1 µs | 1 ms | never | never |
| O(n!) | try every ordering | 4 ms | 77 years | never | never |

The same classes on a log scale. On a linear one, everything up to
and including O(n²) would lie flat on the bottom axis.

![Hand-drawn line chart with a log scale of operations against n up to 100: O(1) stays at 1, O(log n) reaches about 7, O(n) 100, O(n log n) about 660 and O(n²) 10,000, while O(2ⁿ) and O(n!) leave the top of the chart at 10 million before n reaches 25](growth.svg)

## Data structures

Each cell is the cost of one operation.

![Hand-drawn heatmap of eleven data structures against access, search, insert and delete in the average and worst case, plus space; blue cells are O(1), green O(log n), yellow O(n) and orange O(n log n). The table below holds the same values](data-structures.svg)

Average case:

| Structure | Access | Search | Insert | Delete |
| --- | --- | --- | --- | --- |
| Array | O(1) | O(n) | O(n) | O(n) |
| Stack, queue | O(n) | O(n) | O(1) | O(1) |
| Linked list (singly, doubly) | O(n) | O(n) | O(1) | O(1) |
| Hash table | n/a | O(1) | O(1) | O(1) |
| Binary search tree | O(log n)* | O(log n) | O(log n) | O(log n) |
| Red-black tree, AVL tree | O(log n)* | O(log n) | O(log n) | O(log n) |
| B-tree | O(log n)* | O(log n) | O(log n) | O(log n) |
| Skip list | O(log n)* | O(log n) | O(log n) | O(log n) |
| Binary heap | n/a | O(n) | O(1) | O(log n) |

Worst case, where it differs, and space:

| Structure | Worst case | Space |
| --- | --- | --- |
| Hash table | O(n) for search, insert and delete | O(n) |
| Binary search tree | O(n) for everything | O(n) |
| Skip list | O(n) for everything | O(n log n), O(n) expected |
| Binary heap | O(log n) for insert | O(n) |
| All others | same as average | O(n) |

Some cells need a footnote:

- Access means "give me the k-th element". The starred trees and skip lists
  do it in O(log n) only if they also store subtree sizes or link widths.
  Without them it is O(n).
- Linked list insert and delete are O(1) once you hold the right node. For
  delete in a singly linked list that is the node before it. Finding the
  node is the O(n) search.
- Heap delete removes the root. Reading the root without removing it is
  O(1).

## Sorting algorithms

![Hand-drawn heatmap of nine sorting algorithms with best, average and worst time, space and stability; quicksort turns red only in its worst case, while insertion, bubble and selection sort are red on average. The table below holds the same values](sorting.svg)

| Algorithm | Best | Average | Worst | Space | Stable |
| --- | --- | --- | --- | --- | --- |
| Timsort | O(n) | O(n log n) | O(n log n) | O(n) | yes |
| Mergesort | O(n log n) | O(n log n) | O(n log n) | O(n) | yes |
| Heapsort | O(n log n) | O(n log n) | O(n log n) | O(1) | no |
| Quicksort | O(n log n) | O(n log n) | O(n²) | O(log n) | no |
| Insertion sort | O(n) | O(n²) | O(n²) | O(1) | yes |
| Bubble sort | O(n) | O(n²) | O(n²) | O(1) | yes |
| Selection sort | O(n²) | O(n²) | O(n²) | O(1) | no |
| Counting sort | O(n + k) | O(n + k) | O(n + k) | O(n + k) | yes |
| Radix sort | O(d(n + b)) | O(d(n + b)) | O(d(n + b)) | O(n + b) | yes |

Here k is the size of the key range, d the number of digits per key and b
the base of a digit. A stable sort keeps equal elements in their original
order. Three rows assume the usual implementation: quicksort recurses into
the smaller part first, bubble sort stops after a pass without swaps, and
heapsort's best case is for distinct keys.

No sort that works by comparing elements can beat O(n log n) on average.
Counting and radix sort get around that limit because they read the keys
instead of comparing them.

## Bounds are not cases

Many cheat sheets write Ω for the best case, Θ for the average and O for the
worst. The symbols mean something else: **O is an upper bound, Ω a lower
bound, and Θ both at once**. You can put any of them on any case. Insertion
sort is Θ(n) in its best case and Θ(n²) in its worst. I write O everywhere
because that is how engineers say it, and I name the case in the column.

Amortized cost is a third idea: the average per operation over a whole
sequence, guaranteed for any input. Splay trees are often listed with an
O(log n) worst case, but that figure is amortized. A single operation can
still take O(n).

## Lesson 1: a nested loop can hide in one line

This function has one visible loop. The `in` on a list is the second one.

```python
def allowed(orders, blocked):
    return [o for o in orders if o not in blocked]
```

With 10,000 orders and 10,000 blocked ids, none of them matching, it took
**0.68 s on my laptop**. Turning `blocked` into a set first gives the same
result in 0.4 ms, including the time to build the set.

```python
def allowed(orders, blocked):
    blocked = set(blocked)
    return [o for o in orders if o not in blocked]
```

![Hand-drawn comparison: 8 orders against a list of 8 blocked ids fill a red square of 64 comparisons, while a set needs one green column of 8 lookups; at 10,000 by 10,000 that is 0.68 s against 0.4 ms](lesson-nested-loop.svg)

Doubling both inputs made the list version four times slower, which is the
signature of O(n²). Look for it wherever a loop body calls `in`, `index`,
`remove` or a query.

## Lesson 2: a hash set buys time with memory

A set computes where an element should be and looks there. To keep
collisions rare it leaves part of its slots empty. In CPython the container
for a million integers takes **8 MB as a list and 34 MB as a set**, before
counting the integers themselves.

![Hand-drawn comparison of finding 42: in a list, arrows walk through eight cells one by one; in a set, hash(42) points straight to the right slot among 16, half of them empty. One million ints take 8 MB as a list and 34 MB as a set](lesson-hash-set.svg)

That is a good trade for many lookups. For a single lookup, building the set
costs more than scanning the list once.

## Lesson 3: sorted data unlocks O(log n)

Every comparison in a sorted array rules out half of what is left. **A
billion values need at most 30 steps.**

```python
from bisect import bisect_left

def contains(sorted_values, x):
    i = bisect_left(sorted_values, x)
    return i < len(sorted_values) and sorted_values[i] == x
```

![Hand-drawn binary search for 42 in 16 sorted values: each of four steps checks the middle value in green and greys out the half that cannot contain 42](lesson-binary-search.svg)

Database indexes use the same idea: a B-tree keeps keys sorted, so it
answers range queries too, which a hash index cannot do. Sorting costs
O(n log n), so it pays off when you search the same data many times.

## Lesson 4: amortized is not worst case

Appending to a dynamic array is O(1) amortized. When the array is full, it
allocates a bigger one and copies everything, so that one append is O(n). If
the capacity doubles each time, **n appends cost fewer than 3n writes in
total**.

![Hand-drawn bar chart of 17 appends to an array that doubles when full: most cost one write, appends 2, 3, 5, 9 and 17 cost 2, 3, 5, 9 and 17 writes, and a dashed line shows the average staying below 3](lesson-amortized.svg)

For throughput you can ignore the spikes. For latency you cannot: the one
request that triggers the copy of a huge array pays for all the others, and
it shows up in your p99. If you know the size in advance, reserve it.

## Lesson 5: constants win at small n

Big O drops constant factors, and at small n those factors decide. I timed
plain Python versions of insertion sort and mergesort on random floats:
**below about 50 elements the O(n²) sort is faster**.

![Hand-drawn line chart of measured sort times up to 128 elements: insertion sort is faster than mergesort until they cross near n = 50, then climbs to about 310 µs while mergesort reaches about 154 µs](lesson-constants.svg)

Real libraries use this. CPython's `list.sort` runs a binary insertion sort
on short runs and on whole arrays of fewer than 64 elements, and merges only
above that. The exact crossover depends on the language, the data and the
CPU, so measure yours.

All timings here are from CPython 3.9.6 on an Apple M2 Max.

## Conclusion

- Big O describes growth. Use it to rule out designs that cannot scale, then
  measure the ones that are left.
- O(n log n) is fine at a million elements; O(n²) is already minutes.
- Before you optimize a slow loop, check whether its body hides a second
  one.
- Hash tables give O(1) on average, for extra memory and no ordering. Sorted
  structures give O(log n) and range queries.
- Ask which case a number describes: average, worst or amortized.

## Links

- [Big-O cheat sheet](https://www.bigocheatsheet.com/) by Eric Rowell, the
  inspiration for the two heatmaps
- [Time complexity of Python's built-in types](https://wiki.python.org/moin/TimeComplexity)
- [`bisect`, array bisection algorithm](https://docs.python.org/3/library/bisect.html)
- [How CPython's `list.sort` works](https://github.com/python/cpython/blob/main/Objects/listsort.txt)
- [Amortized analysis](https://en.wikipedia.org/wiki/Amortized_analysis)
- [Splay tree](https://en.wikipedia.org/wiki/Splay_tree)
