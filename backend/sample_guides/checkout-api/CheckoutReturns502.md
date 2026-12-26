# Checkout returns 502

## Meaning

The load balancer in front of the checkout API has no healthy server to send
orders to, so it answers with 502 itself. The API may well be running. What
counts is that its health check fails.

## Impact

Nobody can pay. Undo first, investigate afterwards.

## Diagnosis

Was anything deployed in the last hour? That is the usual cause.

```shell
kubectl -n payments rollout history deploy/checkout-api
```

See why the servers are not healthy:

```shell
kubectl -n payments get pods -l app=checkout-api
kubectl -n payments logs deploy/checkout-api --tail=100
```

`connection refused` on port 5432 in the logs means that the API is fine and
the orders database is not. Continue with the guides for `orders-db`.

## Mitigation

### Right after a deploy

Go back to the previous version. This restarts every checkout pod, so orders
keep failing for about another 30 seconds.

```shell
kubectl -n payments rollout undo deploy/checkout-api
```

### Without a recent deploy

Restart the pods one after the other. Orders that are being processed get to
finish.

```shell
kubectl -n payments rollout restart deploy/checkout-api
```

Still 502 after five minutes? Call the Payments team lead.
