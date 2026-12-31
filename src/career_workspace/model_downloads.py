"""Integrity-pinned, resumable downloads and bounded runtime extraction."""
from __future__ import annotations

from concurrent.futures import CancelledError
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile
import zipfile

import httpx


class DownloadError(RuntimeError):
    pass


def digest_file(path: Path, cancelled=lambda: False) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            if cancelled():
                raise CancelledError()
            digest.update(chunk)
    return digest.hexdigest()


def verified_file(path: Path, asset: dict, cancelled=lambda: False) -> bool:
    return (path.is_file() and not path.is_symlink() and path.stat().st_size == asset["bytes"]
            and digest_file(path, cancelled) == asset["sha256"])


def _allowed_download(url: httpx.URL) -> bool:
    host = url.host or ""
    return url.scheme == "https" and url.port in {None, 443} and (
        host in {"huggingface.co", "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
        or host.endswith((".huggingface.co", ".hf.co", ".amazonaws.com", ".xethub.hf.co")))


def download_asset(asset: dict, directory: Path, *, cancelled=lambda: False,
                   progress=lambda current, total: None, client: httpx.Client | None = None) -> Path:
    """Keep an incomplete transfer; publish a file only after its full hash matches."""
    filename = asset["filename"]
    if Path(filename).name != filename or not re.fullmatch(r"[A-Za-z0-9_.-]+", filename):
        raise DownloadError("Invalid catalog filename.")
    directory.mkdir(parents=True, exist_ok=True)
    final = directory / filename
    partial = directory / (filename + ".part")
    if final.is_symlink() or partial.is_symlink():
        raise DownloadError("The download folder contains an unexpected symbolic link.")
    size = asset["bytes"]
    if verified_file(final, asset, cancelled):
        progress(size, size)
        return final
    if final.exists():
        final.unlink()
    if partial.exists() and partial.stat().st_size > size:
        partial.unlink()
    offset = partial.stat().st_size if partial.exists() else 0
    if client is None:
        with httpx.Client(timeout=httpx.Timeout(35, connect=15), trust_env=False) as connection:
            return download_asset(asset, directory, cancelled=cancelled, progress=progress, client=connection)
    if cancelled():
        raise CancelledError()
    if offset < size:
        url = httpx.URL(asset["url"])
        headers = {"Accept-Encoding": "identity", "User-Agent": "CareerWorkspace/LocalModelDownload"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        response = None
        try:
            for _ in range(8):
                if cancelled():
                    raise CancelledError()
                if not _allowed_download(url):
                    raise DownloadError("The model download redirected to an unsupported address.")
                response = client.send(client.build_request("GET", url, headers=headers), stream=True, follow_redirects=False)
                if response.is_redirect:
                    location = response.headers.get("Location")
                    response.close()
                    if not location:
                        raise DownloadError("The download service returned an incomplete redirect.")
                    url = url.join(location)
                    continue
                break
            else:
                raise DownloadError("The model download redirected too many times.")
            if response.status_code == 206:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                if not match or int(match[1]) != offset or int(match[3]) != size or int(match[2]) >= size:
                    raise DownloadError("The download server returned an unexpected byte range. Retry the transfer.")
            elif response.status_code == 200:
                offset = 0
            else:
                raise DownloadError(f"The download service returned HTTP {response.status_code}. Retry when it is available.")
            received = offset
            progress(received, size)
            with partial.open("ab" if offset else "wb") as stream:
                for chunk in response.iter_bytes(256 * 1024):
                    if cancelled():
                        raise CancelledError()
                    if received + len(chunk) > size:
                        raise DownloadError("The downloaded file exceeds the pinned size.")
                    stream.write(chunk)
                    received += len(chunk)
                    progress(received, size)
                stream.flush()
                os.fsync(stream.fileno())
        except httpx.HTTPError as exc:
            raise DownloadError("The download was interrupted. Retry to resume the saved transfer.") from exc
        finally:
            if response is not None:
                response.close()
    if not partial.exists() or partial.stat().st_size != size:
        raise DownloadError("The transfer is incomplete. Retry to resume the saved download.")
    if not verified_file(partial, asset, cancelled):
        partial.unlink(missing_ok=True)
        raise DownloadError("The downloaded file did not match the published SHA-256 digest. Retry to download a clean copy.")
    partial.replace(final)
    progress(size, size)
    return final


def _archive_path(name: str):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name or not path.parts:
        raise DownloadError("The runtime archive contains an unsafe path.")
    return path


def extract_runtime(archive: Path, destination: Path, cancelled=lambda: False) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    total = 0
    limit = 512 * 1024 ** 2
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as source:
            entries = source.infolist()
            if len(entries) > 2000:
                raise DownloadError("The runtime archive contains too many files.")
            for entry in entries:
                if cancelled():
                    raise CancelledError()
                _archive_path(entry.filename)
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise DownloadError("An unexpected symbolic link was found in the runtime ZIP.")
                total += entry.file_size
                if total > limit:
                    raise DownloadError("The expanded runtime exceeds the permitted size.")
                source.extract(entry, destination)
    else:
        with tarfile.open(archive, "r:gz") as source:
            members = source.getmembers()
            if len(members) > 2000:
                raise DownloadError("The runtime archive contains too many files.")
            for member in members:
                if cancelled():
                    raise CancelledError()
                _archive_path(member.name)
                total += member.size
                if total > limit:
                    raise DownloadError("The expanded runtime exceeds the permitted size.")
                source.extract(member, destination, filter="data")
    for path in destination.rglob("*"):
        if not path.resolve().is_relative_to(destination.resolve()):
            raise DownloadError("The runtime archive contains an unsafe link.")
