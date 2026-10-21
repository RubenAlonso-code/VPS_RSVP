"""S3-compatible object storage adapter (package F1-03, ADR 0006).

Speaks the S3 API with sync boto3, against Garage locally (ADR 0006) and equally against MinIO or AWS
S3: nothing here is provider-specific. Every port is synchronous (ADR 0011); introducing an async
client would be a second execution model for no concurrency the endpoints have.

The adapter is the only module in the application that knows boto3 exists. It is imported inside the
constructor rather than at module scope so that compositions without a configured storage endpoint —
unit tests, offline development — never need the dependency to be installed.

boto3 failures (network, credentials, permissions) propagate as `ClientError`. Mapping them into safe,
recoverable states is the caller's and the job layer's business (plan F1-03 exit criteria); this module
neither swallows nor rewrites them, except where S3 itself defines an idempotent outcome.

Presigned URLs are bearer capabilities (plan risk note): short caller-supplied lifetimes, and never
written to a log by this module.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from app.domain.uploads import CommittedPart, StoredObjectInfo

# boto3's own retry limit inside a single API call. Bounded retries with the standard (adaptive-ish)
# mode are the client-side counterpart of the job retries F1-04 will own.
_MAX_ATTEMPTS = 3

# delete_objects accepts at most 1000 keys per call.
_DELETE_BATCH = 1000


class S3ObjectStorage:
    """`ObjectStorage` port over a synchronous boto3 S3 client."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        region: str,
        access_key: str,
        secret_key: str,
        force_path_style: bool,
    ) -> None:
        # Deferred import: compositions without a configured endpoint never touch boto3.
        import boto3
        from botocore.config import Config

        self._client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url or None,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                # Garage serves a single bucket behind a path-style endpoint; virtual-hosted addressing
                # cannot resolve it. "auto" is what a real S3 endpoint gets.
                s3={"addressing_style": "path" if force_path_style else "auto"},
                retries={"max_attempts": _MAX_ATTEMPTS, "mode": "standard"},
            ),
        )

    # ------------------------------------------------------------------ multipart

    def create_multipart_upload(self, *, bucket: str, key: str, content_type: str) -> str:
        response = self._client.create_multipart_upload(Bucket=bucket, Key=key, ContentType=content_type)
        return str(response["UploadId"])

    def presign_part_put(
        self, *, bucket: str, key: str, part_number: int, storage_upload_id: str, ttl_seconds: int
    ) -> str:
        return str(
            self._client.generate_presigned_url(
                ClientMethod="upload_part",
                Params={
                    "Bucket": bucket,
                    "Key": key,
                    "UploadId": storage_upload_id,
                    "PartNumber": part_number,
                },
                ExpiresIn=ttl_seconds,
            )
        )

    def upload_part(self, *, bucket: str, key: str, part_number: int, storage_upload_id: str, data: bytes) -> str:
        response = self._client.upload_part(
            Bucket=bucket,
            Key=key,
            UploadId=storage_upload_id,
            PartNumber=part_number,
            Body=data,
        )
        return str(response["ETag"])

    def complete_multipart_upload(
        self,
        *,
        bucket: str,
        key: str,
        storage_upload_id: str,
        parts: Sequence[CommittedPart],
    ) -> None:
        self._client.complete_multipart_upload(
            Bucket=bucket,
            Key=key,
            UploadId=storage_upload_id,
            MultipartUpload={"Parts": [{"ETag": part.etag, "PartNumber": part.part_number} for part in parts]},
        )

    def abort_multipart_upload(self, *, bucket: str, key: str, storage_upload_id: str) -> None:
        from botocore.exceptions import ClientError

        try:
            self._client.abort_multipart_upload(Bucket=bucket, Key=key, UploadId=storage_upload_id)
        except ClientError as error:
            # An upload that never existed, or one already completed or aborted, has the same desired
            # end state: no live multipart upload. S3 calls that NoSuchUpload; cleanup treats it as done.
            if error.response.get("Error", {}).get("Code") not in ("NoSuchUpload", "NotFound", "404"):
                raise

    # ------------------------------------------------------------------ objects

    def head_object(self, *, bucket: str, key: str) -> StoredObjectInfo | None:
        from botocore.exceptions import ClientError

        try:
            response = self._client.head_object(Bucket=bucket, Key=key)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return StoredObjectInfo(
            size_bytes=int(response["ContentLength"]),
            content_type=response.get("ContentType"),
            etag=response.get("ETag"),
        )

    def stream_object(self, *, bucket: str, key: str, chunk_size: int) -> Iterator[bytes]:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        response = self._client.get_object(Bucket=bucket, Key=key)
        body = response["Body"]
        try:
            while chunk := body.read(chunk_size):
                yield chunk
        finally:
            # Release the connection promptly: a caller that stops early (quota rejection) must not
            # hold a pooled socket for the rest of the object.
            body.close()

    def delete_object(self, *, bucket: str, key: str) -> None:
        # S3 delete is idempotent by definition: deleting an absent key succeeds.
        self._client.delete_object(Bucket=bucket, Key=key)

    def delete_prefix(self, *, bucket: str, prefix: str) -> int:
        deleted = 0
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            keys = [str(contents["Key"]) for contents in page.get("Contents", [])]
            if not keys:
                continue
            for start in range(0, len(keys), _DELETE_BATCH):
                batch = keys[start : start + _DELETE_BATCH]
                response = self._client.delete_objects(
                    Bucket=bucket,
                    Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
                )
                deleted += len(batch) - len(response.get("Errors", []))
        return deleted

    def list_keys(self, *, bucket: str, prefix: str) -> Iterator[str]:
        # list_objects_v2 returns keys in ascending UTF-8 binary order, which matches the port's
        # contract; pagination keeps memory flat on a large bucket.
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            for contents in page.get("Contents", []):
                yield str(contents["Key"])
