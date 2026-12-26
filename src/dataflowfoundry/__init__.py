import os

# Arrow's default allocator keeps what it frees, which was a quarter of reconciliation's peak
# memory. It is chosen when Arrow first loads, so this has to run before any module imports it.
os.environ.setdefault("ARROW_DEFAULT_MEMORY_POOL", "system")
