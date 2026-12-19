"""Operator-only Docker base selection and local, digest-qualified inspection."""

import hashlib
import ipaddress
import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .registry import RegistryError

BASE = {"python": "python:3.12-slim", "npm": "node:22-alpine"}
DIGEST = r"sha256:[0-9a-f]{64}"
_HOST = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_PART = r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*"
_REFERENCE = re.compile(
    rf"(?P<host>{_HOST}(?:\.{_HOST})+)(?::(?P<port>[1-9][0-9]{{0,4}}))?"
    rf"(?P<path>(?:/{_PART})+)@{DIGEST}"
)


def mappings(table):
    if table is None:
        return None
    if not table:
        raise RegistryError(
            "Add a required base to [docker.base_images] or omit the table"
        )
    result = {}
    for key, target in table.items():
        short = key.removeprefix("docker.io/library/")
        if short not in BASE.values() or short in result:
            raise RegistryError(
                "Use each Factory base once in [docker.base_images]: "
                + ", ".join(BASE.values())
            )
        match = _REFERENCE.fullmatch(target)
        if (
            not match
            or int(match["port"] or 443) > 65535
            or len(target.split("@")[0]) > 255
        ):
            raise RegistryError(
                f"Map {short} to registry.domain/repository@sha256: followed by 64 lowercase hex digits"
            )
        if re.fullmatch(r"[0-9.]+", match["host"]):
            try:
                ipaddress.IPv4Address(match["host"])
            except ValueError:
                raise RegistryError(f"Invalid registry address for {short}") from None
        result[short] = target
    return result


def resolve(kind, mapping):
    name = BASE[kind]
    if mapping is not None:
        if name not in mapping:
            raise RegistryError(
                f"Add {name} to the operator [docker.base_images] table"
            )
        return mapping[name]
    return name


def platform():
    try:
        value = subprocess.check_output(
            ["docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).strip()
        if re.fullmatch(r"linux/[a-z0-9_]+", value):
            return value
    except (OSError, subprocess.SubprocessError):
        pass
    raise RegistryError("Check the active Linux Docker engine and its platform")


def inspect_image(ref, *, selected=None):
    args = ["docker", "image", "inspect"]
    if selected:
        args += ["--platform", selected]
    return json.loads(
        subprocess.check_output(
            [*args, ref],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    )[0]


@dataclass(frozen=True)
class Base:
    name: str
    reference: str = field(repr=False)
    evidence: dict | None = None
    layers: tuple = field(default=(), repr=False)


def inspect_base(kind, ref, expected=None):
    name = BASE[kind]
    try:
        info = inspect_image(ref)
        pins = info.get("RepoDigests")
        if not isinstance(pins, list) or not pins:
            raise RegistryError(f"Missing RepoDigests for {name}. Preload by digest")
        if ref == name:
            prefix = name.split(":")[0]
            for pin in pins:
                if re.fullmatch(rf"(?:docker\.io/library/)?{prefix}@{DIGEST}", pin):
                    return Base(name, pin)
            raise RegistryError(f"Preload {name} with its repository digest")
        # Docker shortens official docker.io/library digests in RepoDigests.
        short = ref.removeprefix("docker.io/library/")
        if ref not in pins and ("/" in short or short not in pins):
            raise RegistryError(
                f"Repository or digest mismatch for {name}. Preload the approved pin"
            )
        expected = expected or platform()
        digest = ref.split("@")[1]
        descriptor = info.get("Descriptor")
        evidence = dict(
            logical=name, digest=digest, platform=expected, approval=approval(ref)
        )
        # Classic Docker exposes the config ID and RepoDigests, but no descriptor.
        # Containerd may expose an index ID here and a different manifest per platform.
        if descriptor:
            if descriptor["digest"] != digest:
                raise RegistryError(
                    f"Descriptor mismatch for {name}. Check the approved pin"
                )
            media = descriptor["mediaType"]
            if media in (
                "application/vnd.oci.image.index.v1+json",
                "application/vnd.docker.distribution.manifest.list.v2+json",
            ):
                try:
                    info = inspect_image(ref, selected=expected)
                except subprocess.SubprocessError:
                    raise RegistryError(
                        f"Cannot inspect {name} for {expected}. Check the local platform and Docker --platform support"
                    ) from None
                descriptor = info["Descriptor"]
                evidence["index"] = digest
            if descriptor["mediaType"] not in (
                "application/vnd.oci.image.manifest.v1+json",
                "application/vnd.docker.distribution.manifest.v2+json",
            ) or not re.fullmatch(DIGEST, descriptor["digest"]):
                raise RegistryError(f"Cannot verify the platform manifest for {name}")
            evidence["manifest"] = descriptor["digest"]
            selected = descriptor.get("platform")
            if selected and f"{selected['os']}/{selected['architecture']}" != expected:
                raise RegistryError(
                    f"Wrong manifest platform for {name}. Preload {expected}"
                )
        if f"{info['Os']}/{info['Architecture']}" != expected:
            raise RegistryError(f"Wrong platform for {name}. Preload {expected}")
        evidence["image_id"] = info["Id"]
        if not re.fullmatch(DIGEST, evidence["image_id"]):
            raise RegistryError(f"Invalid Docker image ID for {name}")
        layers = info["RootFS"]["Layers"]
        if not layers or not isinstance(layers, list):
            raise RegistryError(f"Missing base layers for {name}. Preload by digest")
        return Base(name, ref, evidence, tuple(layers))
    except (
        OSError,
        subprocess.SubprocessError,
        KeyError,
        IndexError,
        TypeError,
        json.JSONDecodeError,
        AttributeError,
    ):
        action = "the approved digest for " if ref != name else ""
        raise RegistryError(
            f"Missing trusted base image. Preload {action}{name}"
        ) from None


def state_dir(repo):
    state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    folder = state / "software-factory" / "base-images"
    if not state.is_absolute() or folder.resolve().is_relative_to(repo):
        raise RegistryError("Keep private image state outside the project")
    return folder


def receipt_path(repo, identity):
    if not re.fullmatch(DIGEST, identity):
        raise RegistryError("Invalid prepared image ID")
    return state_dir(repo) / (identity[7:] + ".json")


def approval(ref):
    return hashlib.sha256(ref.encode()).hexdigest()
