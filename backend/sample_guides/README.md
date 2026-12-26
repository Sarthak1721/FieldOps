# Sample guides

`python seed.py` attaches these to the demo services. Each folder is named after
the service it belongs to.

108 of the 110 are the official runbooks of the
[prometheus-operator project](https://github.com/prometheus-operator/runbooks).
When an alert from its widely used monitoring setup for Kubernetes fires, the
link in it leads to one of these. They are here so that the search is tested on
guides somebody else wrote, with everything real guides come with: sections that
only say "TODO", a code block nobody closed, a heading with the wrong name.

- They are **unchanged** copies from commit
  [`a685d14`](https://github.com/prometheus-operator/runbooks/tree/a685d14cf5128bb30e2bf935c3983decd772d885/content/runbooks),
  published under the Apache License 2.0. The full text is in
  [LICENSE-prometheus-operator-runbooks](LICENSE-prometheus-operator-runbooks).
- Only the folders are different:

  | Folder here | Folder there |
  |---|---|
  | `kubernetes` | `kubernetes` |
  | `etcd` | `etcd` |
  | `alertmanager` | `alertmanager` |
  | `linux-servers` | `node`, and `NodeNetworkInterfaceFlapping` from `general` |
  | `prometheus` | `prometheus`, `prometheus-operator`, `kube-state-metrics` and the rest of `general` |

The other two, in `checkout-api` and `orders-db`, were written for this project
and belong to two of the demo incidents.
