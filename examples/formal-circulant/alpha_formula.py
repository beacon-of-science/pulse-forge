"""Exact independence number of C_n(1, d) via 2D Gauss lattice reduction.

Zero third-party dependencies (Python 3.10+ stdlib only). All coordinates are
built-in integers, requiring O(log n) arithmetic operations and constant storage.
"""

from __future__ import annotations


def _dot(a: tuple[int, int], b: tuple[int, int]) -> int:
    return a[0] * b[0] + a[1] * b[1]


def _reduce(n: int, d: int) -> tuple[tuple[int, int], tuple[int, int]]:
    u, v = (1, d), (0, n)
    while True:
        a, b = _dot(u, u), _dot(u, v)
        # Nearest integer, half ties toward positive infinity.
        q = (2 * b + a) // (2 * a)
        w = (v[0] - q * u[0], v[1] - q * u[1])
        if _dot(w, w) >= a:
            return u, w
        u, v = w, u


def _solve(n: int, d: int) -> tuple[int, int]:
    """Return (alpha, maximizing k) for validated arguments."""
    u, v = _reduce(n, d)
    det = u[0] * v[1] - u[1] * v[0]
    # Python // floors the signed ratio, including when det < 0.
    j0 = (n * (u[0] - u[1])) // (2 * det)
    best, witness = n, 0
    for j in (j0, j0 + 1):
        x, y = 2 * j * v[0] - n, 2 * j * v[1] - n
        for sign in (-1, 1):
            den = 2 * (u[0] - sign * u[1])
            if not den:
                continue
            i0 = (sign * y - x) // den
            for i in (i0, i0 + 1):
                err = max(abs(x + 2 * i * u[0]), abs(y + 2 * i * u[1]))
                if err < best:
                    best = err
                    r = (j * v[0] + i * u[0]) % n
                    witness = min(r, n - r)
    return (n - best) // 2, witness


def alpha_circulant(n: int, d: int) -> int:
    """Compute alpha(C_n(1, d)) in O(log n) integer arithmetic operations."""
    if type(n) is not int or type(d) is not int:
        raise TypeError("n and d must be built-in integers, excluding bool")
    if n < 4 or not 2 <= d <= n // 2:
        raise ValueError("require n >= 4 and 2 <= d <= n // 2")
    return _solve(n, d)[0]


def _scan_reference(n: int, d: int) -> int:
    """Independent reference: max_{0 <= k <= n//2} min(k, ||d*k||_n)."""
    best = 0
    for k in range(n // 2 + 1):
        r = (d * k) % n
        dk = r if r <= n - r else n - r
        m = k if k <= dk else dk
        if m > best:
            best = m
    return best


def main() -> int:
    checked = 0
    for n in range(4, 61):
        for d in range(2, n // 2 + 1):
            got = alpha_circulant(n, d)
            exp = _scan_reference(n, d)
            assert got == exp, f"Mismatch at (n={n}, d={d}): got {got}, expected {exp}"
            checked += 1

    # Spot-check closed-form trillion-scale boundaries.
    big_n = 10**12 + 7
    assert alpha_circulant(big_n, 2) == big_n // 3
    assert alpha_circulant(big_n, 3) == (big_n - 3) // 2
    assert alpha_circulant(big_n, (big_n - 1) // 2) == big_n // 3
    print(f"OK: verified {checked} small cases (n <= 60) and 3 trillion-scale boundary checks.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
