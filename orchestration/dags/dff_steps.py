"""How a pipeline command's exit code affects the task. No Airflow import, so it is unit tested."""

TEMPORARY = 75  # EX_TEMPFAIL: the database was unreachable or refused the load


def classify(returncode: int) -> str:
    if returncode == 0:
        return "ok"
    # A negative code means the process was killed, which a retry can cure.
    if returncode == TEMPORARY or returncode < 0:
        return "retry"
    return "fail"
