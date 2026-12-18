---
title: "Deployment strategies every engineer should know"
date: 2026-12-18
draft: false
description: >-
  Recreate, rolling, blue-green, canary and rings, plus shadow traffic, A/B
  tests and feature flags: how each one works, what it costs and how you roll
  it back, with diagrams and tested Kubernetes and Argo Rollouts snippets.
tags: ["kubernetes", "deployment", "argo-rollouts", "cheat-sheet"]
images: ["social.png"]
---

**TL;DR:** A deployment strategy decides two things: how many users meet a bug
before you notice it, and how fast you can go back. Start with a rolling
update, move risky services to a canary that metrics can stop, and make every
database change work with the previous version, because that is what keeps a
rollback possible.

## The strategies side by side

| Strategy | v1 and v2 overlap | Extra capacity | Who meets a bug | Rollback |
| --- | --- | --- | --- | --- |
| Recreate | no | none | everyone | redeploy v1, second outage |
| Rolling | yes, minutes | one batch | a growing share | another rollout |
| Blue-green | only in shared state | about 2x | everyone, after the switch | switch back, seconds |
| Canary | yes, minutes to hours | small | the canary share | traffic back to v1 |
| Rings | yes, hours to days | depends on the inner strategy | the current ring | stop, revert the reached rings |
| Shadow | yes | up to about 2x | nobody directly | turn the copy off |
| A/B test | yes, days | depends on the split | cohort B | route cohort B to A |
| Feature flag | both paths in one build | none | users with the flag on | turn the flag off |

The last three are often listed as deployment strategies, but they answer other
questions. Shadow traffic is a **test**, an A/B test is a **product
experiment**, and a feature flag **separates the release from the deployment**.
You combine them with one of the first five.

The snippets below show only the fields that matter for the strategy. I ran the
full versions on Kubernetes 1.37 with Argo Rollouts 1.11, Prometheus 3.17 and
Envoy Gateway 1.10 in a local kind cluster.

## Deploying a new version

### Recreate

Stop every old pod, then start the new ones.

![Recreate in three stages: four v1 pods serve users, then zero pods run and users get errors during the downtime, then four v2 pods serve users](recreate.drawio.svg)

```yaml
strategy: {type: Recreate}
```

The outage lasts from the moment the old pods stop until the new ones pass
their readiness probes. In return, two versions never run together during an
upgrade. Use it when they must not: a single-writer volume, a schema change
that breaks the old code, or a dev environment where downtime is free.

### Rolling update

Replace pods in small batches. This is the Kubernetes default.

![Rolling update of four pods: one extra v2 pod starts, then v2 replaces v1 one pod at a time, so four pods always serve and users get both versions in the middle](rolling.drawio.svg)

```yaml
kind: Deployment
spec:
  replicas: 4
  minReadySeconds: 10
  strategy:
    type: RollingUpdate
    rollingUpdate: {maxSurge: 1, maxUnavailable: 0}
  template:
    spec:
      containers:
      - name: web
        readinessProbe: {httpGet: {path: /readyz, port: 9898}, periodSeconds: 2}
        lifecycle: {preStop: {sleep: {seconds: 10}}}
```

With the default `maxSurge` and `maxUnavailable` of 25%, four replicas may drop
to three during the update. `maxUnavailable: 0` keeps all four and pays with
one extra pod.

Three details decide whether the update is really free of downtime:

- **The readiness probe is the only check.** If it returns 200 before the app
  can serve, Kubernetes happily replaces every good pod with a bad one.
- **The `preStop` sleep covers a race.** Kubernetes removes the pod from the
  Service and starts shutting it down at the same time, so without a pause the
  last requests can reach a process that is already closing. The built-in
  `sleep` action appeared in 1.29 and is stable since 1.34.
- **A failed rollout stops, but does not roll back.** After
  `progressDeadlineSeconds` (10 minutes by default) the Deployment only reports
  `ProgressDeadlineExceeded`. Going back is your job:

```bash
kubectl rollout status deployment/web  # exits 1 when the rollout is stuck
kubectl rollout undo deployment/web
```

With GitOps, revert the commit instead. Otherwise the controller sees a
difference from Git and can bring the broken version back.

### Blue-green

Run two full environments. Blue serves users, green gets the new version and
your tests. Then the router moves all traffic at once.

![Before the switch the load balancer sends 100% of users to the blue v1 environment while green v2 is being tested; after it, green gets 100%, blue stays for an instant rollback, and both share one database](blue-green.drawio.svg)

Plain Kubernetes can do this with two Deployments and a change of the Service
selector. Argo Rollouts manages both sides for you:

