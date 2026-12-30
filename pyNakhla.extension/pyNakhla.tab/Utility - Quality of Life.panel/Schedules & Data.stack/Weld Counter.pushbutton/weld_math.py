"""Pure calculation helpers shared by the pyRevit command and unit tests."""

from __future__ import division

import math


def stock_weld_count(length_internal, stock_length_internal, ratio_tolerance=1.0e-8):
    """Return internal splice welds for a straight stock-length pipe.

    Exact stock multiples are treated as complete pieces. For example, one
    stock length has zero internal welds and two stock lengths have one.
    """
    if length_internal is None or stock_length_internal is None:
        return 0
    if length_internal <= 0.0 or stock_length_internal <= 0.0:
        return 0

    ratio = float(length_internal) / float(stock_length_internal)
    nearest = round(ratio)
    if abs(ratio - nearest) <= ratio_tolerance:
        ratio = float(nearest)
    return max(0, int(math.ceil(ratio)) - 1)


def connector_pair_key(owner_id, owner_connector_id, other_id, other_connector_id):
    """Build an order-independent key for one physical connector pair."""
    left = (int(owner_id), int(owner_connector_id))
    right = (int(other_id), int(other_connector_id))
    if right < left:
        left, right = right, left
    return left + right

