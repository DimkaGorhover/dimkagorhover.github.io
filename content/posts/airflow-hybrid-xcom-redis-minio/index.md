---
title: "Hybrid storage for Airflow XCom: database, Redis and MinIO by value size"
date: 2026-12-05
draft: false
description: >-
  ML teams passed datasets of about 1 GB between Airflow tasks through XCom,
  and every one of them landed in the Postgres metadata database. A custom
  XCom backend keeps tiny values in the database, small ones in Redis and
  large ones in MinIO, and stores only a short reference in the XCom table.
tags: ["airflow", "xcom", "redis", "minio", "python"]
images: ["social.png"]
---

**TL;DR:** Airflow kept every XCom value in Postgres, so 1 GB datasets from ML
pipelines ended up in the metadata database and in every backup of it. A
custom XCom backend now sends each value to the database, Redis or MinIO
depending on its size and leaves a 65-byte reference behind.

## Background

For five years I worked as a platform engineer on the data platform of a
large retail group. I built its Kubernetes clusters and the data stack on
top, delivered through Argo CD. Airflow 2 was the orchestrator for about
45 analytics teams, installed from a Helm chart I wrote and maintained, and
the Postgres database behind it was mine to keep alive and backed up.

## Issue

XCom is how one Airflow task hands a value to the next. With the default
backend, Airflow serializes the value into the `xcom` table of the metadata
database. The docs say XComs are "only designed for small amounts of data".

Our ML teams didn't use them that way. Their tasks returned whole datasets,
**about 1 GB per XCom**, and every DAG run added more of them to the
`xcom` table. The metadata database grew with data nobody needed after the
run finished, and **backing up Postgres became a nightmare**: every dump
carried those datasets along with the few megabytes of real Airflow state.

The usual advice is to write the data to object storage inside the task and
push only its path. That means changing the DAGs of every team that does it.
I wanted a fix in the platform that left their code alone, so in December
2023 I wrote a custom XCom backend.

## The design

Airflow lets you swap the class that stores XComs through the
`[core] xcom_backend` option. A backend subclasses `BaseXCom` and overrides
two methods: `serialize_value`, called when a task pushes a value, and
`deserialize_value`, called when a task pulls one.

Mine routes each value by its size after serialization:

| Tier | Size | Lifetime |
| --- | --- | --- |
| Metadata DB | under 256 B | the XCom row |
| Redis | 256 B to 5 MB | 2 hours, renewed on every read |
| MinIO | 4 MB to 256 GB | until a lifecycle rule removes it |

The diagram shows what happens on a push and what each store ends up
holding. When Redis or MinIO takes the value, the database row only holds
`xcom_common://<uuid>`.