```yaml
kind: Rollout
spec:
  replicas: 4
  strategy:
    blueGreen:
      activeService: web-active
      previewService: web-preview
      autoPromotionEnabled: false
```

`autoPromotionEnabled: false` makes the rollout wait for a person or a
pipeline. The default is `true`, which switches as soon as green is ready. After
the switch, blue stays for `scaleDownDelaySeconds`, and the default is only
**30 seconds**. That is also your window for an instant rollback, so make it
longer than the time you need to notice a problem.

Blue-green has two weak spots. A bug that your tests on green missed hits 100%
of users at the same moment. And the database is usually shared, so data
written by green is still there after you switch back to blue.

### Canary

Give the new version a small share of traffic, compare its metrics, and widen
the share only while they stay healthy.

![The traffic share of v2 grows from 5% to 25%, 50% and 100% with a metrics check between the steps; any failed check returns all traffic to v1](canary.drawio.svg)

```yaml
kind: Rollout
spec:
  replicas: 4
  strategy:
    canary:
      steps:
      - setWeight: 25
      - pause: {duration: 2m}
      - analysis:
          templates: [{templateName: success-rate}]
          args:
          - name: canary-hash
            valueFrom: {podTemplateHashValue: Latest}
      - setWeight: 50
      - pause: {}
```

The analysis asks Prometheus about the canary pods only:

```yaml
kind: AnalysisTemplate
metadata: {name: success-rate}
spec:
  args: [{name: canary-hash}]
  metrics:
  - name: success-rate
    interval: 30s
    count: 3
    successCondition: result[0] >= 0.95
    provider:
      prometheus:
        address: http://prometheus.example.com:9090
        query: |
          sum(rate(http_requests_total{pod_hash="{{args.canary-hash}}",status!~"5.."}[1m]))
          /
          sum(rate(http_requests_total{pod_hash="{{args.canary-hash}}"}[1m]))
```

The `pod_hash` label is not there by default. One relabeling rule in the
Prometheus scrape config copies it from the pod:

```yaml
relabel_configs:
- {source_labels: [__meta_kubernetes_pod_label_rollouts_pod_template_hash], target_label: pod_hash}
```

The metric name and the `status` label depend on your app.

When the analysis fails, Argo Rollouts aborts, returns to the stable version
and marks the Rollout as `Degraded`. Git still holds the new version at that
point, because the controller never writes to Git. Revert the commit or fix
forward.

Without a traffic router, Argo Rollouts approximates the weight with pod
counts. With four replicas one canary pod already takes about a quarter of the
traffic. For a real 5% you need a router such as a Gateway API implementation,
Istio or an AWS ALB.

### Rings and waves

Release to one group at a time: employees, then 1% of users, then one region,
then the rest. Between the rings the release **bakes**: you wait and watch.

![Version v2 spreads from employees to 1% of users, one region and all regions; a healthy bake time opens the next ring, a failed one stops the rollout and later rings stay on v1](rings.drawio.svg)

A ring orders the rollout and does not replace the strategy inside it. Each
region can still use a canary. Amazon describes pipelines that start with one
box serving at most 10% of requests, then bake for at least an hour after that
stage and 12 hours after the first wave of regions. The price is time: several
versions stay live for days, so you also need a tested fast path for urgent
fixes.

## Releasing and testing

### Shadow traffic

Users get answers from v1. A copy of each request goes to v2, and its answer is
thrown away.

![The load balancer sends each request to v1, which answers the user, and a copy to v2, whose response is compared and discarded, while duplicate writes from v2 still reach the real database](shadow.drawio.svg)

```yaml
kind: HTTPRoute
spec:
  parentRefs: [{name: my-gateway}]
  rules:
  - filters:
    - type: RequestMirror
      requestMirror:
        backendRef: {name: web-v2, port: 80}
        percent: 10
    backendRefs: [{name: web-v1, port: 80}]
```

`RequestMirror` is an extended feature of the Gateway API, so check that your
controller supports it.

The responses are discarded, **the side effects are not**. If v2 writes to the
real database, charges a card or sends an email, it happens twice. In my test
POST requests were mirrored like any other. Mirror only
read requests, or give v2 its own database and stubs for external services.

### A/B test

Split users into stable groups and compare a business metric.

![A load balancer reads a cookie or header and always sends cohort A to v1 and cohort B to v2, then their conversion is compared to see which version users prefer](ab-test.drawio.svg)

```yaml
kind: HTTPRoute
spec:
  parentRefs: [{name: my-gateway}]
  rules:
  - matches:
    - headers: [{name: x-variant, value: b}]
    backendRefs: [{name: web-v2, port: 80}]
  - backendRefs: [{name: web-v1, port: 80}]
```

