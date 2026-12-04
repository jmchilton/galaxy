"""Unit tests for Container classes."""

import io
import json
import os
import subprocess
import sys
import tarfile

import pytest

from galaxy.tool_util.deps.container_classes import (
    DockerContainer,
    SingularityContainer,
)
from galaxy.tool_util.deps.dependencies import (
    AppInfo,
    JobInfo,
    ToolInfo,
)
from galaxy.version import VERSION_MAJOR


def _build(container_class, container_id):
    return container_class(
        container_id=container_id,
        app_info=None,
        tool_info=None,
        destination_info={},
        job_info=None,
        container_description=None,
    )


def test_docker_identifier_is_never_a_path():
    container = _build(DockerContainer, "quay.io/biocontainers/bwa:0.7.17")
    assert container.image_identifier_is_path is False


def test_singularity_absolute_path_is_a_path():
    container = _build(SingularityContainer, "/cvmfs/singularity.galaxyproject.org/all/bwa:0.7.17")
    assert container.image_identifier_is_path is True


def test_singularity_docker_uri_is_not_a_path():
    container = _build(SingularityContainer, "docker://quay.io/biocontainers/bwa:0.7.17")
    assert container.image_identifier_is_path is False


def test_singularity_library_uri_is_not_a_path():
    container = _build(SingularityContainer, "library://sylabsed/examples/lolcow")
    assert container.image_identifier_is_path is False


@pytest.mark.parametrize("container_class", [DockerContainer, SingularityContainer])
@pytest.mark.parametrize("metadata", [False, True])
@pytest.mark.parametrize("has_storage", [False, True])
def test_pulsar_defaults_do_not_mount_galaxy_storage(container_class, metadata, has_storage):
    storage_paths = {"/storage/objects", "/storage/cache"} if has_storage else set()
    container = container_class(
        container_id="metadata-image",
        app_info=AppInfo(galaxy_root_dir="/galaxy", outputs_to_working_directory=True),
        tool_info=ToolInfo(tool_id="__SET_METADATA__" if metadata else "tool", profile=float(VERSION_MAJOR)),
        destination_info={},
        job_info=JobInfo(
            working_directory="/pulsar/staging/1",
            tool_directory=None,
            job_directory="/pulsar/staging/1",
            tmp_directory=None,
            home_directory=None,
            job_directory_type="pulsar",
            job_type="epilog" if metadata else "tool",
            output_paths=storage_paths,
        ),
        container_description=None,
    )
    volumes = container._expand_volume_str("$defaults").split(",")
    assert "/pulsar/staging/1:rw" in volumes
    assert "/galaxy:ro" not in volumes
    assert "$storage" not in volumes
    for path in storage_paths:
        assert f"{path}:rw" not in volumes
        assert f"{path}:ro" not in volumes


DEFAULT_ENV_PASS_THROUGH = ["GALAXY_SLOTS", "HOME", "_GALAXY_JOB_HOME_DIR", "_GALAXY_JOB_TMP_DIR"]


def _singularity_command(home_directory, destination_info=None):
    container = SingularityContainer(
        container_id="docker://busybox",
        app_info=AppInfo(galaxy_root_dir="/galaxy"),
        tool_info=ToolInfo(env_pass_through=DEFAULT_ENV_PASS_THROUGH, tool_id="tool", profile=float(VERSION_MAJOR)),
        destination_info=destination_info or {},
        job_info=JobInfo(
            working_directory="/jobs/1/working",
            tool_directory="/tools/tool",
            job_directory="/jobs/1",
            tmp_directory=None,
            home_directory=home_directory,
            job_directory_type="galaxy",
            output_paths=set(),
        ),
        container_description=None,
    )
    return container.containerize_command("true")


def test_singularity_without_job_home_does_not_mount_home():
    command = _singularity_command(home_directory=None)
    assert "--home" not in command


def test_singularity_uses_job_home_directory():
    command = _singularity_command(home_directory="$_GALAXY_JOB_HOME_DIR")
    assert '--home "$_GALAXY_JOB_HOME_DIR:$_GALAXY_JOB_HOME_DIR"' in command


@pytest.mark.parametrize("home_directory", [None, "$_GALAXY_JOB_HOME_DIR"])
def test_singularity_env_home_overrides_job_home(home_directory):
    command = _singularity_command(home_directory, destination_info={"singularity_env_HOME": "/srv/home"})
    assert '--home "/srv/home:/srv/home"' in command
    assert command.count("--home") == 1


PODMAN_IMAGES_JSON = """[
    {
        "Id": "f1e2d3",
        "Names": [
            "quay.io/biocontainers/samtools:1.21--h50ea8bc_0"
        ]
    }
]"""


def test_docker_cache_from_file_finds_loaded_image_with_podman(tmp_path):
    cached_image_file = tmp_path / "samtools.tar"
    with tarfile.open(cached_image_file, "w") as tar:
        repositories = json.dumps({"quay.io/biocontainers/samtools": {"1.21--h50ea8bc_0": "f1e2d3"}}).encode()
        info = tarfile.TarInfo("repositories")
        info.size = len(repositories)
        tar.addfile(info, io.BytesIO(repositories))
    (tmp_path / "images.json").write_text(PODMAN_IMAGES_JSON)
    fake_docker = tmp_path / "podman"
    fake_docker.write_text("""#!/bin/sh
case "$*" in
  "images --no-trunc --format {{.Repository}} {{.Tag}} {{.ID}}")
    printf 'localhost/other latest abc\\nquay.io/biocontainers/samtools 1.21--h50ea8bc_0 f1e2d3\\n' ;;
  *) cat IMAGES_JSON ;;
esac
""".replace("IMAGES_JSON", str(tmp_path / "images.json")))
    fake_docker.chmod(0o755)
    container = _build(DockerContainer, "quay.io/biocontainers/samtools:1.21--h50ea8bc_0")
    script = container._DockerContainer__cache_from_file_command(
        str(cached_image_file), {"docker_cmd": str(fake_docker)}
    )
    env = dict(os.environ, PATH=f"{os.path.dirname(sys.executable)}{os.pathsep}{os.environ['PATH']}")
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
    assert result.returncode == 0, result.stderr
    assert "Loading image" not in result.stdout
