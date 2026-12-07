"""Structure and syntax smoke tests for the arbiter.hub Ansible collection."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, Undefined

COLLECTION_ROOT = Path(__file__).resolve().parents[2] / "ansible_collections" / "arbiter" / "hub"


def test_collection_exists():
    assert COLLECTION_ROOT.is_dir()


def test_galaxy_yml_exists():
    galaxy = COLLECTION_ROOT / "galaxy.yml"
    assert galaxy.exists()
    metadata = yaml.safe_load(galaxy.read_text())
    assert metadata["namespace"] == "arbiter"
    assert metadata["name"] == "hub"
    assert metadata["version"] == "0.1.0"


def test_all_roles_have_main():
    for role_dir in (COLLECTION_ROOT / "roles").iterdir():
        if role_dir.is_dir():
            assert (role_dir / "tasks" / "main.yml").exists(), (
                f"Missing tasks/main.yml in {role_dir.name}"
            )


def test_playbooks_syntax():
    if not (COLLECTION_ROOT / "playbooks").is_dir():
        pytest.skip("playbooks directory missing")
    env = {
        **os.environ,
        "ANSIBLE_COLLECTIONS_PATH": str(COLLECTION_ROOT.parents[1]),
    }
    for playbook in (COLLECTION_ROOT / "playbooks").glob("*.yml"):
        result = subprocess.run(
            ["ansible-playbook", "--syntax-check", str(playbook)],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        assert result.returncode == 0, f"Syntax error in {playbook.name}: {result.stderr}"


def test_all_templates_render():
    for role_dir in (COLLECTION_ROOT / "roles").iterdir():
        template_dir = role_dir / "templates"
        if not template_dir.exists():
            continue
        env = Environment(loader=FileSystemLoader(str(template_dir)), undefined=Undefined)
        for template in template_dir.glob("*.j2"):
            env.get_template(template.name)  # raises on Jinja2 syntax error
