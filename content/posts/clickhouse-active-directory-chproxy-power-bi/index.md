---
title: "ClickHouse on Kubernetes with Active Directory roles, chproxy and Power BI"
date: 2026-12-02
draft: false
description: >-
  A two-replica ClickHouse on bare-metal RAID 10 served Power BI DirectQuery
  over a MinIO data lake. Active Directory groups mapped to ClickHouse roles
  through native LDAP, chproxy cached and passed logins through, and a small
  Helm hook job created the roles. This post covers the setup, the lessons,
  and how to drop the job.
tags: ["clickhouse", "active-directory", "ldap", "chproxy", "power-bi", "kubernetes", "helm"]
images: ["social.png"]
---

**TL;DR:** Our analysts needed Power BI DirectQuery over data lake tables, and
each team could only see its own data. I ran ClickHouse as one shard with two
replicas on local RAID 10 disks. Its built-in LDAP support mapped Active
Directory groups to roles, chproxy passed each person's login through, and a
Helm hook job created the roles. Since ClickHouse 23.5, `users.xml` can define
those roles itself, which replaces most of the job.

## Background

In my last role I led the on-prem data platform of a large retail group:
Spark, Kyuubi, Airflow, dbt and ClickHouse on a 40-node bare-metal RKE2
cluster, all deployed with Argo CD, for about 45 analytics teams. Lake data
lived in MinIO as Delta Lake tables, and logins and group membership came from
Active Directory, split across two domains.

## Issue

Power BI reports needed live queries over lake data. Power BI's DirectQuery
mode sends a SQL query each time someone opens or filters a report, so the
engine behind it has to answer in seconds. Spark through Kyuubi is built for
batch jobs. ClickHouse has a Power BI connector that supports
DirectQuery, and it can read Delta Lake tables in MinIO as external tables,
so I put it in front of the lake.

The diagram shows where ClickHouse sat in the data flow. dbt models on Kyuubi
and Spark applications run by the Spark Operator wrote Delta Lake tables to
MinIO. ClickHouse read those tables, and Power BI queried ClickHouse.

{{< seecode src="diagrams/clickhouse-analytics-flow.html" title="dbt on Kyuubi and Spark apps write Delta Lake tables to MinIO; ClickHouse reads them as external tables, and Power BI queries ClickHouse with DirectQuery" ratio="16/9" >}}

Access was the harder part. **30 of those teams** used ClickHouse, each owned their own data, and the
rule was that a person sees a team's data only if they are in that team's AD
group. I wanted no user accounts kept in ClickHouse and no script syncing AD
users into it.

## The setup

The diagram shows the cluster and the services it talks to. All traffic,
from analysts with Power BI Desktop and from the on-prem Power BI gateway,
goes through the nginx ingress to chproxy, and chproxy sends it to either
replica. Each replica reads MinIO, coordinates replication through ZooKeeper,
and checks logins against Active Directory.

{{< seecode src="diagrams/clickhouse-cluster.html" title="Analysts and the Power BI gateway go through the nginx ingress and chproxy to two ClickHouse replicas; each replica reads MinIO, coordinates through ZooKeeper and checks logins against Active Directory" ratio="4/3" >}}

The same cluster also stored MinIO audit events, written by Vector; I
described that pipeline in
[Analyzing MinIO audit events with Vector, ClickHouse and Prometheus]({{< ref "posts/minio-audit-events-clickhouse-prometheus" >}}).

