"""프레임마다 공간을 사분할하고 서브스텝 사이에는 경계를 확장하는 Quadtree."""

import numpy as np
from numba import njit
from numba.extending import register_jitable

from .enemy_steering import movement_length


QUADTREE_LEAF_CAPACITY = 16
QUADTREE_MAX_DEPTH = 12


def allocate_quadtree(count):
    # 같은 깊이의 분할 하나마다 최소 capacity + 1개의 서로 다른 몸체가 필요하다.
    nodes = 1 + 4 * QUADTREE_MAX_DEPTH * (count // (QUADTREE_LEAF_CAPACITY + 1))
    return (np.empty((5, nodes)), np.empty((4, nodes), dtype=np.intp),
            np.empty(count, dtype=np.intp), np.empty(count, dtype=np.intp),
            np.empty(3 * QUADTREE_MAX_DEPTH + 1, dtype=np.intp))


@njit(cache=True)
def build_quadtree(bodies, data):
    bounds, tree, links, leaves, stack = data
    tree[:, 0] = -1
    tree[3, 0] = 0
    bounds[:, 0] = (np.inf, -np.inf, np.inf, -np.inf, -1.)
    for index in range(len(bodies)):
        body = bodies[index]
        if body.health <= 0:
            leaves[index] = -1
            continue
        links[index], tree[1, 0] = tree[1, 0], index
        bounds[0, 0] = min(bounds[0, 0], body.x)
        bounds[1, 0] = max(bounds[1, 0], body.x)
        bounds[2, 0] = min(bounds[2, 0], body.y)
        bounds[3, 0] = max(bounds[3, 0], body.y)
        bounds[4, 0] = max(bounds[4, 0], body.radius)
    used = 1
    node = 0
    while node < used:
        index = tree[1, node]
        count = 0
        while index >= 0:
            count += 1
            index = links[index]
        if count <= QUADTREE_LEAF_CAPACITY or tree[3, node] >= QUADTREE_MAX_DEPTH:
            index = tree[1, node]
            while index >= 0:
                leaves[index] = node
                index = links[index]
        else:
            left, right, bottom, top = bounds[:4, node]
            mid_x, mid_y = (left + right) / 2, (bottom + top) / 2
            first = used
            used += 4
            tree[0, node] = first
            for quadrant in range(4):
                child = first + quadrant
                tree[:, child] = (-1, -1, node, tree[3, node] + 1)
                bounds[:, child] = (mid_x if quadrant & 1 else left,
                                    right if quadrant & 1 else mid_x,
                                    mid_y if quadrant & 2 else bottom,
                                    top if quadrant & 2 else mid_y, -1.)
            index = tree[1, node]
            tree[1, node] = -1
            while index >= 0:
                body = bodies[index]
                following = links[index]
                child = first + int(body.x >= mid_x) + 2 * int(body.y >= mid_y)
                links[index], tree[1, child] = tree[1, child], index
                bounds[4, child] = max(bounds[4, child], body.radius)
                index = following
        node += 1
    return used


@register_jitable
def separate_quadtree(bodies, data, index, x, y):
    bounds, tree, links, leaves, stack = data
    radius = bodies[index].radius
    last = -1
    while True:
        first = len(bodies)
        distance = 0.
        stack[0] = 0
        size = 1
        while size:
            size -= 1
            node = stack[size]
            reach = radius + bounds[4, node]
            if (bounds[4, node] < 0 or bounds[0, node] - x >= reach
                    or x - bounds[1, node] >= reach or bounds[2, node] - y >= reach
                    or y - bounds[3, node] >= reach):
                continue
            child = tree[0, node]
            if child >= 0:
                for quadrant in range(4):
                    stack[size] = child + quadrant
                    size += 1
                continue
            other = tree[1, node]
            while other >= 0:
                if last < other < first and other != index:
                    target = bodies[other]
                    minimum = radius + target.radius
                    dx, dy = x - target.x, y - target.y
                    if abs(dx) < minimum and abs(dy) < minimum:
                        separation = movement_length(dx, dy)
                        if separation < minimum:
                            first, distance = other, separation
                other = links[other]
        if first == len(bodies):
            return x, y
        target = bodies[first]
        dx, dy = x - target.x, y - target.y
        if distance > 1e-9:
            inverse = 1 / distance
            dx, dy = dx * inverse, dy * inverse
        else:
            dx, dy = 1., 0.
        minimum = radius + target.radius
        x, y = target.x + dx * minimum, target.y + dy * minimum
        last = first


@register_jitable
def move_quadtree(bodies, data, index, mx, my, map_size):
    bounds, tree, links, leaves, stack = data
    body = bodies[index]
    radius = body.radius
    maximum = map_size - radius
    x = max(radius, min(maximum, body.x + mx))
    y = max(radius, min(maximum, body.y + my))
    if body.health > 0:
        x, y = separate_quadtree(bodies, data, index, x, y)
        x, y = max(radius, min(maximum, x)), max(radius, min(maximum, y))
        # 몸체를 재배치하는 대신 원래 잎과 조상의 경계를 넓혀 이동 누락을 막는다.
        # 다음 프레임 구축에서 공간을 다시 분할한다.
        node = leaves[index]
        while node >= 0:
            if bounds[0, node] <= x <= bounds[1, node] and bounds[2, node] <= y <= bounds[3, node]:
                break
            bounds[0, node] = min(bounds[0, node], x)
            bounds[1, node] = max(bounds[1, node], x)
            bounds[2, node] = min(bounds[2, node], y)
            bounds[3, node] = max(bounds[3, node], y)
            node = tree[2, node]
    dx, dy = x - body.x, y - body.y
    body.x, body.y = x, y
    distance = movement_length(dx, dy)
    body.travel += distance
    return dx, dy, distance
