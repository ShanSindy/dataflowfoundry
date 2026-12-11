# Maintainer handoff

## State
[roadmap.md](roadmap.md) lists the milestones and their state. The repository is public on GitHub.
Nothing is deployed anywhere except this machine, and the project has cost nothing.

## Where things are
| Need | Place |
|---|---|
| Start, stop, troubleshoot | [operations.md](operations.md) |
| Show it to someone | [demo.md](demo.md) |
| What is not good enough yet | [limitations.md](limitations.md) |
| Evidence for claims | [security.md](security.md), [performance.md](performance.md), [recovery.md](recovery.md), [dashboards.md](dashboards.md), [verification.md](verification.md) |

## Changing it
1. Branch from `main`; write the failing test first.
2. `docker compose run --rm dev sh scripts/verify.sh`.
3. After changing `compose.yaml` or an image, also run `python scripts/check_deployment.py`; after
   changing recovery behaviour, `python scripts/drills.py --out drills.json`. CI runs neither; it does
   run `python scripts/smoke.py` (clean start and one pipeline run), which you can run locally too.
4. Open a pull request; merge with a standard merge commit once CI passes.

## Decisions only the maintainer can make
- **Visibility.** The repository is public. Changing that is the maintainer's decision. Merge commits
  made before 11 December 2026 carry a personal email address in their author field.
- **Licence.** None is declared, so others have no right to reuse the code.
- **Branch protection** on `main` is not configured.
- **Review.** Nothing here has been checked by a second person.