Prod ran ClickHouse 24.9.2 from Bitnami chart 6.2.29, and chproxy 1.30.0. Dev
ran 25.3.3, for a reason given in [Lessons](#lessons).

### Deployment: a Bitnami chart, not an operator

I wrapped the Bitnami ClickHouse chart in a chart of my own that added
chproxy, the role job and backups, and Argo CD deployed it. Early on I used
the Altinity operator. Its `ClickHouseInstallation` resource was almost as
long as the Bitnami values for the same cluster, so for one shard it did not
save any work. I dropped it and kept the chart.

These are the prod values that set the shape of the cluster:

```yaml
clickhouse:
  shards: 1
  replicaCount: 2
  zookeeper: {enabled: true}
  persistence: {storageClass: local-path}
  nodeAffinityPreset: {type: hard, key: example.com/node-group, values: [clickhouse]}
  resources:
    requests: {cpu: "8", memory: 64Gi}
    limits: {cpu: "32", memory: 128Gi}
```

The real file also has probes, ingress, timeouts and logging, which I left
out. The hard node affinity keeps the pods on the two nodes with the
`clickhouse` label. The chart's default pod anti-affinity is `soft`, a
preference, so it spreads the replicas over both nodes but does not guarantee
it. Set `podAntiAffinityPreset: hard` if you need the guarantee. ZooKeeper
coordinates replication because it is the chart's default, and with two
replicas I saw no reason to switch to ClickHouse Keeper.

### Storage: RAID 10 on local HDDs

Each node has a hardware RAID 10 array of HDDs, and pods get it through the
Rancher local-path provisioner, a directory on the node. The ClickHouse
[usage recommendations](https://clickhouse.com/docs/operations/tips) say to
use RAID 10 for HDDs when the budget allows, and to **always use replication
on top of RAID**. RAID 10 survives a failed disk, and the second replica
survives a failed node.

I did not use Longhorn, which we also ran. ClickHouse already copies every
part to the other replica, so a replicated network volume would store each
part four to six times (Longhorn keeps two or three copies of each volume)
and put network hops on every merge.

### chproxy: one wildcard user and a cache

chproxy sits in front of both replicas. It has a single wildcard user, so it
never needs to know who the users are:

```yaml
users:
  - name: "*"
    is_wildcarded: true
    to_user: "*"
    to_cluster: default
    cache: default
caches:
  - name: default
    mode: redis
    expire: 30s
    max_payload_size: 100Mb
    shared_with_all_users: false
    redis: {addresses: ["valkey.my-namespace.svc:6379"]}
```

With `is_wildcarded`, chproxy
[forwards the login and password unchanged](https://www.chproxy.org/configuration/users/)
and lets ClickHouse check them. ClickHouse then checks them against AD, so
every query in `system.query_log` carries the person's own name.

The cache lives in Valkey, so more chproxy replicas would share it. With
`shared_with_all_users: false`, which has been the
[default since chproxy 1.20](https://www.chproxy.org/configuration/caching/),
cached results are kept per user, and one team never gets another team's
result from the cache. The 30-second expiry keeps results fresh while
identical queries arriving close together hit the cache.

The on-prem Power BI gateway takes the same path. It opens dozens of parallel
ODBC connections from one IP, so a per-IP connection limit on the ingress has
to clear its peak, or nginx answers with a 503 that tells Power BI users
nothing.

### Access: AD groups become ClickHouse roles

ClickHouse can [authenticate users against LDAP](https://clickhouse.com/docs/operations/external-authenticators/ldap)
and map their groups to roles. Each AD domain gets an `ldap_servers` entry
and a `user_directories` entry:

```xml
<ldap_servers>
  <corp>
    <host>corp.example.local</host>
    <port>636</port>
    <enable_tls>yes</enable_tls>
    <bind_dn>CORP\{user_name}</bind_dn>
    <verification_cooldown>300</verification_cooldown>
    <user_dn_detection>
      <base_dn>DC=corp,DC=example,DC=local</base_dn>
      <search_filter>(&amp;(objectClass=user)(sAMAccountName={user_name}))</search_filter>
    </user_dn_detection>
  </corp>
</ldap_servers>
<user_directories>
  <users_xml><path>users.xml</path></users_xml>
  <ldap>
    <server>corp</server>
    <role_mapping>
      <base_dn>OU=Teams,OU=Groups,DC=corp,DC=example,DC=local</base_dn>
      <scope>subtree</scope>
      <search_filter>(&amp;(objectClass=group)(member={user_dn}))</search_filter>
      <attribute>extensionAttribute6</attribute>
    </role_mapping>
  </ldap>
</user_directories>
```

The second domain, `BRANCH`, repeats both blocks. The lines that matter:

- `bind_dn` signs in as the user, so ClickHouse needs no service account
  password for AD.
- `verification_cooldown: 300` reuses a successful bind for five minutes. The
  default is 0, which means an AD bind for every new connection.
- `role_mapping` finds the user's groups under the teams OU and reads the
  role name from each group's `extensionAttribute6` attribute. The AD team
  kept their own group naming convention, and we only had to agree on one
  attribute.
- `users_xml` comes first, so the local admin user from `users.xml` is found
  without asking AD.

ClickHouse does not create the mapped roles. A user whose groups point to
roles that do not exist can log in but cannot do anything. So the roles have
to exist first, and that is the only custom piece left.

### The role job

Each team's roles are one line in the chart values, in the form
`role:database:grants[:admin]`:

```yaml
rbac:
  entries:
    - "team_admin:*:ALL:admin"
    - "team_sales:sales:ALL"
    - "team_sales:sales_minio:ALL"
```

Each team gets two databases: one for ClickHouse tables, and a `_minio` one
for external tables over the lake. A Python job reads the list and runs SQL
`ON CLUSTER`. For `team_sales` on `sales` it runs:

```sql
CREATE ROLE IF NOT EXISTS team_sales ON CLUSTER default;
CREATE DATABASE IF NOT EXISTS sales ON CLUSTER default;
GRANT ON CLUSTER default ALL ON sales.* TO team_sales;
GRANT ON CLUSTER default SOURCES ON *.* TO team_sales;
CREATE ROW POLICY OR REPLACE team_sales_query_log_sales ON CLUSTER default
  ON system.query_log FOR SELECT USING has(databases, 'sales') TO team_sales;
GRANT ON CLUSTER default SELECT ON system.query_log TO team_sales;
```

`SOURCES` lets a team create tables with the S3 and Delta Lake engines. The
row policy lets a team read `system.query_log` for its own databases only, so
people can debug their own slow queries without seeing anyone else's.
`databases` is an array, so the filter has to be `has()`. My job used
`databases IN ['sales']`, which matches only queries that touched `sales` and
nothing else, so it hid a team's joins with its `_minio` database. With
`has()`, a query that joins two teams' databases shows up for both teams. The job
is a Helm `post-install,post-upgrade` hook, which
[Argo CD runs as a PostSync hook](https://argo-cd.readthedocs.io/en/stable/user-guide/helm/#helm-hooks)
after each sync.

Onboarding a team took two steps: the AD team creates the group with
`extensionAttribute6: team_x`, and I add two lines to the values.

To check it, log in through chproxy with an AD account and ask for your roles:

```bash
curl -s -u 'jdoe:password' 'https://clickhouse-chproxy.example.local/?query=SHOW+CURRENT+ROLES'
```

```text
team_sales	0	1
```

The columns are the role, whether it has the admin option, and whether it is
a default role.

## How to do it now: roles in users.xml

Since [ClickHouse 23.5](https://github.com/ClickHouse/ClickHouse/pull/50278),
`users.xml` can define roles with their grants. That fits Helm and Argo CD
better than a job: the chart renders the same values list into a config file,
Argo CD syncs it like any other config, and nothing runs SQL.

```xml
<clickhouse>
  <roles>
    <team_sales>
      <grants>
        <query>GRANT ALL ON sales.*</query>
        <query>GRANT ALL ON sales_minio.*</query>
        <query>GRANT SOURCES ON *.*</query>
        <query>GRANT SELECT ON system.query_log</query>
      </grants>
    </team_sales>
  </roles>
</clickhouse>
```

The roles are in the [users settings docs](https://clickhouse.com/docs/operations/settings/settings-users).
It also fixes a gap in the job: the job never revokes anything, so a line
removed from the values leaves its grant in place. With roles in a config
file, the file is the whole state.

{{< alert >}}
I have not run this in a cluster. Two parts of the job have no place in
`users.xml`: `CREATE DATABASE`, and the row policies on `system.query_log`.
Do not grant `SELECT ON system.query_log` without the policies: the role would
then read the query text of every team. The job creates one policy per team
database, so they still need SQL. Databases can come from the team's own
migrations or dbt.
{{< /alert >}}

Other teams solve the same problem with the
[clickhousedbops Terraform provider](https://github.com/ClickHouse/terraform-provider-clickhousedbops),
which manages roles and grants on self-hosted ClickHouse. It is a good fit if
you already run Terraform. For a Helm and Argo CD shop it is one more tool and
one more state file. Altinity also describes
[keeping SQL-created users and roles in ZooKeeper](https://kb.altinity.com/altinity-kb-setup-and-maintenance/users_in_keeper/),
so they replicate without `ON CLUSTER`.

## dbt on ClickHouse

Several teams ran dbt transformations on ClickHouse with the dbt-clickhouse
adapter. It did not catch on. Most dbt work stayed on the data lake, through
Spark and Kyuubi, where the source data already lived, and ClickHouse stayed
the serving layer for Power BI.

## Lessons

- ClickHouse 24.9.2 crashed with SIGSEGV on some queries over Delta Lake
  external tables. Prod disabled the `query_plan_optimize_primary_key`
  optimization as a workaround. It cost nothing for external tables, which
  have no primary key, but the setting covers every query in the profile,
  MergeTree tables included, so it was meant to last only until the upgrade. Dev ran 25.3.3, the LTS release with the fix, so that prod could
  move after dev had run it for a while.
- **A backup disk is a startup dependency.** With an S3 backup disk in the
  config, a replica failed to start while MinIO was unstable. I turned the
  backups off until MinIO was stable.
- chproxy's `/ping` needed a login in this setup, so its HTTP liveness and
  readiness probes stayed off.
- Power BI keeps queries and connections open for a long time, so I raised
  the HTTP send and receive timeouts to 30 minutes and the ingress timeouts to
  an hour.
- A slow domain controller slows every login. ClickHouse waits on AD for each
  bind that is not cached, and
  [an unreachable AD can stall logins](https://github.com/ClickHouse/ClickHouse/issues/73474).
  Keep `verification_cooldown` on and a local admin in `users.xml`. The local
  admin helps when AD is slow, but per that issue a hung AD can still block
  it: binds that wait 60 seconds each fill every connection slot until they
  time out.

## What it does not do

- The role filter matches direct members only. A user in a nested group gets
  no role unless you use AD's in-chain filter,
  `(member:1.2.840.113556.1.4.1941:={user_dn})`.
- Roles map at login. A user removed from a group keeps the role until the
  cached role mapping expires and they log in again.
- chproxy treats everyone who matches the wildcard
  [as one user](https://www.chproxy.org/configuration/users/) for its limits,
  so per-user limits belong in ClickHouse settings profiles and quotas, not
  in chproxy.

## Conclusion

- ClickHouse's built-in LDAP support maps AD groups to roles with no user
  sync. Read the role name from a group attribute, not the group name.
- A wildcard chproxy user keeps each person's AD login all the way to
  ClickHouse, so audits and per-user caching still work.
- On bare metal, local RAID 10 plus ClickHouse replication covered both disk
  and node failures, with no network storage.
- The roles still have to exist, and since 23.5 a `<roles>` section in
  `users.xml` can create them without a job.

## Links

- [ClickHouse: LDAP external authenticator](https://clickhouse.com/docs/operations/external-authenticators/ldap)
- [ClickHouse: users and roles settings](https://clickhouse.com/docs/operations/settings/settings-users)
- [ClickHouse: mapping Windows AD groups to roles](https://clickhouse.com/docs/knowledgebase/windows_active_directory_to_ch_roles)
- [ClickHouse: usage recommendations (RAID)](https://clickhouse.com/docs/operations/tips)
- [chproxy: wildcarded users](https://www.chproxy.org/use-cases/wildcarded/)
- [chproxy: caching](https://www.chproxy.org/configuration/caching/)
- [Argo CD: Helm hooks](https://argo-cd.readthedocs.io/en/stable/user-guide/helm/#helm-hooks)
- [Altinity: integrating ClickHouse with LDAP](https://altinity.com/blog/integrating-clickhouse-with-ldap-part-two)
