"""asf-console hosts check: what keeps each machine from taking workers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from asf_hub.dispatch import subprocess_runner
from asf_hub.store import HubError

from . import ConsoleError
from .hosts import Config, HostConfig, git_remote_clash
from .local import LocalHost
from .remote import RemoteHost

GIT_TIMEOUT = 20


def run(config: Config, versions: dict[str, str]) -> dict[str, list[str]]:
    """The problems of every machine by its name; an empty list means ready."""
    def ask(host: HostConfig) -> list[str]:
        remote = RemoteHost(host)
        try:
            found = remote.doctor()
        except HubError as exc:
            return [str(exc)]
        finally:
            remote.close()
        old = [f"{part} {remote.versions.get(part)} there, {version} here: update the plugins"
               for part, version in versions.items() if remote.versions.get(part) != version]
        return old + found

    remotes = {}
    for project, repo in config.local.projects.items():
        code, out, _ = subprocess_runner(["git", "-C", str(repo), "remote"], None, None, GIT_TIMEOUT)
        remotes[project] = out.split() if code == 0 else []
    here = replace(config.local, projects={project: repo for project, repo in config.local.projects.items()
                                           if config.home in config.machines_of(project)})
    found = {config.home: LocalHost(here).doctor() + git_remote_clash(config, remotes) + [
        f"placement.{project}: no such project" for project in config.strangers]}
    with ThreadPoolExecutor(8) as pool:
        found.update(zip((host.name for host in config.others), pool.map(ask, config.others)))
    return found


def clone(config: Config, machine: str, project: str, url: str) -> dict:
    """Clones the project on another machine of hosts.json."""
    host = next((h for h in config.others if h.name == machine), None)
    if host is None:
        raise ConsoleError(f'no other machine "{machine}": hosts.json has {", ".join(h.name for h in config.others)}')
    if machine not in config.machines_of(project):
        raise ConsoleError(f"{project} may not run on {machine}: asf-console projects place {project} "
                           f"{' '.join((*config.machines_of(project), machine))}")
    remote = RemoteHost(host)
    try:
        return remote.clone(project=project, url=url)
    except HubError as exc:
        raise ConsoleError(f"{machine}: {exc}") from exc
    finally:
        remote.close()
