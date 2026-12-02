"""MediaStore adapter for local Range-streamed files and S3/R2/Railway Bucket presigned URLs."""
from __future__ import annotations

import mimetypes
from pathlib import Path
import re
import secrets


SAFE_KEY_RE = re.compile(r"^[a-zA-Z0-9._/-]{1,200}$")


def classify_file_kind(mime_type, filename=""):
    mime = (mime_type or "").lower()
    ext = Path(filename or "").suffix.lower()
    if mime.startswith("video/") or ext in {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}:
        return "video"
    if mime.startswith("audio/") or ext in {".mp3", ".wav", ".m4a", ".ogg", ".aac", ".flac"}:
        return "audio"
    if mime.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}:
        return "image"
    if mime in {"application/pdf", "text/plain", "text/markdown"} or ext in {".pdf", ".txt", ".md", ".doc", ".docx", ".srt", ".vtt"}:
        return "document"
    return "other"


def guess_mime(filename, supplied=""):
    if supplied and supplied != "application/octet-stream":
        return supplied.split(";", 1)[0].strip().lower()
    guessed, _ = mimetypes.guess_type(filename or "")
    return guessed or "application/octet-stream"


def parse_range_header(header_value, total_size):
    """Parse a single byte range header `bytes=start-end`. Returns (start, end) or None."""
    if not header_value or total_size <= 0:
        return None
    val = header_value.strip()
    if not val.startswith("bytes="):
        return None
    spec = val[6:].split(",", 1)[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if start_s == "":
            length = int(end_s)
            if length <= 0:
                return None
            start = max(0, total_size - length)
            end = total_size - 1
        else:
            start = int(start_s)
            end = int(end_s) if end_s else total_size - 1
    except ValueError:
        return None
    if start < 0 or start >= total_size or end < start:
        return None
    return start, min(end, total_size - 1)


class MediaStore:
    """Unified media adapter supporting LocalStore (dev/demo) and S3/R2/Railway Bucket (live)."""

    def __init__(self, settings):
        self.s = settings
        self.root = Path(settings.studio_media_dir).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.s3_bucket = settings.studio_s3_bucket
        self.s3_endpoint = settings.studio_s3_endpoint
        self.s3_region = settings.studio_s3_region or "auto"
        self.s3_access_key = settings.studio_s3_access_key
        self.s3_secret_key = settings.studio_s3_secret_key
        self._s3_client = None

    @property
    def backend(self):
        return "s3" if self.s3_ready else "local"

    @property
    def s3_ready(self):
        return bool(self.s3_bucket and self.s3_access_key and self.s3_secret_key)

    def _s3(self):
        if self._s3_client is None:
            import boto3
            kwargs = {
                "region_name": self.s3_region,
                "aws_access_key_id": self.s3_access_key,
                "aws_secret_access_key": self.s3_secret_key,
            }
            if self.s3_endpoint:
                kwargs["endpoint_url"] = self.s3_endpoint
            self._s3_client = boto3.client("s3", **kwargs)
        return self._s3_client

    def new_key(self, original_name, prefix="media"):
        ext = re.sub(r"[^a-zA-Z0-9.]", "", Path(original_name or "").suffix.lower())[:12]
        return f"{prefix}/{secrets.token_hex(16)}{ext}"

    def local_path(self, key):
        if not key or not SAFE_KEY_RE.fullmatch(key) or ".." in key.split("/"):
            raise ValueError("Invalid media key.")
        path = (self.root / key).resolve()
        try:
            path.relative_to(self.root)
        except ValueError as exc:
            raise ValueError("Invalid media path.") from exc
        return path

    def write_local_bytes(self, key, data):
        path = self.local_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return len(data)

    def read_local_slice(self, key, start, length):
        path = self.local_path(key)
        with path.open("rb") as fh:
            fh.seek(start)
            return fh.read(length)

    def local_size(self, key):
        path = self.local_path(key)
        if not path.is_file():
            return None
        return path.stat().st_size

    def delete_object(self, backend, key):
        if not key:
            return
        if backend == "local":
            try:
                path = self.local_path(key)
                if path.is_file():
                    path.unlink()
            except Exception:
                pass
        elif backend == "s3" and self.s3_ready:
            try:
                self._s3().delete_object(Bucket=self.s3_bucket, Key=key)
            except Exception:
                pass

    def presign_upload(self, key, mime_type, expires=900):
        if not self.s3_ready:
            return None
        return self._s3().generate_presigned_url(
            "put_object",
            Params={"Bucket": self.s3_bucket, "Key": key, "ContentType": mime_type},
            ExpiresIn=expires,
        )

    def presign_download(self, key, filename="", expires=3600, attachment=False):
        if not self.s3_ready:
            return None
        params = {"Bucket": self.s3_bucket, "Key": key}
        if attachment and filename:
            safe_name = re.sub(r'[^a-zA-Z0-9._ -]', "_", filename)[:120]
            params["ResponseContentDisposition"] = f'attachment; filename="{safe_name}"'
        return self._s3().generate_presigned_url("get_object", Params=params, ExpiresIn=expires)
