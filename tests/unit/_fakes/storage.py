"""Stateful in-memory fake for the portal ``derive-storage-access`` endpoint.

Wired at the ``httpx`` boundary via ``respx`` so ``bridge.derive_storage_access``
and the streaming upload in ``storage.stream_source_to_presigned_put`` run
unmodified. Mirrors the portal contract consumed by the five Media Storage
tools (``list_buckets`` / ``create_bucket`` / ``list_objects`` /
``get_download_url`` / ``download_url_to_bucket``). ``exists`` HEADs an
exact key (``{exists: true|false}``; missing bucket is ``bucket_not_found``).

Three respx surfaces are registered together:

* POST ``portal_storage_derive_url`` — the op dispatcher (JSON in / JSON out).
* GET/PUT ``https://<PRESIGNED_HOST>/...`` — the presigned S3 gateway. PUT
  records the uploaded object into bucket state so a later ``list_objects`` /
  ``get_download_url`` sees it (the ``download_url_to_bucket`` round-trip).
* GET ``https://<INGEST_HOST>/...`` — the public source a ``download_url_to_bucket``
  pull fetches from.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import respx

# Must end in ``.qencode.com`` and be HTTPS so it survives
# ``ssrf.assert_safe_storage_endpoint`` (the presigned PUT target check).
PRESIGNED_HOST = "eval-storage.qencode.com"
# A generic public host the ``download_url_to_bucket`` pull fetches from; passes
# ``ssrf.assert_safe_source_url`` (public http(s), not loopback/private).
INGEST_HOST = "cdn.example.com"
_INGEST_BYTES = b"eval-media-payload-bytes"


@dataclass
class _PendingError:
    http_status: int
    code: str
    detail: str


@dataclass
class RecordedStorageCall:
    op: str
    params: dict[str, Any]


@dataclass
class FakeStorage:
    """Minimal simulator of the portal storage broker + presigned S3 gateway."""

    buckets: dict[str, dict[str, Any]] = field(default_factory=dict)
    objects: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    calls: list[RecordedStorageCall] = field(default_factory=list)
    _pending_errors: dict[str, _PendingError] = field(default_factory=dict)

    # -- state helpers ------------------------------------------------------
    def reset(self) -> None:
        self.buckets.clear()
        self.objects.clear()
        self.calls.clear()
        self._pending_errors.clear()

    def add_bucket(
        self,
        name: str,
        *,
        region: str = "us-west",
        public: bool = False,
        created_at: str | None = None,
    ) -> None:
        self.buckets[name] = {
            "region": region,
            "public": public,
            "created_at": created_at or _now_iso(),
        }
        self.objects.setdefault(name, {})

    def add_object(
        self,
        bucket: str,
        key: str,
        *,
        size: int = 1024,
        content: str | None = None,
    ) -> None:
        """Seed an object. ``content`` makes the presigned GET serve real bytes.

        Without ``content`` the gateway answers with filler of the declared
        ``size`` — enough for "does the download URL work" flows. A result file
        read back through ``fetch_job_result`` needs the actual text, so those
        cases pass ``content`` and the size follows from it.
        """
        self.objects.setdefault(bucket, {})[key] = {
            "size": len(content.encode()) if content is not None else int(size),
            "last_modified": _now_iso(),
            "content": content,
        }

    def queue_error(self, op: str, *, code: str, detail: str, http_status: int = 400) -> None:
        """Next request for ``op`` returns this portal error envelope."""
        self._pending_errors[op] = _PendingError(http_status, code, detail)

    # -- respx wiring -------------------------------------------------------
    def register_respx(self, router: respx.MockRouter, storage_url: str) -> None:
        router.post(storage_url).mock(side_effect=self._derive_handler)
        presigned = re.compile(rf"^https://{re.escape(PRESIGNED_HOST)}/.*")
        router.put(url=presigned).mock(side_effect=self._presigned_put_handler)
        router.get(url=presigned).mock(side_effect=self._presigned_get_handler)
        router.get(url=re.compile(rf"^https://{re.escape(INGEST_HOST)}/.*")).mock(
            side_effect=self._ingest_source_handler
        )

    def _derive_handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode() or "{}")
        op = str(body.get("op", ""))
        params = {k: v for k, v in body.items() if k not in ("op", "user_sub", "project_id")}
        status, payload = self.handle(op, params)
        return httpx.Response(status, json=payload)

    def _presigned_put_handler(self, request: httpx.Request) -> httpx.Response:
        bucket, key = _split_presigned_path(request.url.path)
        if bucket and key:
            size = len(request.content or b"")
            self.objects.setdefault(bucket, {})[key] = {
                "size": size,
                "last_modified": _now_iso(),
            }
        return httpx.Response(200, headers={"ETag": '"fake-etag"'})

    def _presigned_get_handler(self, request: httpx.Request) -> httpx.Response:
        bucket, key = _split_presigned_path(request.url.path)
        stored = self.objects.get(bucket or "", {}).get(key or "")
        if stored and stored.get("content") is not None:
            content_type = (
                "application/json" if (key or "").endswith(".json") else "text/plain"
            )
            return httpx.Response(
                200, text=str(stored["content"]), headers={"content-type": content_type}
            )
        size = int(stored["size"]) if stored else len(_INGEST_BYTES)
        return httpx.Response(200, content=b"x" * size)

    def _ingest_source_handler(self, _request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_INGEST_BYTES)

    # -- op dispatch --------------------------------------------------------
    def handle(self, op: str, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.calls.append(RecordedStorageCall(op=op, params=dict(params)))
        if pending := self._pending_errors.pop(op, None):
            return pending.http_status, {"detail": pending.detail, "code": pending.code}

        if op == "list_buckets":
            return 200, {"buckets": self._list_buckets()}
        if op == "create_bucket":
            return self._create_bucket(params)
        if op == "list_objects":
            return self._list_objects(params)
        if op == "get_object":
            return self._get_object(params)
        if op == "put_object":
            return self._put_object(params)
        if op == "exists":
            return self._exists(params)
        return 400, {"detail": f"unknown op {op!r}", "code": "invalid_op"}

    def _destination_prefix(self, region: str, name: str) -> str:
        return f"s3://{region}.s3-qa.qencode.com/{name}"

    def _cdn_origin(self, region: str, name: str) -> str:
        return f"https://{name}.media-storage.{region}.qencode.com"

    def _list_buckets(self) -> list[dict[str, Any]]:
        result = []
        for name, m in sorted(self.buckets.items()):
            entry = {
                "name": name,
                "region": m["region"],
                "created_at": m["created_at"],
                "public": m["public"],
                "destination_prefix": self._destination_prefix(m["region"], name),
            }
            if m["public"]:
                entry["cdn_origin"] = self._cdn_origin(m["region"], name)
            result.append(entry)
        return result

    def _create_bucket(self, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        name = str(params.get("name", ""))
        region = str(params.get("region", "us-west"))
        if name in self.buckets:
            existing = self.buckets[name]
            out = {
                "bucket": name,
                "region": existing["region"],
                "status": "exists",
                "destination_prefix": self._destination_prefix(existing["region"], name),
            }
            if existing["public"]:
                out["cdn_origin"] = self._cdn_origin(existing["region"], name)
            return 200, out
        self.add_bucket(name, region=region)
        out = {
            "bucket": name,
            "region": region,
            "status": "created",
            "destination_prefix": self._destination_prefix(region, name),
        }
        if self.buckets[name]["public"]:
            out["cdn_origin"] = self._cdn_origin(region, name)
        return 200, out

    def _list_objects(self, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bucket = str(params.get("bucket", ""))
        if bucket not in self.buckets:
            return 404, {"detail": "bucket not found", "code": "bucket_not_found"}
        meta = self.buckets[bucket]
        region = meta["region"]
        public = bool(meta["public"])
        prefix = str(params.get("prefix") or "")
        dest_prefix = self._destination_prefix(region, bucket)
        cdn_origin = self._cdn_origin(region, bucket) if public else None
        objs = []
        for key, obj in sorted(self.objects.get(bucket, {}).items()):
            if not key.startswith(prefix):
                continue
            entry = {
                "key": key,
                "size": obj["size"],
                "last_modified": obj["last_modified"],
                "destination_url": f"{dest_prefix}/{key}",
            }
            if cdn_origin is not None:
                entry["cdn_url"] = f"{cdn_origin}/{key}"
            objs.append(entry)
        return 200, {
            "objects": objs,
            "is_truncated": False,
            "region": region,
            "public": public,
        }

    def _get_object(self, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bucket = str(params.get("bucket", ""))
        key = str(params.get("key", ""))
        if bucket not in self.buckets:
            return 404, {"detail": "bucket not found", "code": "bucket_not_found"}
        meta = self.buckets[bucket]
        if meta["public"]:
            return 200, {
                "url": f"https://{PRESIGNED_HOST}/{bucket}/{key}",
                "method": "GET",
                "expires_at": None,
            }
        expires = int(params.get("expires", 600))
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        return 200, {
            "url": f"https://{PRESIGNED_HOST}/{bucket}/{key}?X-Amz-Signature=fake-get",
            "method": "GET",
            "expires_at": expires_at,
        }

    def _put_object(self, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bucket = str(params.get("bucket", ""))
        key = str(params.get("key", ""))
        if bucket not in self.buckets:
            return 404, {"detail": "bucket not found", "code": "bucket_not_found"}
        return 200, {
            "url": f"https://{PRESIGNED_HOST}/{bucket}/{key}?X-Amz-Signature=fake-put",
            "method": "PUT",
            "expires_at": None,
        }

    def _exists(self, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        bucket = str(params.get("bucket", ""))
        key = str(params.get("key", ""))
        if bucket not in self.buckets:
            return 404, {"detail": "bucket not found", "code": "bucket_not_found"}
        stored = self.objects.get(bucket, {})
        return 200, {"exists": bool(key) and key in stored}


def _split_presigned_path(path: str) -> tuple[str | None, str | None]:
    parts = path.lstrip("/").split("/", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None, None
    return parts[0], parts[1]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
