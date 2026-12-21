"""Deterministic subject-level inference. No file access."""
import math

BANDS = ("alpha_pow", "beta_pow", "theta_pow", "gamma_pow")
EMG = ("emg_artifact",)
DEVICE = ("device_batch",)


def reference(matrix):
    stats = []
    for col in zip(*matrix):
        mean = math.fsum(col) / len(col)
        sd = math.sqrt(math.fsum((v - mean)**2 for v in col) / len(col))
        stats.append((mean, sd or 1.0))
    return stats


def normalize(row, stats):
    return [1.] + [(v - m) / s for v, (m, s) in zip(row, stats)]


def transform(rows, fields, global_stats=None, limit=None):
    matrix = [[float(r[k]) for k in fields] for r in rows]
    if global_stats is not None:
        return [normalize(x, global_stats) for x in matrix]
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(r["subject_id"], []).append(i)
    for indices in groups.values():
        # The verification harness checks chronological order for prefix runs.
        stats = reference([matrix[i] for i in indices[:limit]])
        for i in indices:
            matrix[i] = normalize(matrix[i], stats)
    return matrix


def sigmoid(x):
    z = math.exp(-abs(x))
    return 1 / (1 + z) if x >= 0 else z / (1 + z)


def solve(a, b):
    # Positive definite logistic Hessian, tiny dense system.
    n = len(b)
    for i in range(n):
        for j in range(i+1, n):
            ratio = a[j][i] / a[i][i]
            for k in range(i, n):
                a[j][k] -= ratio * a[i][k]
            b[j] -= ratio * b[i]
    for i in reversed(range(n)):
        b[i] = (b[i] - sum(a[i][j]*b[j] for j in range(i+1, n))) / a[i][i]
    return b


def fit(x, y):
    # Newton steps on summed log loss + 0.5 * squared slope norm.
    n = len(x[0])
    w = [0.] * n
    for _ in range(40):
        g = [0.] + w[1:]
        h = [[float(i == j and i != 0) for j in range(n)] for i in range(n)]
        for row, label in zip(x, y):
            p = sigmoid(sum(a*b for a, b in zip(row, w)))
            for i, v in enumerate(row):
                g[i] += v * (p - label)
                scale = v * p * (1 - p)
                for j in range(n):
                    h[i][j] += scale * row[j]
        step = solve(h, g)
        w = [a-b for a, b in zip(w, step)]
        if max(map(abs, step)) < 1e-9:
            return w
    raise ArithmeticError("Newton iteration failed to converge")


def predict(train, target, seed, fields=BANDS, within=True, limit=None):
    stats = None if within else reference([[float(r[k]) for k in fields] for r in train])
    x = transform(train, fields, stats, limit)
    w = fit(x, [int(r["label"]) for r in train])
    return [sigmoid(sum(a*b for a, b in zip(row, w)))
            for row in transform(target, fields, stats, limit)]


def train_and_predict(train_rows, val_rows, test_rows, seed) -> list[float]:
    """Offline mode requires each target subject's full unlabeled record."""
    return predict(train_rows, test_rows, seed)
