# Orders database disk is filling up

## Meaning

The disk that holds the orders database is more than 80% full. At 100%
PostgreSQL stops, and it does not start again until there is room.

## Impact

None yet. When the disk is full, checkout and the order history go down with
the database.

## Diagnosis

How much is left, and what takes the space?

```shell
df -h /var/lib/postgresql
```

```sql
SELECT relname, pg_size_pretty(pg_total_relation_size(oid)) AS size
FROM pg_class WHERE relkind = 'r'
ORDER BY pg_total_relation_size(oid) DESC LIMIT 10;
```

Look for a replication slot that nobody reads from. It makes PostgreSQL keep
every old log file, and it is the usual reason for sudden growth:

```sql
SELECT slot_name, active, pg_size_pretty(
  pg_wal_lsn_diff(pg_current_wal_lsn(), restart_lsn)) AS kept
FROM pg_replication_slots;
```

## Mitigation

### A replication slot is not active

**This cannot be undone.** Whatever read from the slot has to be set up again.
Make sure that nobody needs it, then drop it:

```sql
SELECT pg_drop_replication_slot('<slot_name>');
```

### The tables themselves have grown

Make the disk bigger. This needs no downtime:

```shell
kubectl -n platform edit pvc orders-db-data
```

Set `.spec.resources.requests.storage` to the new size and wait until the
status shows it.

Never delete files from `pg_wal` by hand. The database will not start again.
