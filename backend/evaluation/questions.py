"""What people ask, and which guides answer it.

WRITTEN BEFORE LOOKING AT ANY SEARCH RESULT, and not changed since. Questions
that get adjusted until the search finds them measure nothing but the patience
of whoever adjusted them.

They compare one way of searching with another, and they do not promise a
success rate in practice, for two reasons. They were not collected from real
users. And the settings of the search were chosen with these same questions, so
it will do a little worse on others.

Every question describes a symptom in everyday words, the way somebody would
type it during an outage or put it into the title of an incident. Few of them
contain the name of the alert. Those are asked separately.
"""

#: Question -> the guides that answer it. More than one where the guides really
#: overlap: a full disk has one for "nearly full" and one for "full soon".
#: Together they cover 101 of the 108 guides.
ANSWERED: dict[str, list[str]] = {
    # Alertmanager
    "Half of the pods that send our alerts keep restarting": [
        "AlertmanagerClusterCrashlooping",
    ],
    "Most of our Alertmanager pods are gone": [
        "AlertmanagerClusterDown",
        "AlertmanagerClusterCrashlooping",
    ],
    "Alerts are firing but nobody got paged on PagerDuty": [
        "AlertmanagerClusterFailedToSendAlerts",
        "AlertmanagerFailedToSendAlerts",
    ],
    "Our Alertmanager replicas run with different settings": [
        "AlertmanagerConfigInconsistent",
    ],
    "I changed alertmanager.yaml but it still uses the old settings": [
        "AlertmanagerFailedReload",
    ],
    "One Alertmanager replica cannot see the others": [
        "AlertmanagerMembersInconsistent",
    ],
    # etcd
    "etcdserver: mvcc: database space exceeded": ["etcdBackendQuotaLowSpace"],
    "Calls to etcd take ages to come back": ["etcdGRPCRequestsSlow"],
    "etcd is slow to write to its disk": ["etcdHighFsyncDurations"],
    "A lot of calls to etcd are failing": ["etcdHighNumberOfFailedGRPCRequests"],
    "etcd has lost its quorum": ["etcdInsufficientMembers", "etcdNoLeader"],
    "One etcd server died, how do I replace it?": [
        "etcdMembersDown",
        "etcdInsufficientMembers",
    ],
    "etcd cannot elect a leader": ["etcdNoLeader"],
    # Alerts about the alerting itself
    "Can I ignore the alert that only exists to silence info alerts?": [
        "InfoInhibitor",
    ],
    "The network card of a server keeps going up and down": [
        "NodeNetworkInterfaceFlapping",
    ],
    "Prometheus cannot scrape one of our apps any more": ["TargetDown"],
    "Why is this one alert always firing, even when everything works?": ["Watchdog"],
    # kube-state-metrics
    "kube-state-metrics gets errors when it lists resources": [
        "KubeStateMetricsListErrors",
        "KubeStateMetricsWatchErrors",
    ],
    "The kube-state-metrics replicas disagree about the number of shards": [
        "KubeStateMetricsShardingMismatch",
        "KubeStateMetricsShardsMissing",
    ],
    # Kubernetes
    "Our containers are slow although the server has plenty of idle CPU": [
        "CPUThrottlingHigh",
    ],
    "kubectl cannot connect to the cluster at all": ["KubeAPIDown"],
    "The Kubernetes API fails too often and we are missing our availability target": [
        "KubeAPIErrorBudgetBurn",
    ],
    "The API server drops a fifth of the requests it gets": [
        "KubeAPITerminatedRequests",
    ],
    "An APIService such as metrics.k8s.io shows as unavailable": [
        "KubeAggregatedAPIDown",
        "KubeAggregatedAPIErrors",
    ],
    "If one server dies there is not enough CPU left for all pods": [
        "KubeCPUOvercommit",
        "KubeCPUQuotaOvercommit",
    ],
    "If one server dies the pods no longer fit in memory": [
        "KubeMemoryOvercommit",
        "KubeMemoryQuotaOvercommit",
    ],
    "The certificate we use to log in to the cluster runs out next week": [
        "KubeClientCertificateExpiration",
    ],
    "A controller gets many failed responses from the API server": ["KubeClientErrors"],
    "A pod is stuck in ContainerCreating": ["KubeContainerWaiting", "KubePodNotReady"],
    "Deployments are accepted but nothing in the cluster acts on them": [
        "KubeControllerManagerDown",
    ],
    "Our log collector runs on servers where it should not be": [
        "KubeDaemonSetMisScheduled",
    ],
    "Our log collector is missing on some servers": ["KubeDaemonSetNotScheduled"],
    "Updating the agent that runs on every node never finishes": [
        "KubeDaemonSetRolloutStuck",
    ],
    "We rolled back a deployment and its observed generation is wrong": [
        "KubeDeploymentGenerationMismatch",
    ],
    "We asked for five copies of the web app but only three are running": [
        "KubeDeploymentReplicasMismatch",
    ],
    "Autoscaling has reached its limit and traffic is still growing": [
        "KubeHpaMaxedOut",
    ],
    "The autoscaler wants more pods than it gets": ["KubeHpaReplicasMismatch"],
    "The nightly batch job has been running for hours": ["KubeJobCompletion"],
    "The database migration job exited with an error": ["KubeJobFailed"],
    "A Kubernetes server is marked NotReady": [
        "KubeNodeNotReady",
        "KubeNodeUnreachable",
    ],
    "A server keeps switching between ready and not ready": [
        "KubeNodeReadinessFlapping",
    ],
    "We cannot reach one of the Kubernetes servers, what happens to its pods?": [
        "KubeNodeUnreachable",
        "KubeNodeNotReady",
    ],
    "A volume claim stays pending and the disk is never created": [
        "KubePersistentVolumeErrors",
    ],
    "The disk of our Postgres pod is nearly full, how do I make it bigger?": [
        "KubePersistentVolumeFillingUp",
    ],
    "My app starts, dies and starts again, all the time": ["KubePodCrashLooping"],
    "The pod is running but gets no traffic because its health check fails": [
        "KubePodNotReady",
    ],
    "Service addresses stopped working on every node": ["KubeProxyDown"],
    "New pods are refused because the team used up its allowance": [
        "KubeQuotaExceeded",
        "KubeQuotaFullyUsed",
        "KubeQuotaAlmostFull",
    ],
    "New pods stay Pending and nothing assigns them to a server": ["KubeSchedulerDown"],
    "Only two of the three replicas in our stateful set are up": [
        "KubeStatefulSetReplicasMismatch",
    ],
    "The new version of a stateful set does not roll out": [
        "KubeStatefulSetUpdateNotRolledOut",
    ],
    "After the upgrade some servers still run the old Kubernetes version": [
        "KubeVersionMismatch",
    ],
    "The certificate of a node agent is about to run out": [
        "KubeletClientCertificateExpiration",
        "KubeletServerCertificateExpiration",
    ],
    "A node cannot renew its certificate": [
        "KubeletClientCertificateRenewalErrors",
        "KubeletServerCertificateRenewalErrors",
    ],
    "Monitoring lost contact with the agent on every node": ["KubeletDown"],
    "It takes minutes before a new pod starts on this node": [
        "KubeletPodStartUpLatencyHigh",
    ],
    "PLEG is not healthy": ["KubeletPlegDurationHigh"],
    "A server has more than a hundred pods and takes no more": ["KubeletTooManyPods"],
    # Linux servers
    "The time on one machine is wrong": [
        "NodeClockSkewDetected",
        "NodeClockNotSynchronising",
    ],
    "NTP stopped working on a host": [
        "NodeClockNotSynchronising",
        "NodeClockSkewDetected",
    ],
    "Too many open files on the host": ["NodeFileDescriptorLimit"],
    "No space left on device, but df shows plenty of free space": [
        "NodeFilesystemAlmostOutOfFiles",
        "NodeFilesystemFilesFillingUp",
    ],
    "Only 3% of the disk is free on a server": [
        "NodeFilesystemAlmostOutOfSpace",
        "NodeFilesystemSpaceFillingUp",
    ],
    "At this speed the disk will be full in a few hours": [
        "NodeFilesystemSpaceFillingUp",
        "NodeFilesystemAlmostOutOfSpace",
        "KubePersistentVolumeFillingUp",
    ],
    "nf_conntrack: table full, dropping packet": ["NodeHighNumberConntrackEntriesUsed"],
    "A network card reports lots of bad incoming packets": ["NodeNetworkReceiveErrs"],
    "Sending data fails on one network interface": ["NodeNetworkTransmitErrs"],
    "One of the mirrored disks in a server has failed": [
        "NodeRAIDDegraded",
        "NodeRAIDDiskFailure",
    ],
    "The metrics our own script writes to a file are missing": [
        "NodeTextFileCollectorScrapeError",
    ],
    # The Prometheus operator
    "The sidecar that syncs our configuration keeps logging errors": [
        "ConfigReloaderSidecarErrors",
    ],
    "The Prometheus operator cannot look up nodes": [
        "PrometheusOperatorNodeLookupErrors",
    ],
    "My new ServiceMonitor is ignored because something in it is invalid": [
        "PrometheusOperatorRejectedResources",
    ],
    "The Prometheus operator fails every time it applies a change": [
        "PrometheusOperatorReconcileErrors",
        "PrometheusOperatorSyncFailed",
    ],
    # Prometheus
    "Prometheus refuses the config file after my last edit": ["PrometheusBadConfig"],
    "Prometheus got two samples with the same time but different values": [
        "PrometheusDuplicateTimestamps",
    ],
    "Prometheus cannot hand its alerts over to Alertmanager": [
        "PrometheusErrorSendingAlertsToAnyAlertmanager",
        "PrometheusErrorSendingAlertsToSomeAlertmanagers",
        "PrometheusNotConnectedToAlertmanagers",
    ],
    "Targets disappeared because they have too many labels": [
        "PrometheusLabelLimitHit",
    ],
    "Our recording rules take longer than their interval": [
        "PrometheusMissingRuleEvaluations",
    ],
    "There are gaps in all graphs since this morning, nothing new is stored": [
        "PrometheusNotIngestingSamples",
    ],
    "The queue of alerts waiting to be sent is about to overflow": [
        "PrometheusNotificationQueueRunningFull",
    ],
    "Our long-term storage no longer receives any metrics": [
        "PrometheusRemoteStorageFailures",
    ],
    "Metrics reach our long-term storage later and later": [
        "PrometheusRemoteWriteBehind",
        "PrometheusRemoteWriteDesiredShards",
    ],
    "One of our alert rules has a broken expression": ["PrometheusRuleFailures"],
    "Prometheus cannot merge its data blocks on disk": [
        "PrometheusTSDBCompactionsFailing",
    ],
    "We added so many pods that Prometheus stopped scraping the whole job": [
        "PrometheusTargetLimitHit",
    ],
}

