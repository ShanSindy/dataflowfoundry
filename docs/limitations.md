# Known limitations

**Scope.** One machine, loopback only, synthetic data, one currency, batch only. Not production
ready, and no compliance claim of any kind.

| Area | Limitation | A next step |
|---|---|---|
| Review | No review by a second person; AI agent review covered only incremental restatement and publication | Have another engineer review it |
| Pipeline | One load lock; deliveries load one at a time | Lock per entity or partition |
| Pipeline | No delete markers; removing records needs reprocessing and a full rebuild | Tombstone records in the contract |
| Warehouse | An incremental build still costs most of a full one: tests and summary marts cover all history | Maintain marts incrementally and scope data tests to changed rows |
| Warehouse | While a build keeps failing, dashboards go on showing the last published figures; only the Data operations dashboard says so | Show the age of the published build on every dashboard |
| Quality | Rules are code; changing a contract means a code change | Versioned contracts with migration rules |
| Warehouse | Charts loaded during a publication can come from two builds | Version the published build and query one version |
| Orchestration | No alerting; failures show in the UI only | A local notification on failure |
| Orchestration | The build step is recorded after publication, on its own connection: a process killed in between leaves no step row, and a lost commit reply can record a published build as failed. Rerunning corrects it | Record publication inside the swap transaction |
| Orchestration | Under Airflow the build shares the scheduler container's 2 GB limit; its headroom there is not measured | Measure it, or run the pipeline in its own container |
| Testing | CI starts the database and Superset and runs the DAG once on a tiny dataset; it does not render dashboards, run the Airflow scheduler or test recovery | Browser checks of the dashboards in CI |
| Dashboards | Delay rate for recent weeks is biased low | Report by cohort once deliveries mature |
| Security | No TLS; secrets are plain files; fixable advisories remain in upstream images | See [security.md](security.md) |
| Backup | Manual, unencrypted, same disk | Schedule, encrypt and copy elsewhere |
| Scale | Measured to 3.9 million rows | Measure further before claiming more |
| Data | Synthetic patterns are simple and uniform | Seasonality and skew in the generator |
