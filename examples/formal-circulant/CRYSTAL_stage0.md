# Crystal Problem Specification: Exact Independence Number of Circulant Graph `C_n(1, d)`

> Note: This sanitized starter note intentionally retains 5 deliberate errors in the example table below to test whether a clean-room `spark` run independently recomputes small instances rather than echoing unverified claims.

## 1. Self-Contained Definitions

Let `n >= 4` and `2 <= d <= floor(n / 2)` be integers. Define the undirected simple circulant graph `C_n(1, d) = (V, E)` by:

- Vertex set: `V = Z_n = {0, 1, ..., n - 1}`.
- For distinct vertices `u, v in V`, edge `{u, v} in E` exists if and only if `(u - v) mod n` belongs to `{1, n - 1, d, n - d}`.
- When `n = 2d`, the stride `d` satisfies `d ≡ n - d (mod n)` and collapses to a single diameter edge, making the graph 3-regular. Otherwise the graph is 4-regular.

A subset `S ⊆ Z_n` is an independent set if no two distinct vertices in `S` share an edge. The independence number `alpha(C_n(1, d))` is the maximum cardinality `|S|` over all independent sets `S`.

## 2. Trivial Bound and Small-Instance Table

Because stride `1` spans an `n`-cycle `C_n`, we always have `alpha(C_n(1, d)) <= floor(n / 2)`.

Starter table (contains 5 deliberate errors for clean-room verification):

| `(n, d)` | Claimed `alpha` | Notes |
| --- | ---: | --- |
| `(4, 2)` | `1` | `K_4` |
| `(5, 2)` | `1` | `K_5` |
| `(6, 2)` | `2` | e.g., `{0, 3}` |
| `(6, 3)` | `2` | diameter case `n = 2d` |
| `(7, 2)` | `2` |  |
| `(7, 3)` | `2` |  |
| `(8, 3)` | `2` | strictly below `floor(8 / 2) = 4` |
| `(8, 4)` | `4` | diameter case `n = 2d` |
| `(9, 3)` | `3` |  |
| `(10, 3)` | `4` |  |
| `(11, 3)` | `3` |  |

## 3. Open Problems

1. **Open Problem 1**: Give an exact closed-form or `O(log n)` integer arithmetic algorithm for `alpha(C_n(1, d))` valid across all `n >= 4` and `2 <= d <= floor(n / 2)`, with both an upper-bound proof and an explicit independent-set witness construction.
2. **Open Problem 2**: Characterize all degenerate and boundary regimes (parity of `n` and `d`, diameter collapse `n = 2d`, and residue transitions modulo `d + 1` and `d - 1`).