The routing looks like a canary, but the question differs. A canary asks "is v2
broken?" and takes minutes or hours. An A/B test asks "do users prefer v2?" and
runs until the result is statistically significant, often for days. The
assignment has to be stable: a user who jumps between variants on every request
spoils the result. Something in front, for example the app or the edge, has to
set that header.

### Feature flags

Ship the new code switched off, and turn it on later for chosen users.

![One deployed app holds an old and a new code path; a flag service decides per user which one runs, and changing the flag needs no deploy](flag.drawio.svg)

This gives the fastest rollback in the table, because nothing is redeployed. It
also works for one feature, while all the other strategies move the whole
version. The cost is in the code: every flag adds a second path to test, and old
flags stay until somebody deletes them. [OpenFeature](https://openfeature.dev/docs/reference/intro)
gives you one API over different flag providers.

## Lesson 1: the database decides if you can roll back

All strategies except recreate run two versions against one database. If v2
renames a column, v1 breaks the moment the migration runs, and no traffic switch
fixes that.

The answer is expand and contract, also called parallel change. Here it renames
`users.name` to `users.full_name`.

![Renaming users.name to users.full_name in four deploys: expand, backfill and switch reads can be rolled back, contract drops the old column and has no way back](expand-contract.drawio.svg)

Each step works with the version before it, so you can stop or go back after any
of the first three. Only the last one closes the door. Wait with it until you are
sure you will not need the old version again.

## Lesson 2: a partial rollout can cost $460 million

In 2012 Knight Capital rolled out new trading code over several days. **One of
eight servers did not get it.** The new code reused an old flag, and on the
eighth server that flag woke up code that had been dead for years.

When the market opened, 212 customer orders turned into 4 million executions in
about 45 minutes, and the company lost more than $460 million. While searching for the
cause, engineers removed the new code from the seven good servers. That made it
worse, because those servers started running the old code too.

Two habits would have helped:

- Verify what actually runs on every instance after a rollout.
- Check that a rollback is safe before you need it. Never reuse an old flag for
  a new meaning.

## Lesson 3: a canary needs enough traffic

Suppose a service gets 10 requests a minute. A 5% canary sees **30 requests an hour**.
One error there is already a 3% error rate, and it tells you nothing. Spinnaker's
guide recommends at least 50 data points per metric before you trust a comparison.
For a quiet service, use a larger share, wait longer, or choose blue-green with
good tests.

The opposite mistake is to watch the total. If 20% of requests fail on a 5%
canary, the whole service shows only **1% errors**. I saw the same in my test
with a broken canary at 25%: its own success rate was 88%, while the whole
service still showed 97% and would have passed the 95% threshold. Always split
the metrics by version, as the `AnalysisTemplate` above does.

## How to choose

| Situation | Start with |
| --- | --- |
| Two versions must never run together | recreate |
| A normal stateless service | rolling update |
| You need an instant switch and can pay for double capacity | blue-green |
| High traffic, good metrics, expensive bugs | canary |
| Many regions or customer groups | rings, with a canary inside |
| A rewrite that must behave like the old system | shadow traffic, then a canary |
| You do not know which variant users prefer | A/B test |
| One risky feature in a large release | feature flag |

## Conclusion

- Choose a strategy by how many users meet a bug and how fast you can go back.
- Kubernetes stops a failed rolling update, but it does not roll it back.
- Judge a canary by its own metrics and give it enough traffic.
- Copied requests still have real side effects.
- A traffic switch cannot undo a database change. Expand first, contract last.

## Links

- [Kubernetes Deployments](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)
- [Argo Rollouts: blue-green](https://argo-rollouts.readthedocs.io/en/stable/features/bluegreen/), [canary](https://argo-rollouts.readthedocs.io/en/stable/features/canary/) and [analysis](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)
- [Gateway API: HTTPRoute](https://gateway-api.sigs.k8s.io/reference/api-types/httproute/)
- [Google SRE Workbook: Canarying Releases](https://sre.google/workbook/canarying-releases/)
- [Spinnaker: canary best practices](https://spinnaker.io/docs/guides/user/canary/best-practices/)
- [Amazon: Automating safe, hands-off deployments](https://builder.aws.com/content/3ErTKQOTKc5NIw031UePBPxTQ6I/automating-safe-hands-off-deployments)
- [Martin Fowler: Blue Green Deployment](https://martinfowler.com/bliki/BlueGreenDeployment.html), [Parallel Change](https://martinfowler.com/bliki/ParallelChange.html) and [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html)
- [SEC order on Knight Capital (PDF)](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)
- [TechMagic: application deployment strategies](https://www.techmagic.co/blog/best-application-deployment-strategies)
