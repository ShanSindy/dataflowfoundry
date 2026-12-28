"""Accept a delivery only if its manifest and files agree, then keep an unchangeable copy."""

import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from dataflowfoundry.contracts import ENTITIES, SUPPORTED_VERSIONS

MAX_FILE_BYTES = 1_000_000_000
MAX_MANIFEST_BYTES = 1_000_000
# A business date, optionally with a suffix for a correction sent later for the same date.
_DELIVERY_ID = re.compile(r"(\d{4}-\d{2}-\d{2})(-[a-z0-9]{1,16})?")
_FILENAMES = {
    version: {entity.filename for entity in ENTITIES if entity.since <= version}
    for version in SUPPORTED_VERSIONS
}


class DeliveryError(Exception):
    def __init__(self, failure_class: str, detail: str) -> None:
        super().__init__(f"{failure_class}: {detail}")
        self.failure_class = failure_class
        self.detail = detail


@dataclass(frozen=True)
class SourceFile:
    name: str
    sha256: str
    bytes: int
    rows: int


@dataclass(frozen=True)
class Delivery:
    delivery_id: str
    business_date: date
    path: Path
    files: tuple[SourceFile, ...]

    @property
    def content_sha256(self) -> str:
        listing = "".join(
            f"{f.name}:{f.sha256}\n" for f in sorted(self.files, key=lambda f: f.name)
        )
        return hashlib.sha256(listing.encode()).hexdigest()


def parse_delivery_id(delivery_id: str) -> date:
    match = _DELIVERY_ID.fullmatch(delivery_id)
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            pass
    raise DeliveryError("invalid_source", "delivery name must be YYYY-MM-DD[-suffix]")


def sha256_of(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _manifest_files(manifest: object, delivery_id: str) -> tuple[SourceFile, ...]:
    def bad(detail: str) -> DeliveryError:
        return DeliveryError("manifest_error", detail)

    if not isinstance(manifest, dict) or manifest.get("delivery_id") != delivery_id:
        raise bad("manifest does not name this delivery")
    version = manifest.get("contract_version")
    if type(version) is not int or version not in SUPPORTED_VERSIONS:
        raise bad(f"contract version is not one of {', '.join(map(str, SUPPORTED_VERSIONS))}")
    try:
        files = tuple(
            SourceFile(str(f["name"]), str(f["sha256"]), int(f["bytes"]), int(f["rows"]))
            for f in manifest["files"]
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        raise bad("file list is malformed") from None
    names = [f.name for f in files]
    if not files or len(set(names)) != len(names):
        raise bad("file list is empty or has repeats")
    if not set(names) <= _FILENAMES[version]:
        raise bad(f"manifest names a file outside contract version {version}")
    return files


def read_delivery(inbox: Path, delivery_id: str, folder: Path | None = None) -> Delivery:
    """Verify a delivery folder. `folder` overrides the location (used for the raw copy)."""
    path = folder if folder is not None else inbox / delivery_id
    # Nothing by that name is not the same as a wrong folder. Only a plain name is looked up.
    if delivery_id == Path(delivery_id).name != ".." and not os.path.lexists(path):
        raise DeliveryError("not_found", f"no delivery folder {delivery_id}")
    business_date = parse_delivery_id(delivery_id)
    if path.is_symlink() or not path.is_dir():
        raise DeliveryError("invalid_source", f"{delivery_id} is a symbolic link or not a folder")
    manifest_path = path / "manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise DeliveryError("manifest_error", "manifest.json is missing")
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise DeliveryError("manifest_error", "manifest.json is larger than the limit")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError):  # not UTF-8, not JSON, or built to exhaust the parser
        raise DeliveryError("manifest_error", "manifest.json is not valid JSON") from None
    files = _manifest_files(manifest, delivery_id)
    unlisted = {p.name for p in path.iterdir()} - {f.name for f in files} - {"manifest.json"}
    if unlisted:
        raise DeliveryError("manifest_error", f"{len(unlisted)} file(s) not listed in the manifest")
    for item in files:
        source = path / item.name
        if source.is_symlink():
            raise DeliveryError("invalid_source", f"{item.name} is a symbolic link")
        if not source.is_file():
            raise DeliveryError("integrity_error", f"{item.name} is missing")
        size = source.stat().st_size
        if size > MAX_FILE_BYTES:
            raise DeliveryError("integrity_error", f"{item.name} is larger than the limit")
        if size != item.bytes or sha256_of(source) != item.sha256:
            raise DeliveryError("integrity_error", f"{item.name} does not match the manifest")
    return Delivery(delivery_id, business_date, path, files)


def store(delivery: Delivery, raw_root: Path) -> Path:
    """Copy into raw/<id>, read only. The folder appears complete or not at all."""
    target = raw_root / delivery.delivery_id
    if not target.exists():
        raw_root.mkdir(parents=True, exist_ok=True)
        building = raw_root / f".building-{delivery.delivery_id}-{uuid.uuid4().hex}"
        building.mkdir()
        try:
            for name in [f.name for f in delivery.files] + ["manifest.json"]:
                shutil.copyfile(delivery.path / name, building / name)
                os.chmod(building / name, 0o444)
            read_delivery(raw_root, delivery.delivery_id, folder=building)  # verify the copies
            try:
                building.rename(target)
            except OSError:
                if not target.exists():  # another process did not simply get there first
                    raise
        finally:
            if building.exists():
                shutil.rmtree(building)
    stored = read_delivery(raw_root, delivery.delivery_id)
    if stored.content_sha256 != delivery.content_sha256:
        raise DeliveryError(
            "conflict",
            f"{delivery.delivery_id} was already stored with different content; "
            "send corrections as a new delivery",
        )
    return target
