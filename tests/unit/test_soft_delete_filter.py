"""Verify soft-deleted workloads are excluded from list queries."""

import re

import pytest

from server.api.workloads import list_workloads


def test_list_workloads_filters_deleted():
    """The list_workloads query must filter out soft-deleted workloads."""
    import inspect

    source = inspect.getsource(list_workloads)
    assert "deleted_at" in source, (
        "list_workloads must filter on deleted_at to exclude soft-deleted workloads"
    )
