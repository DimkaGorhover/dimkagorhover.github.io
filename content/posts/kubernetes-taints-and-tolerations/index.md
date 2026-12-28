---
title: "Kubernetes taints and tolerations, explained with diagrams"
date: 2026-12-28
draft: false
description: >-
  A cheat sheet of taints and tolerations: how they match, what NoSchedule,
  PreferNoSchedule and NoExecute do to new and running pods, which taints
  Kubernetes adds by itself, and five lessons about dedicated nodes, dead
  nodes, disruption budgets, DaemonSets and access control.
tags: ["kubernetes", "scheduling", "taints", "cheat-sheet"]
images: ["social.png"]
---

**TL;DR:** A taint on a node keeps pods away, and a toleration on a pod lets it
ignore that taint. A toleration only permits a node, so a dedicated node pool
also needs a label and a node affinity. The `NoExecute` effect removes running
pods too, and it does not ask your PodDisruptionBudget first.

## The taint and the toleration

A taint has a key, an optional value and an effect. You put it on a node:

```bash
kubectl taint nodes gpu-node dedicated=gpu:NoSchedule
kubectl taint nodes gpu-node dedicated=gpu:NoSchedule-  # the minus removes it
```

A toleration sits in the pod spec and names the taint it accepts. Every field
you write has to match.

This is how the fields line up.

![The taint dedicated=gpu:NoSchedule split into key, value and effect, each joined to the same field of a toleration; the operator only says how to compare the value. Exists accepts any value, a missing effect accepts any effect, and Exists without a key accepts any taint](match.drawio.svg)

These are the results for the taint `dedicated=gpu:NoSchedule`:

| Toleration | Matches | Why |
| --- | --- | --- |
| `{key: dedicated, operator: Equal, value: gpu, effect: NoSchedule}` | yes | all fields are the same |
| `{key: dedicated, value: gpu, effect: NoSchedule}` | yes | `Equal` is the default operator |
| `{key: dedicated, operator: Exists, effect: NoSchedule}` | yes | `Exists` accepts any value |
| `{key: dedicated, operator: Exists}` | yes | no effect means any effect |
| `{operator: Exists}` | yes | no key means any taint |
| `{key: dedicated, operator: Equal, value: db, effect: NoSchedule}` | no | another value |
| `{key: dedicated, operator: Exists, effect: NoExecute}` | no | another effect |
| `{key: dedicated, effect: NoSchedule}` | no | `Equal` compares `gpu` with an empty value |

The last row is easy to get wrong: without a `value` you have to write
`operator: Exists`.

Kubernetes 1.35 added the operators `Gt` and `Lt` for numeric values. They are
alpha and off by default, so the API server rejects them on a normal cluster.

I ran everything in this post on Kubernetes 1.37, in a local kind cluster with
three workers.

## The three effects

The effect decides what happens to a pod that does not tolerate the taint.

The table shows a new pod and a running pod for each effect.

![Pods without a toleration: NoSchedule and NoExecute keep new pods out, PreferNoSchedule avoids the node if possible; running pods stay under NoSchedule and PreferNoSchedule and are evicted only by NoExecute](effects.drawio.svg)

`PreferNoSchedule` is a wish. The scheduler avoids the node while it has a
better one, and still uses it when there is no other choice. **Only `NoExecute`
touches pods that already run.** If you add a `NoSchedule` taint to a busy node,
its old pods stay until something else restarts them.

## Several taints on one node

A node can have many taints. Kubernetes crosses out the ones the pod tolerates,
and the rest take effect.

Here the pod tolerates two of three taints.

![A node has the taints dedicated=gpu:NoSchedule, maintenance=now:NoExecute and disk=slow:NoSchedule; the pod tolerates the first two, so they are crossed out, and the left-over NoSchedule taint keeps a new pod out while a running pod keeps running](filter.drawio.svg)

So one tolerated taint is not enough. The pod has to tolerate every
`NoSchedule` and `NoExecute` taint of the node before it can be placed there.

You will also meet taints that you did not add:

