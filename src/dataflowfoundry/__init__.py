import ctypes
import os

# Arrow's default allocator keeps what it frees, which was a quarter of reconciliation's peak
# memory. It is chosen when Arrow first loads, so this has to run before any module imports it.
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")


def _return_freed_memory() -> None:
    """Have glibc give large blocks back when they are freed.

    By default it raises its threshold as large blocks are freed and then keeps them, which about
    doubled reconciliation's peak memory. Setting the thresholds switches that adjustment off.
    """
    if "MALLOC_MMAP_THRESHOLD_" in os.environ:
        return  # the operator's choice
    try:
        mallopt = ctypes.CDLL(None).mallopt
    except (OSError, AttributeError, TypeError):
        return  # not glibc
    for parameter in (-3, -1):  # M_MMAP_THRESHOLD, M_TRIM_THRESHOLD
        mallopt(parameter, 128 * 1024)


_return_freed_memory()