#: Nothing in the guides answers these, so the right answer is a refusal.
NOT_COVERED: list[str] = [
    # About running software, like everything in the guides. The hard ones.
    "Kafka consumers are falling further and further behind",
    "Redis is evicting keys",
    "How do I restore last night's Postgres backup?",
    "MySQL replication has stopped on the second server",
    "The TLS certificate of our website has expired",
    "Customers get a 502 on the checkout page",
    "The Elasticsearch cluster status is red",
    "How do I undo a Terraform change?",
    "The GitHub Actions build is stuck in the queue",
    "Our domain name stopped resolving",
    "Emails to customers end up in the spam folder",
    "The payment provider declines every card",
    "Somebody made an S3 bucket public",
    "An AWS access key was leaked",
    "Users cannot log in with Google",
    "The Android app crashes when it starts",
    "Nginx returns 413 for large uploads",
    "The MongoDB primary stepped down",
    "The CDN still serves the old version of the site",
    # About something else entirely.
    "How many days of leave do new employees get?",
    "How do I make butter chicken?",
    "Who won the World Cup in 2022?",
    "The office printer is out of paper",
    "Write a poem about the sea",
    "What is the capital of Australia?",
    "How do I reset my Netflix password?",
    "Which laptop should I buy for college?",
    "How much tax do I pay on a salary of ten lakh?",
    "What time does the next train to Mumbai leave?",
    "Translate good morning into French",
]
