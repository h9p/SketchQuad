# SPDX-License-Identifier: GPL-3.0-or-later
"""Curves through clicked points, lying on the body."""
import math
from bisect import bisect_left

from . import core

CORNER = math.radians(50.0)  # a point where the line turns more than this is a corner unless told otherwise


def turn(points, i, closed):
    """How sharply the straight lines through the points turn at point i."""
    n = len(points)
    if not closed and i in (0, n - 1):
        return math.pi
    return (points[i] - points[i - 1]).angle(points[(i + 1) % n] - points[i], 0.0)


def corners(points, sharp, closed):
    """Which points are corners: what the person chose (True / False), or by the angle (None)."""
    return [turn(points, i, closed) > CORNER if s is None else s for i, s in enumerate(sharp)]


def catmull_rom(p0, p1, p2, p3, t):
    """A point between p1 and p2 (centripetal, so it never makes little loops)."""
    t1 = max((p1 - p0).length, 1e-9) ** 0.5
    t2 = t1 + max((p2 - p1).length, 1e-9) ** 0.5
    t3 = t2 + max((p3 - p2).length, 1e-9) ** 0.5
    u = t1 + (t2 - t1) * t
    a1 = p0 * ((t1 - u) / t1) + p1 * (u / t1)
    a2 = p1 * ((t2 - u) / (t2 - t1)) + p2 * ((u - t1) / (t2 - t1))
    a3 = p2 * ((t3 - u) / (t3 - t2)) + p3 * ((u - t2) / (t3 - t2))
    b1 = a1 * ((t2 - u) / t2) + a2 * (u / t2)
    b2 = a2 * ((t3 - u) / (t3 - t1)) + a3 * ((u - t1) / (t3 - t1))
    return b1 * ((t2 - u) / (t2 - t1)) + b2 * ((u - t1) / (t2 - t1))


def sample(tree, points, sharp, closed, unit):
    """The curve as many small steps: (samples, anchors), anchors[i] being where point i is in the samples.
    A closed curve ends where it began."""
    n = len(points)
    if n < 2:
        return [p.copy() for p in points], [0] * n
    corner = corners(points, sharp, closed)

    def height(p):
        hit, normal = tree.find_nearest(p)[:2]
        return (p - hit).dot(normal)

    high = [height(p) for p in points]
    out = [points[0].copy()]
    anchors = [0]
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        p1, p2 = points[i], points[j]
        p0 = p1 * 2 - p2 if corner[i] else points[i - 1]
        p3 = p2 * 2 - p1 if corner[j] else points[(j + 1) % n]
        steps = max(8, int((p2 - p1).length / (0.005 * unit)))
        on_body = abs(high[i]) < 0.01 * unit and abs(high[j]) < 0.01 * unit
        for k in range(1, steps):
            t = k / steps
            p = catmull_rom(p0, p1, p2, p3, t)
            if on_body:
                hit, normal = tree.find_nearest(p)[:2]
                p = hit + normal * (high[i] + (high[j] - high[i]) * t)
            out.append(p)
        out.append(p2.copy())
        if j:
            anchors.append(len(out) - 1)
    return out, anchors


def four_sides(tree, points, sharp, unit):
    """A closed curve cut into the four sides of a grid, at its corners."""
    samples, anchors = sample(tree, points, sharp, True, unit)
    loop = samples[:-1]
    run = [0.0]
    for a, b in zip(samples, samples[1:]):
        run.append(run[-1] + (b - a).length)
    marked = [i for i, c in enumerate(corners(points, sharp, True)) if c]
    marked.sort(key=lambda i: -turn(points, i, True))
    # corners too close together would leave one side with almost nothing on it: the grid would fan into a point
    apart = run[-1] / 10
    chosen = []
    for i in marked:
        a = anchors[i]
        if len(chosen) < 4 and all(min(abs(run[a] - run[b]), run[-1] - abs(run[a] - run[b])) > apart for b in chosen):
            chosen.append(a)
    if len(chosen) < 4:
        even = core.resample(samples, 240)[:-1]

        def nearest(length):
            return min(bisect_left(run, length), len(loop) - 1)

        forced = [round(run[i] / run[-1] * 240) % 240 for i in chosen]
        for i in core.corners_of(even, forced=forced):
            if i not in forced and len(chosen) < 4:
                chosen.append(nearest(run[-1] * i / 240))
    c = sorted(chosen)
    n = len(loop)
    return [[loop[i % n].copy() for i in range(c[k], c[(k + 1) % 4] + (n if k == 3 else 0) + 1)] for k in range(4)]
