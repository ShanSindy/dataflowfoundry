# 0003. Web applications on internal networks behind a forwarder

Date: 2026-12-10. Status: accepted.

## Context
Superset and Airflow are large applications with many dependencies, some with known flaws the
project cannot fix. A published port needs a network that is not internal, which also gives the
container a route to the internet.

## Decision
Superset, Airflow and the database sit only on internal networks. A separate `gateway` container,
running a short standard-library TCP forwarder, publishes the two ports on 127.0.0.1. It holds no
secret and is not attached to the database network.

## Rejected
- `com.docker.network.bridge.enable_ip_masquerade=false`: tried first; outbound connections still
  worked on Docker Desktop.
- Host firewall rules: a change to the machine outside the project.
- A reverse proxy image: another dependency to patch for a job that needs no HTTP handling.

## Consequences
A compromised web application cannot send data out through its own network. The forwarder is code
this project owns and tests. It adds no authentication or TLS.