| Taint | Effect | Who adds it, and when |
| --- | --- | --- |
| `node-role.kubernetes.io/control-plane` | `NoSchedule` | kubeadm, on control plane nodes |
| `node.kubernetes.io/unschedulable` | `NoSchedule` | the control plane, after `kubectl cordon` |
| `node.kubernetes.io/memory-pressure`, `disk-pressure`, `pid-pressure` | `NoSchedule` | the control plane, when the node runs out of memory, disk or process IDs |
| `node.kubernetes.io/not-ready` | `NoExecute` | the control plane, when the node reports it is not ready |
| `node.kubernetes.io/unreachable` | `NoExecute` | the control plane, when the node stops reporting |
| `node.kubernetes.io/out-of-service` | `NoExecute` | you, when a node is shut down and will not come back soon |

## Lesson 1: a toleration does not attract

A toleration opens the door to a node, but the scheduler can still choose any
other. I started six pods that tolerate the taint of a dedicated node. **Only
two of the six landed on it.**

This is where the six pods went, with and without a node affinity.

![With only a toleration, six pods spread two each over the tainted gpu node and two normal nodes; with a toleration and a node affinity all six run on the gpu node](attract.drawio.svg)

To dedicate nodes you need both directions. The taint keeps other pods out, and
a label with a node affinity brings yours in:

```bash
kubectl taint nodes gpu-node dedicated=gpu:NoSchedule
kubectl label nodes gpu-node dedicated=gpu
```

```yaml
spec:
  tolerations:
  - key: dedicated
    operator: Equal
    value: gpu
    effect: NoSchedule
  affinity:
    nodeAffinity:
      requiredDuringSchedulingIgnoredDuringExecution:
        nodeSelectorTerms:
        - matchExpressions:
          - key: dedicated
            operator: In
            values: [gpu]
```

With both parts, all six pods ran on the dedicated node. A `nodeSelector` with
the same label works too. With the affinity but no toleration, the pods stay
`Pending`.

## Lesson 2: a dead node keeps its pods for about six minutes

When a node stops responding, the control plane waits 50 seconds by default,
marks it `Unknown` and adds the `unreachable:NoExecute` taint. The pods are
still not deleted, because Kubernetes gives every pod a toleration for this
taint with `tolerationSeconds: 300`.

The timeline starts when the node goes silent.

![Timeline of a dead node: at 0 s it stops responding, at about 50 s it is marked Unknown and gets the unreachable:NoExecute taint, at about 80 s a pod with tolerationSeconds 30 is deleted, and at about 350 s a pod with the default 300 s is deleted](dead-node.drawio.svg)

For a stateless service you can shorten that:

```yaml
tolerations:
- key: node.kubernetes.io/unreachable
  operator: Exists
  effect: NoExecute
  tolerationSeconds: 30
- key: node.kubernetes.io/not-ready
  operator: Exists
  effect: NoExecute
  tolerationSeconds: 30
```

Do not go too low. A short network problem then moves pods that were fine.

A StatefulSet needs more than that. Its pod is marked for deletion, but the dead
node cannot confirm it, so **the pod hangs in `Terminating` and gets no
replacement**. When you are sure that the machine is off, say so:

```bash
kubectl taint nodes gpu-node node.kubernetes.io/out-of-service=nodeshutdown:NoExecute
```

Kubernetes then force-deletes the pods on that node and detaches their volumes.
Remove this taint yourself when the node is back.

## Lesson 3: NoExecute ignores PodDisruptionBudgets

A PodDisruptionBudget (PDB) protects a service from planned disruptions, but
only when they go through the Eviction API. `kubectl drain` uses that API. The
controller behind `NoExecute` deletes the pods directly.

Both panels start with three pods and a budget of at least two.

![kubectl drain goes through the Eviction API, which checks the PDB, so one pod is evicted, two keep running and the drain waits; a NoExecute taint deletes all three pods directly without checking the PDB](pdb.drawio.svg)

I tried both with three replicas and `minAvailable: 2`. The drain evicted one
pod and then waited:

```text
error when evicting pods/"web-8498c7d67d-jdk5w" -n "pdb" (will retry after 5s):
Cannot evict pod as it would violate the pod's disruption budget.
```

