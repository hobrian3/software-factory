"""Synthetic local Docker metadata. No registry or daemon required."""

import json
import subprocess

import pytest

from software_factory import base_images as images
from software_factory import dependencies as deps
from software_factory.registry import RegistryError

NAME = images.BASE["python"]
PIN = "sha256:" + "1" * 64
CHILD = "sha256:" + "2" * 64
ID = "sha256:" + "3" * 64
REF = "approved.example:5443/group/library/python@" + PIN
PLATFORM = "linux/arm64"


@pytest.mark.parametrize(
    "table",
    [
        {},
        {"python:latest": REF},
        {NAME: REF, "docker.io/library/" + NAME: REF},
        *[
            {NAME: bad}
            for bad in (
                "https://" + REF,
                "user:pass@" + REF,
                "python@" + PIN,
                REF[:-1],
                "approved.example/base:tag",
                REF.replace("group", "*"),
                REF.replace("group", "${name}"),
                REF.replace("group", ".."),
                REF.replace("group", ""),
                REF.replace("5443", "65536"),
                REF.replace("approved.example", "300.0.0.1"),
                REF + "\nRUN echo BAD",
            )
        ],
    ],
)
def test_strict_table(table):
    with pytest.raises(RegistryError) as exc:
        images.mappings(table)
    assert "approved.example" not in str(exc.value)


@pytest.fixture
def local(monkeypatch):
    info = dict(
        RepoDigests=["other.example/python@" + PIN, REF],
        Id=ID,
        Os="linux",
        Architecture="arm64",
        RootFS={"Layers": [ID]},
    )
    monkeypatch.setattr(images, "platform", lambda: PLATFORM)

    def inspect(ref):
        assert ref == REF
        return info

    monkeypatch.setattr(images, "inspect_image", inspect)
    return info


@pytest.mark.parametrize(
    "pins",
    [
        None,
        [],
        REF,
        [REF.replace("approved", "other")],
        [REF.replace("/group", "/foreign")],
        [REF.replace(PIN, CHILD)],
    ],
)
def test_repository_and_digest_must_both_match(local, pins):
    local.update(RepoDigests=pins, RepoTags=[NAME])
    with pytest.raises(RegistryError, match="RepoDigests|mismatch"):
        images.inspect_base("python", REF)


def test_index_and_manifest(local, monkeypatch):
    mapping = images.mappings({"docker.io/library/" + NAME: REF})
    assert (
        images.inspect_base("python", images.resolve("python", mapping)).evidence[
            "image_id"
        ]
        == ID
    )
    manifest = "application/vnd.oci.image.manifest.v1+json"
    local["Descriptor"] = dict(digest=PIN, mediaType=manifest)
    assert (
        images.inspect_base("python", images.resolve("python", mapping)).evidence[
            "manifest"
        ]
        == PIN
    )
    local["Descriptor"]["digest"] = CHILD
    with pytest.raises(RegistryError, match="Descriptor"):
        images.inspect_base("python", images.resolve("python", mapping))

    def inspect(ref, *, selected=None):
        assert ref == REF
        if not selected:
            return dict(
                local,
                Descriptor=dict(
                    digest=PIN, mediaType="application/vnd.oci.image.index.v1+json"
                ),
            )
        assert selected == PLATFORM
        return local

    monkeypatch.setattr(images, "inspect_image", inspect)
    evidence = images.inspect_base("python", images.resolve("python", mapping)).evidence
    assert (evidence["index"], evidence["manifest"], evidence["image_id"]) == (
        PIN,
        CHILD,
        ID,
    )
    local["Architecture"] = "amd64"
    with pytest.raises(RegistryError, match="platform"):
        images.inspect_base("python", images.resolve("python", mapping))


@pytest.mark.parametrize(
    "failure,reason",
    [
        (b"x509: unknown CA", "TLS"),
        (b"denied", "authorization"),
        (b"failed to resolve", "builder access"),
    ],
)
def test_builder_failure_is_private(local, monkeypatch, tmp_path, failure, reason):
    def run(args, **kw):
        assert "--pull=false" in args and "--network=none" in args
        assert args[args.index("-t") + 1] == "factory-deps:local"
        assert kw["input"] == f"FROM {REF}\nRUN true\n".encode()
        return subprocess.CompletedProcess(args, 1, failure + b" " + REF.encode())

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(RegistryError, match=reason) as exc:
        deps.build(
            tmp_path,
            images.inspect_base("python", REF),
            "RUN true\n",
            {},
            image="factory-deps:local",
        )
    assert REF not in str(exc.value)


def test_offline_evidence_and_rotation(local, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    root = tmp_path / "project"
    profile = tmp_path / "profile"
    base = images.inspect_base("python", REF)
    files = {"requirements.lock": b"locked"}
    label = "python:mapped:" + deps.fingerprint(files, base.evidence)
    prepared = "sha256:" + "4" * 64
    final = dict(local, Id=prepared, Config={"Labels": {deps.LABEL: label}})

    def inspect(ref):
        assert ref == prepared
        return final

    monkeypatch.setattr(images, "inspect_image", inspect)

    def verify(**kwargs):
        return deps.metadata(prepared, "python", files, root=root, **kwargs)

    record = images.receipt_path(root, prepared)
    record.parent.mkdir(parents=True)
    record.write_text(
        json.dumps(dict(profile=str(profile), base=base.evidence, image_id=prepared))
    )
    assert verify(base=base) == verify()
    profile.write_text(f'[docker.base_images]\n"{NAME}"="{REF.replace(PIN, CHILD)}"')
    with pytest.raises(RegistryError, match="pin changed"):
        verify()
    assert verify(replay=True)["base"] == base.evidence
    profile.unlink()
    monkeypatch.setattr(images, "platform", lambda: "linux/amd64")
    with pytest.raises(RegistryError, match="platform"):
        verify()
    record.unlink()
    with pytest.raises(RegistryError, match="evidence"):
        verify(replay=True)
