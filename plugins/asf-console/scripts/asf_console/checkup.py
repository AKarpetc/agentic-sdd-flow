"""asf-console hosts check: what keeps each machine from taking workers."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from asf_hub.dispatch import subprocess_runner
from asf_hub.store import HubError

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
    found = {config.home: LocalHost(config.local).doctor() + git_remote_clash(config, remotes)}
    with ThreadPoolExecutor(8) as pool:
        found.update(zip((host.name for host in config.others), pool.map(ask, config.others)))
    return found
