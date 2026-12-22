"""Steady flow on any network of conductances, solved in numpy.

Every node has a potential (temperature rise or voltage), exchanges flow with its
neighbours and may leak to a zero reference. The system is symmetric and positive
definite. It is solved by conjugate gradients preconditioned with an aggregation
multigrid that merges the most strongly coupled pairs first, so a thin track surrounded
by laminate stays a track on the coarse levels.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

Real = NDArray[np.float64]
Index = NDArray[np.int64]

COARSEST = 600
SMOOTHING = 0.65


@dataclass(frozen=True)
class Graph:
    """Links ``a[i]``-``b[i]`` of conductance ``g[i]`` and each node's leak to zero."""

    a: Index
    b: Index
    g: Real
    leak: Real

    @property
    def count(self) -> int:
        return len(self.leak)

    def diagonal(self) -> Real:
        n = self.count
        total: Real = self.leak + np.bincount(self.a, self.g, n) + np.bincount(self.b, self.g, n)
        return total

    def apply(self, u: Real) -> Real:
        flow = self.g * (u[self.a] - u[self.b])
        n = self.count
        out: Real = self.leak * u + np.bincount(self.a, flow, n) - np.bincount(self.b, flow, n)
        return out


def _pairs(graph: Graph, noise: np.random.Generator) -> tuple[Index, int]:
    """Match locally strongest links; a node left over joins its strongest neighbour."""
    n = graph.count
    label = np.arange(n, dtype=np.int64)
    free = np.ones(n, dtype=bool)
    a, b = graph.a, graph.b
    weight = graph.g * (1 + 1e-3 * noise.random(len(graph.g)))
    strongest = np.zeros(n)
    np.maximum.at(strongest, a, weight)
    np.maximum.at(strongest, b, weight)
    # A weak link must not merge a node with something it hardly follows.
    keep = weight >= 0.25 * np.minimum(strongest[a], strongest[b])
    a, b, weight = a[keep], b[keep], weight[keep]
    links = (a, b, weight)
    for _ in range(6):
        best = np.zeros(n)
        np.maximum.at(best, a, weight)
        np.maximum.at(best, b, weight)
        chosen = (weight == best[a]) & (weight == best[b])
        label[b[chosen]] = a[chosen]
        free[a[chosen]] = free[b[chosen]] = False
        left = free[a] & free[b]
        a, b, weight = a[left], b[left], weight[left]
        if not len(a):
            break
    ends, others = np.concatenate([links[0], links[1]]), np.concatenate([links[1], links[0]])
    strength = np.concatenate([links[2], links[2]])
    joins = free[ends] & ~free[others] & (strength == strongest[ends])
    label[ends[joins]] = label[others[joins]]
    used, compact = np.unique(label, return_inverse=True)
    return compact.astype(np.int64), len(used)


def _merge(graph: Graph, label: Index, count: int) -> Graph:
    a, b = label[graph.a], label[graph.b]
    crossing = a != b
    low = np.minimum(a, b)[crossing]
    high = np.maximum(a, b)[crossing]
    key, place = np.unique(low * count + high, return_inverse=True)
    return Graph(
        key // count, key % count, _sum(place, graph.g[crossing], len(key)),
        _sum(label, graph.leak, count),
    )


def _sum(label: Index, values: Real, count: int) -> Real:
    return np.asarray(np.bincount(label, values, count), dtype=np.float64)


class Solver:
    """Reusable solver: the hierarchy survives moderate changes of the leaks."""

    def __init__(self, graph: Graph) -> None:
        if min(float(graph.g.min(initial=0)), float(graph.leak.min(initial=0))) < 0:
            raise ValueError("Conductances must be non-negative")
        noise = np.random.default_rng(0)  # fixed seed: same board, same answer
        self.levels = [graph]
        self.labels: list[Index] = []
        while self.levels[-1].count > COARSEST:
            fine = self.levels[-1]
            first, n1 = _pairs(fine, noise)
            middle = _merge(fine, first, n1)
            second, n2 = _pairs(middle, noise)
            if n2 > 0.9 * fine.count:
                break
            self.labels.append(second[first])
            self.levels.append(_merge(middle, second, n2))
        self.inverse_diagonals = []
        for level in self.levels:
            diagonal = level.diagonal()
            if float(diagonal.min()) <= 0:
                raise ValueError("A node has no link and no leak")
            self.inverse_diagonals.append(1 / diagonal)
        last = self.levels[-1]
        self.dense: Real | None = None
        if last.count <= 4000:
            matrix = np.diag(last.diagonal())
            np.subtract.at(matrix, (last.a, last.b), last.g)  # links may repeat
            np.subtract.at(matrix, (last.b, last.a), last.g)
            self.dense = np.linalg.inv(matrix)

    def _cycle(self, r: Real, index: int) -> Real:
        level, inverse = self.levels[index], self.inverse_diagonals[index]
        if index == len(self.levels) - 1:
            if self.dense is not None:
                return np.asarray(self.dense @ r)
            u = SMOOTHING * inverse * r
            for _ in range(20):
                u += SMOOTHING * inverse * (r - level.apply(u))
            return u
        u = SMOOTHING * inverse * r
        u += SMOOTHING * inverse * (r - level.apply(u))
        label = self.labels[index]
        coarse_r = _sum(label, r - level.apply(u), self.levels[index + 1].count)
        u += self._coarse(coarse_r, index + 1)[label]
        for _ in range(2):
            u += SMOOTHING * inverse * (r - level.apply(u))
        return u

    def _coarse(self, r: Real, index: int) -> Real:
        """Two conjugate steps on the coarse system (Notay's K-cycle)."""
        c = self._cycle(r, index)
        if index == len(self.levels) - 1 and self.dense is not None:
            return c
        level = self.levels[index]
        v = level.apply(c)
        rho, alpha = float(c @ v), float(c @ r)
        if rho <= 0:
            return c
        rest = r - alpha / rho * v
        if float(np.linalg.norm(rest)) <= 0.25 * float(np.linalg.norm(r)):
            return alpha / rho * c
        d = self._cycle(rest, index)
        w = level.apply(d)
        gamma, beta, alpha2 = float(d @ v), float(d @ w), float(d @ rest)
        rho2 = beta - gamma * gamma / rho
        if rho2 <= 0:
            return alpha / rho * c
        return (alpha / rho - gamma * alpha2 / (rho * rho2)) * c + alpha2 / rho2 * d

    def solve(
        self, source: Real, *, graph: Graph | None = None, start: Real | None = None,
        tolerance: float = 1e-7, maximum_iterations: int = 300,
    ) -> tuple[Real, int]:
        """Potential and iteration count. Raises instead of returning a rough answer."""
        system = graph or self.levels[0]
        if not np.isfinite(source).all():
            raise ValueError("Sources must be finite")
        norm = float(np.linalg.norm(source))
        if norm == 0:
            return np.zeros_like(source), 0
        u = np.zeros_like(source) if start is None else start.copy()
        r = source - system.apply(u)
        z = self._cycle(r, 0)
        p, rz = z.copy(), float(r @ z)
        for iteration in range(1, maximum_iterations + 1):
            ap = system.apply(p)
            alpha = rz / float(p @ ap)
            u += alpha * p
            previous = r
            r = r - alpha * ap
            if float(np.linalg.norm(r)) < tolerance * norm:
                return u, iteration
            z = self._cycle(r, 0)
            # Flexible form: the preconditioner is not exactly linear.
            beta = float(z @ (r - previous)) / rz
            rz = float(r @ z)
            p = z + beta * p
        raise RuntimeError("Conduction solution did not converge")
