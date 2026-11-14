# 0018 · No firewall rule for PostgreSQL; pg_hba.conf loopback-only is the guard

- Date: 2026-11-14
- Status: Accepted (owner)
- Brief sections: 4, 9
- Task: E0-S4-T1
- Changes: decision 0015 ("Network exposure")

## Context

Decision 0015 expected Docker Desktop containers to reach `host.docker.internal:5432` from a Docker subnet. It asked for a `pg_hba.conf` entry for that subnet plus a Windows Firewall rule blocking inbound 5432 from everywhere else.

E0-S4-T1 tested this on the owner's machine (Docker Desktop 29.6.2, Windows 11):

- A container connecting to `host.docker.internal:5432` arrives at PostgreSQL from **`127.0.0.1`** (`inet_client_addr()` = `127.0.0.1`). Docker Desktop relays the connection through a process on the host.
- So no Docker subnet entry is needed. The existing `pg_hba.conf` already allows `host all all 127.0.0.1/32` and `::1/128` with `scram-sha-256` and nothing else.
- PostgreSQL has `listen_addresses = '*'`, so it accepts TCP on every interface, but `pg_hba.conf` rejects any login that isn't from loopback.

## Decision

The owner chose to keep it simple for now:

- **No Windows Firewall rule** for 5432, and **`listen_addresses` stays `'*'`**.
- **`pg_hba.conf` is unchanged.** Its loopback-only, `scram-sha-256` lines are the guard against other machines.
- Builder and verifier containers still have no database access: they join only the internal `builder-net`, which cannot resolve or reach the host (tested in E0-S4-T1), and they never get database credentials.

## Effect

- This drops the firewall and `pg_hba.conf` subnet parts of decision 0015. Everything else in 0015 stands.
- Because Docker Desktop connections show up as `127.0.0.1`, `pg_hba.conf` can't tell a container from a host program. The real boundary for builder and verifier containers is network isolation (`builder-net`), not `pg_hba.conf`.
- Revisit before any shared or server setup (decision 0008), or if the machine joins an untrusted network.
