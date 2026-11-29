---
title: "Instant ArgoCD sync when GitLab.com can't reach your cluster"
date: 2026-11-29
draft: false
description: >-
  GitLab.com webhooks can't reach an ArgoCD that lives on an internal network,
  so every push waited up to five minutes for the next reconcile. A CI job on
  an in-network runner sends ArgoCD a minimal GitLab push payload instead, and
  apps sync within seconds.
tags: ["argocd", "gitlab", "gitops", "kubernetes", "ci"]
---

**TL;DR:** GitLab.com can't send a webhook to an ArgoCD that only exists on
the internal network. A small CI job on a self-hosted runner, which can reach
ArgoCD, posts a fake GitLab push event to ArgoCD's `/api/webhook`, and the
apps refresh within seconds instead of up to five minutes.

## Background

I was the team lead of a data platform team at a large retail group. We ran a
40-node bare-metal RKE2 cluster, and everything on it was deployed by ArgoCD
from one GitOps repository: 66 Helm charts and about 100 applications, all
with auto-sync on. The repository lived on GitLab SaaS (gitlab.com). ArgoCD
and the GitLab runners lived on the company network.

## Issue

ArgoCD finds new commits by polling git every `timeout.reconciliation`, which
is 300 seconds by default. **After a merge to `main`, a change could sit
unnoticed for up to five minutes** before ArgoCD picked it up. For a one-line
values fix that's a long time to wait.

The standard fix is a webhook: the git host calls ArgoCD's `/api/webhook` on
every push, and ArgoCD refreshes the matching apps right away. That didn't
work here. GitLab.com sends project webhooks from its own cloud, and our
ArgoCD answered only on an internal hostname. **The webhook had no way to
reach it.**

The diagram shows the two networks. Every connection that worked was opened
from inside: the runners poll gitlab.com for jobs, and ArgoCD fetches git
from it. The webhook was the only one that had to come in.

{{< seecode src="diagrams/argocd-network.html" title="gitlab.com sits on the internet; the runner cluster and the RKE2 cluster sit on the company network. The runner and ArgoCD only open outbound connections to gitlab.com; the native webhook from gitlab.com to the ingress is blocked; the CI job posts to ArgoCD over the internal network" ratio="16/9" >}}

The other options were not better:

- Lowering `timeout.reconciliation` makes every one of the 100 apps poll git
  more often, all day, to save minutes on the few pushes that matter.
- Opening ArgoCD to GitLab.com's webhook IP ranges puts an internal admin
  service on the internet.
- Calling `argocd app refresh` from CI needs an ArgoCD account and an API
  token with rights on the apps.
- A webhook relay service puts a third party in the deploy path.

## The fix: let CI send the webhook

Something that can reach ArgoCD already runs on every push: the CI pipeline.
Our self-hosted runners sit on the same network as ArgoCD. So instead of
GitLab.com calling ArgoCD, a CI job on a runner calls it, with a body shaped
like a GitLab push event.

The diagram shows the path from a push to a synced app.

{{< seecode src="diagrams/argocd-ci-webhook.html" title="A push to gitlab.com starts a pipeline; a job on an in-network runner posts a push payload to ArgoCD's /api/webhook; ArgoCD refreshes the matching apps and auto-sync deploys them" ratio="16/9" >}}

ArgoCD's webhook endpoint is built into `argocd-server` and is not behind
SSO, so no account is needed. It checks a shared secret instead: set
`webhook.gitlab.secret` in `argocd-secret`, and ArgoCD rejects GitLab events
whose `X-Gitlab-Token` header doesn't match. I stored the same random token
as a masked, protected CI variable `ARGOCD_WEBHOOK_SECRET`.

Here's the job. It ran on ArgoCD 3.5 with the `argo-cd` Helm chart 10.9.

```yaml
argocd:notify:
  stage: .post
  image: registry.example.com/tools:latest   # needs wget and jq
  allow_failure: true
  variables:
    GIT_STRATEGY: none
    ARGOCD_WEBHOOK_URL: "https://argocd.internal.example.com/api/webhook"
  rules:
    - if: $CI_PIPELINE_SOURCE == "push" && $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
  script:
    - |-
      set -eu
      : "${ARGOCD_WEBHOOK_SECRET:?is not set}"
      payload=$(jq -nc \
        --arg ref "refs/heads/${CI_COMMIT_BRANCH}" \
        --arg web_url "${CI_PROJECT_URL}" \
        --arg default_branch "${CI_DEFAULT_BRANCH}" \
        '{object_kind: "push", ref: $ref,
          project: {web_url: $web_url, default_branch: $default_branch}}')
      wget -O- -T 5 \
        --header="Content-Type: application/json" \
        --header="X-Gitlab-Event: Push Hook" \
        --header="X-Gitlab-Token: ${ARGOCD_WEBHOOK_SECRET}" \
        --post-data="$payload" \
        "${ARGOCD_WEBHOOK_URL}"
```

What the lines do:

- `X-Gitlab-Event: Push Hook` is how ArgoCD picks its GitLab parser. Without
  it the request gets `400 Unknown webhook event`.
- The body has only the fields ArgoCD reads from a GitLab push: `ref`,
  `project.web_url` and `project.default_branch`. The real GitLab payload has
  dozens more.
- `GIT_STRATEGY: none` skips the clone. The job needs only CI variables.
- `allow_failure: true` keeps `main` green if ArgoCD is down. The five-minute
  reconcile is still there as a safety net.