The `NoExecute` taint **took down all three within a second**. For planned
maintenance use `kubectl drain`, and keep `NoExecute` for nodes where the pods
must leave now.

## Lesson 4: DaemonSets do not cover your own taints

DaemonSet pods get tolerations for most of the built-in taints from the table
above, so they keep running on nodes with a problem. Your own taints are not on
that list, and neither is the control plane one. A log or metrics agent then
misses those nodes, and nothing fails: the DaemonSet reports 2 of 2 pods ready.

The same four nodes, before and after the DaemonSet gets a toleration.

![Without a toleration of its own a DaemonSet runs on two of four nodes and misses the tainted control plane and gpu node; with operator Exists it runs on all four](daemonset.drawio.svg)

For an agent that belongs on every node, tolerate everything:

```yaml
tolerations:
- operator: Exists
```

Do not copy this into a normal Deployment. It also tolerates `unreachable`
with no time limit, so **the pod is never moved off a dead node**.

To see the taints your agents have to tolerate, list them:

```bash
kubectl get nodes -o custom-columns='NODE:.metadata.name,TAINTS:.spec.taints[*].key'
```

## Lesson 5: a taint is not access control

Everyone who can create a pod can also write a toleration for your taint. Or
they can set `nodeName`, which skips the scheduler and with it the `NoSchedule`
check.

Three pods try to reach the tainted node.

![Pod A without a toleration is blocked at the scheduler, pod B adds the toleration and is allowed onto the gpu node, pod C sets nodeName and skips the scheduler; an admission policy in front of the scheduler can reject B and C](bypass.drawio.svg)

If only one team may use the nodes, enforce that when the pod is created. This
built-in policy type, stable since Kubernetes 1.30, needs no extra tools. It
allows the toleration only in the `gpu-team` namespace:

```yaml
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata: {name: gpu-nodes}
spec:
  matchConstraints:
    resourceRules:
    - apiGroups: [""]
      apiVersions: [v1]
      operations:
      - CREATE
      - UPDATE
      resources: [pods]
  validations:
  - message: only the gpu-team namespace may tolerate dedicated=gpu
    expression: >-
      object.spec.?tolerations.orValue([]).all(t,
        has(t.key) && t.key != "" && t.key != "dedicated")
  - message: nodeName skips the scheduler and its taint check
    expression: request.operation != "CREATE" || !has(object.spec.nodeName)
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata: {name: gpu-nodes}
spec:
  policyName: gpu-nodes
  validationActions: [Deny]
  matchResources:
    namespaceSelector:
      matchExpressions:
      - key: kubernetes.io/metadata.name
        operator: NotIn
        values:
        - gpu-team
        - kube-system
```

It covers `UPDATE` because tolerations can be added to a running pod. The first
rule also rejects a bare `operator: Exists`, so add the namespaces of your node
agents next to `kube-system`.

## Conclusion

- A toleration allows a node. A label and a node affinity choose it.
- `NoSchedule` stops new pods, `NoExecute` also removes the running ones.
- By default a pod leaves a dead node after about six minutes. Set
  `tolerationSeconds` where that is too long.
- Drain a node for maintenance, because a `NoExecute` taint skips the PDB.
- After you add a taint, check which DaemonSets no longer reach the node.

## Links

- [Kubernetes: Taints and Tolerations](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/)
- [Kubernetes: well-known labels, annotations and taints](https://kubernetes.io/docs/reference/labels-annotations-taints/)
- [Kubernetes: assigning pods to nodes](https://kubernetes.io/docs/concepts/scheduling-eviction/assign-pod-node/)
- [Kubernetes: disruptions and PodDisruptionBudgets](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)
- [Kubernetes: non-graceful node shutdown](https://kubernetes.io/docs/concepts/cluster-administration/node-shutdown/#non-graceful-node-shutdown)
- [Kubernetes: DaemonSet taints and tolerations](https://kubernetes.io/docs/concepts/workloads/controllers/daemonset/#taints-and-tolerations)
- [Kubernetes: ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)
- [Kubernetes: device taints](https://kubernetes.io/docs/concepts/resource-management/dynamic-resource-allocation/device-taints/), for tainting a single device of a node, stable since 1.37