![A pushed value is pickled, then one size check sends the pickled value to the metadata database if it is under 256 B, to Redis from 256 B to 5 MB, or to MinIO from 4 MB to 256 GB; after Redis or MinIO stores it, the metadata database gets an xcom_common://uuid reference instead](xcom-push.drawio.svg)

On a pull, the backend reads the row. If it starts with the prefix, it
strips the prefix and asks Redis first, then MinIO. Anything else is a value
that never left the database.

### Storage as a stack of wrappers

I wanted each concern in its own small class, so the storage is a stack of
wrappers around two plain stores. The backend only ever talks to the top of
the stack:

1. Serialization turns the value into bytes with pickle. It sits on top, so
   the size limits below see the pickled bytes, which is what each store
   ends up holding.
2. Fan-out offers the bytes to every tier and reports success if any tier
   took them. On a read it returns the first tier that has the key.
3. A size limit per tier rejects values outside that tier's window.
4. The Redis and MinIO stores do the I/O.

The windows overlap between 4 and 5 MB on purpose. A value in that range is
written to both tiers, read from Redis while its key lives, and from MinIO
after it expires.

The database row has to stay plain pickle. Every time Airflow loads an XCom
row through the ORM, it decodes it with `BaseXCom`'s own loader, not with
the backend's `deserialize_value`. `XCom.clear()`, which runs at the start
of every task attempt, loads rows that way. **That loader reads a pickled
row only when `enable_xcom_pickling` is `True`**, so the backend needs that
setting. The real file had optional zlib compression on top of pickle. Its
setting sat one level too high in our values file, so it was never switched
on, which was lucky: compressed rows make `XCom.clear()` fail with a
`UnicodeDecodeError`, so any task retry would have crashed.

Here is the backend, cut down to the routing logic. The real file also read
its settings from a small config server in the chart and sent statsd
metrics for every call; I left both out and inlined the config. It ran on
Airflow 2.10.5 with the Redis and Amazon providers.

```python
import pickle
import tempfile
from pathlib import Path
from uuid import uuid4

from airflow.models.xcom import BaseXCom
from airflow.providers.amazon.aws.hooks.s3 import S3Hook
from airflow.providers.redis.hooks.redis import RedisHook

KEYS_PREFIX = "xcom_common://"
REDIS_TTL = 2 * 3600


class Serde:
    def serialize(self, value) -> bytes:
        return pickle.dumps(value)

    def deserialize(self, value: bytes):
        return pickle.loads(value)


class RedisStorage:
    def __init__(self, conn_id):
        self._conn_id = conn_id

    def put(self, key, value) -> bool:
        conn = RedisHook(redis_conn_id=self._conn_id).get_conn()
        return conn.setex(name=key, time=REDIS_TTL, value=value)

    def get(self, key):
        conn = RedisHook(redis_conn_id=self._conn_id).get_conn()
        value = conn.get(name=key)
        if value:
            conn.expire(key, REDIS_TTL)  # sliding TTL: every read buys 2 more hours
        return value


class MinioStorage:
    def __init__(self, conn_id, bucket, prefix):
        self._conn_id, self._bucket, self._prefix = conn_id, bucket, prefix

    @property
    def _hook(self):
        return S3Hook(aws_conn_id=self._conn_id)

    def put(self, key, value) -> bool:
        result = self._hook.get_conn().put_object(
            Bucket=self._bucket, Key=f"{self._prefix}/{key}", Body=value,
            StorageClass="REDUCED_REDUNDANCY",
            Tagging="type=xcom",  # the lifecycle rule matches on this tag
        )
        return result is not None

    def get(self, key):
        path = f"{self._prefix}/{key}"
        if not self._hook.check_for_key(path, self._bucket):
            return None
        with tempfile.TemporaryDirectory() as tmp:
            self._hook.download_file(
                key=path, bucket_name=self._bucket, local_path=tmp,
                preserve_file_name=True, use_autogenerated_subdir=False,
            )
            return Path(tmp, key).read_bytes()


class SizeLimits:
    def __init__(self, storage, min_size, max_size):
        self._storage, self._min, self._max = storage, min_size, max_size

    def put(self, key, value) -> bool:
        if not self._min <= len(value) <= self._max:
            return False
        return self._storage.put(key, value)

    def get(self, key):
        return self._storage.get(key)


class FanOut:
    def __init__(self, *storages):
        self._storages = storages

    def put(self, key, value) -> bool:
        return any([s.put(key, value) for s in self._storages])  # list, not generator: write to all

    def get(self, key):
        for storage in self._storages:
            value = storage.get(key)
            if value:
                return value
        return None


SERDE = Serde()
STORAGE = FanOut(
    SizeLimits(RedisStorage("redis_default"), 256, 5 << 20),
    SizeLimits(MinioStorage("minio_default", "airflow-xcom", "xcom"), 4 << 20, 256 << 30),
)


class CustomXCom(BaseXCom):

    @staticmethod
    def serialize_value(value, **kwargs) -> bytes:
        data = SERDE.serialize(value)
        key = str(uuid4())
        if STORAGE.put(key, data):
            return SERDE.serialize(KEYS_PREFIX + key)
        return data

    @staticmethod
    def deserialize_value(result):
        if result.value is None:
            return None
        value = SERDE.deserialize(result.value)
        if isinstance(value, str) and value.startswith(KEYS_PREFIX):
            return SERDE.deserialize(STORAGE.get(value[len(KEYS_PREFIX):]))
        return value
```

The module goes on the `PYTHONPATH` of every Airflow component, and one
setting turns it on:

```ini
[core]
xcom_backend = xcom.custom_xcom.CustomXCom
```

To check it works, run a DAG that pushes a large value and look at the XCom
table. Offloaded values take 65 bytes, whatever their real size, and values
under 256 B show their own length. The expected output looks like this (the
task names are examples):

```bash
psql -c "SELECT task_id, length(value) FROM xcom ORDER BY timestamp DESC LIMIT 3;"
```

```text
   task_id    | length
--------------+--------
 train_model  |     65
 load_dataset |     65
 get_params   |     41
```

## Cleaning up

Moving values out of Postgres only helps if they also leave Redis and MinIO,
and the XCom rows themselves still pile up. Each part has its own cleanup.

For the database rows, an Airflow cluster policy in `airflow_local_settings.py`
adds a callback to every DAG when it is parsed. The callback deletes the
run's XCom rows when the run finishes, on success and on failure, and keeps
any callbacks the DAG author set:

```python
@provide_session
def _cleanup_xcom(context, session=None):
    session.query(XCom).filter(
        XCom.dag_id == context["dag"].dag_id,
        XCom.execution_date == context["dag_run"].execution_date,
    ).delete(synchronize_session="fetch")
    session.commit()


def dag_policy(dag):
    dag.on_success_callback = _with(dag.on_success_callback, _cleanup_xcom)
    dag.has_on_success_callback = True
    dag.on_failure_callback = _with(dag.on_failure_callback, _cleanup_xcom)
    dag.has_on_failure_callback = True
```

`_with` merges the callback into whatever the DAG already has: nothing, one
function or a list.

Redis needs nothing: keys expire on their own after two hours without a
read.

MinIO needs its own rule. The callback above is one bulk SQL `DELETE`, which
never loads the rows and never calls the backend, so **the objects stay in
the bucket**. Every object carries the tag `type=xcom`, and a bucket
lifecycle rule expires tagged objects:

```bash
mc ilm rule add --tags "type=xcom" --expire-days "<days>" myminio/airflow-xcom
```

{{< alert >}}
Since Airflow 2.9 there is a hook for this, `BaseXCom.purge()`. It is called
for each row when Airflow clears XComs, for example when a task is re-run.
My backend never implemented it. This version would delete the offloaded
value, but I never ran it, so treat it as **untested**:

```python
    @staticmethod
    def purge(xcom, session):
        ref = xcom.value  # already unpickled: BaseXCom deserializes rows on load
        if isinstance(ref, str) and ref.startswith(KEYS_PREFIX):
            STORAGE.delete(ref[len(KEYS_PREFIX):])  # needs delete() on every storage class
```

The bulk delete in the callback still skips it, so the lifecycle rule stays
either way.
{{< /alert >}}

## How to do it now

{{< alert >}}
I never ran this setup myself. This section comes from research I did with an
AI agent against the Airflow and provider docs, so check it against your own
versions before you rely on it.
{{< /alert >}}

Two months after I wrote this backend, the common.io provider shipped one
that does most of it. `XComObjectStorageBackend` arrived in
`apache-airflow-providers-common-io` 1.3.0 (February 2024). Values under a
byte threshold stay in the database, larger ones go to any fsspec storage
with optional compression, and the database keeps a reference:

```ini
[core]
xcom_backend = airflow.providers.common.io.xcom.backend.XComObjectStorageBackend

[common.io]
xcom_objectstorage_path = s3://minio_default@airflow-xcom/xcom
xcom_objectstorage_threshold = 4194304
xcom_objectstorage_compression = gzip
```

It has no Redis tier, so mid-size values either stay in Postgres or go to
object storage. The provider also supports the Airflow 3 Task SDK. On a new
setup I would start with it plus the same lifecycle rule, and only write a
custom backend if the extra tier mattered.

## What it does not do

- Values between 256 B and 4 MB live only in Redis. If no task reads one
  for two hours, **the key is gone**, and a downstream task that pulls it
  later fails while deserializing. Re-running a single task the next day
  hits exactly this.
- The value still lands on the worker in full. A pull downloads a MinIO
  object to a temporary file and then reads it into memory, so a 1 GB XCom
  needs that much free disk and more than that much RAM on the executor pod.
- A Redis outage also blocks MinIO values. A pull asks Redis first for every
  reference, and when Redis is down that call raises before MinIO is asked,
  so a 1 GB value sitting safely in MinIO can't be read either.
- Pickle handles any Python object, but unpickling runs code from whoever
  pushed the value. Airflow keeps `enable_xcom_pickling` off by default for
  that reason, and this backend needs it on.
- The cleanup callback is Airflow 2 code. It filters by `execution_date`,
  which Airflow 3 removed; filter by `run_id` there.
- The real file read its config over HTTP on every push and pull, one extra
  request per XCom call. Loading it once per process would fix that.
- The real file also overrode `delete()` with a different signature from
  `BaseXCom.delete()` and passed the stored reference instead of the key, so
  Airflow never deleted anything through it. `purge()` is the hook to
  implement.

## Conclusion

- XCom is fine for big values as long as the database only stores a
  reference and the executor has room for the value; the backend is one
  class and one config line.
- Keep the database row readable by `BaseXCom`: Airflow loads rows without
  your class when it clears XComs.
- Small wrappers (serialize, fan out, size limits, store) kept each tier a
  few lines, and changing a tier's limits was a config change.
- Plan the cleanup of every tier on day one: a TTL for Redis, a tagged
  lifecycle rule for object storage, and a callback for the rows.
- Today, start with the native `XComObjectStorageBackend` and only add a
  hot tier if you need one.

## Links

- [Airflow XComs and custom XCom backends](https://airflow.apache.org/docs/apache-airflow/2.10.5/core-concepts/xcoms.html)
- [Object storage XCom backend (common.io provider)](https://airflow.apache.org/docs/apache-airflow-providers-common-io/stable/xcom_backend.html)
- [Airflow cluster policies](https://airflow.apache.org/docs/apache-airflow/2.10.5/administration-and-deployment/cluster-policies.html)
- [MinIO `mc ilm rule add`](https://docs.min.io/enterprise/aistor-object-store/reference/cli/mc-ilm-rule/mc-ilm-rule-add/)