- No `-k` or `--ca-certificate`. Our runner pods mount the internal CA over
  the system trust store, so `wget` verifies the certificate as is.

The real job also has a `DRY_RUN` switch that prints the payload instead of
sending it. I left that out.

To check it, push to `main`, then look at the `argocd-server` log:

```bash
kubectl -n argocd logs deploy/argocd-server | grep -E 'Received push event|refreshing app'
```

```text
# trimmed, app names are examples
level=info msg="Received push event repo: https://gitlab.com/my-group/gitops, revision: main, touchedHead: true"
level=info msg="refreshing app from webhook" application=ingress-nginx
level=info msg="refreshing app from webhook" application=cert-manager
...
```

`touchedHead: true` is the line that matters. The apps go to `Syncing` within
seconds.

## Three gotchas from reading ArgoCD's source

My first design followed what a GitLab payload "should" look like. A review
against the ArgoCD source code
([`util/webhook/webhook.go`](https://github.com/argoproj/argo-cd/blob/v3.5.3/util/webhook/webhook.go))
found three mistakes in it, and none of them would have shown up as an
error.

**`default_branch` decides whether `HEAD` apps refresh.** Almost all our apps
use `targetRevision: HEAD`. For those, ArgoCD doesn't compare branch names.
It refreshes them only when `project.default_branch` in the payload equals the
pushed branch, which it reports as `touchedHead`. Leave `default_branch` out
and the webhook matches the repo but refreshes nothing.

**The repo is matched on `project.web_url`, not the clone URL.** My draft
sent `project.git_http_url` with `.git` on the end, since that's what the
apps have in `repoURL`. ArgoCD ignores that field. It builds a regex from
`web_url` (the project page URL, no `.git`) that also accepts the `.git`
suffix, `ssh://` and `git@` forms. `$CI_PROJECT_URL` is exactly that page
URL. Don't use `$CI_REPOSITORY_URL`: it has the job token in it.

**HTTP 200 means "queued", not "refreshed".** The handler puts the payload on
a queue and answers 200 before it looks at a single app. A payload that
matches nothing still gets 200. So the job's green check proves only that
ArgoCD accepted the token and parsed the JSON. The `argocd-server` log above
is the real check.

A smaller one: the ingress for ArgoCD had a `limit-whitelist` annotation with
a few internal ranges, and my plan had a step to add the runner IPs to it. That
annotation is a rate-limit exemption in ingress-nginx, not an allowlist. The
runners could already reach the endpoint. The token is what actually
protects it.

## What I dropped

The first working version was a 112-line Python script run with `uv`, with
its own CA bundle handling and pretty output. Once the payload was down to
three fields, all it did was build a small JSON and POST it. `jq` and `wget`
do that, and the tools image already had them, so the script went.

I also dropped the changed-file list. A GitLab push carries `commits[]` with
`added`, `modified` and `removed` paths, and ArgoCD can use them to refresh
only the apps whose files changed. But it filters on the
`argocd.argoproj.io/manifest-generate-paths` annotation, not on
`source.path`, and none of our apps set it. With no annotation, every matched
app refreshes anyway. Computing the diff needed a full clone and bought
nothing. If you set the annotation on your apps, add `commits[]` back and the
refresh gets precise.

## What it does not do

- It refreshes, it doesn't sync. Deploys happen only because our apps have
  auto-sync on. An app without it goes `OutOfSync` within seconds and waits
  for a human.
- It covers apps that track the default branch. An app pinned to another
  branch or a tag is matched by name instead of `touchedHead`, and this job
  only fires for `main`.
- A refresh of about 100 apps at once loads the repo-server, the same load as
  a normal reconcile cycle. `manifest-generate-paths` is the way to narrow it.

When it doesn't work, these are the usual causes:

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Job passes, nothing refreshes | `web_url` or `default_branch` doesn't match | Use `$CI_PROJECT_URL` and `$CI_DEFAULT_BRANCH`, check `touchedHead` in the log |
| `400 Webhook processing failed` | Token mismatch | The CI variable must equal `webhook.gitlab.secret` |
| `400 Unknown webhook event` | Missing `X-Gitlab-Event` header | Send `X-Gitlab-Event: Push Hook` |
| TLS verification error | Runner doesn't trust the internal CA | Mount the CA into the job image's trust store |
| Job never runs | Not a push to the default branch | Check the `rules:` condition |

## Conclusion

- If your git host can't reach ArgoCD, your CI runner probably can. Let it
  send the webhook.
- ArgoCD reads three fields from a GitLab push: `ref`, `project.web_url` and
  `project.default_branch`. That's the whole payload.
- **A 200 from `/api/webhook` means the event was queued, not that any app
  matched.** Check `touchedHead` in the `argocd-server` log.
- Changed-file filtering only works with the `manifest-generate-paths`
  annotation. Without it, skip `commits[]` and the clone.

## Links

- [ArgoCD: Git webhook configuration](https://argo-cd.readthedocs.io/en/stable/operator-manual/webhook/)
- [ArgoCD: manifest-generate-paths annotation](https://argo-cd.readthedocs.io/en/stable/operator-manual/high_availability/#manifest-paths-annotation)
- [GitLab: push event payload](https://docs.gitlab.com/user/project/integrations/webhook_events/)
- [GitLab: predefined CI/CD variables](https://docs.gitlab.com/ci/variables/predefined_variables/)
- [ingress-nginx: rate limiting annotations](https://kubernetes.github.io/ingress-nginx/user-guide/nginx-configuration/annotations/#rate-limiting)
