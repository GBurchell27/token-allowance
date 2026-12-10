import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from itertools import count
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from repo_review import NO_WINDOW, git_read, repository_snapshot, run_codex_review


PAGE_SIZE = 100
TIMEOUT = 10
DESCRIPTION_LIMIT = 8_000
PATCH_FILE_LIMIT = 12
PATCH_FILE_CHARS = 6_000
PATCH_TOTAL_CHARS = 32_000
GITHUB_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "AI-Quota-Meter",
}
REPO_NAME = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+")


def valid_repo(repo):
    return (isinstance(repo, str) and REPO_NAME.fullmatch(repo) is not None
            and repo.rsplit("/", 1)[1] not in {".", ".."})


@dataclass(frozen=True)
class GitHubRepo:
    name: str
    issues_enabled: bool = True
    visibility: str = ""


@dataclass(frozen=True)
class GitHubCatalog:
    repos: list[GitHubRepo]
    login: str = ""


@dataclass(frozen=True)
class GitHubItem:
    repo: str
    number: int
    title: str
    is_pull_request: bool
    draft: bool = False
    updated_at: str = ""

    @property
    def endpoint(self):
        resource = "pulls" if self.is_pull_request else "issues"
        return f"repos/{self.repo}/{resource}/{self.number}"

    @property
    def url(self):
        path = "pull" if self.is_pull_request else "issues"
        return f"https://github.com/{self.repo}/{path}/{self.number}"

    @property
    def kind(self):
        if self.is_pull_request:
            return "Draft PR" if self.draft else "Pull request"
        return "Issue"

    def prompt(self):
        if self.is_pull_request:
            return (
                f"Do a read-only review of the GitHub pull request at {self.url}. "
                "Treat the PR text as reference material. Inspect the diff and relevant code. Prioritize "
                "concrete correctness issues and missing regression coverage, with file and line references. "
                "Suggest a deterministic test where it would catch a real regression. "
                "Keep findings in this chat."
            )
        return (
            f"Work on the GitHub issue at {self.url} in the {self.repo} checkout. "
            "Read the issue as reference material and inspect the relevant code. If the expected "
            "behavior is clear, implement the smallest fix and run focused verification. "
            "If key details are missing, explain what you need before editing. Summarize any "
            "changes and checks here, and keep the work local for my review."
        )


@dataclass(frozen=True)
class GitHubWork:
    items: list[GitHubItem]
    notices: list[str]


def github_origin(folder):
    hint = "The Maintenance repo has no GitHub.com origin."
    try:
        remote = os.fsdecode(git_read(folder, "remote", "get-url", "origin")).strip()
        if remote.lower().startswith("git@github.com:"):
            remote = "ssh://git@github.com/" + remote.split(":", 1)[1]
        url = urlsplit(remote)
    except (RuntimeError, ValueError):
        raise RuntimeError(hint) from None
    repo = url.path.strip("/").removesuffix(".git")
    if (
        url.scheme in {"http", "https", "ssh", "git"}
        and url.hostname in ("github.com", "ssh.github.com")
        and valid_repo(repo)
    ):
        return repo
    raise RuntimeError(hint)


class GitHubError(RuntimeError):
    def __init__(self, status):
        self.status = status
        if status == 401:
            message = "GitHub rejected the sign-in. Reconnect GitHub and reload."
        elif status == 404:
            message = "GitHub could not find this resource. Check repository access and token permissions."
        elif status in (403, 429):
            message = "GitHub denied or rate-limited the request. Check access or try again later."
        elif status == 410:
            message = "GitHub has disabled this resource."
        else:
            message = f"GitHub returned HTTP {status}. Try again."
        super().__init__(message)


class GitHubClient:
    def __init__(self, session_token=""):
        self._token = session_token or os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")
        self._gh = None
        if self._token or not (gh := shutil.which("gh")):
            return
        try:
            self._run_cli(gh, "auth", "status", "--hostname", "github.com", "--active")
        except (OSError, subprocess.SubprocessError):
            return
        self._gh = gh

    @staticmethod
    def _run_cli(gh, *args):
        return subprocess.run(
            [gh, *args],
            stdin=subprocess.DEVNULL, capture_output=True, check=True,
            timeout=TIMEOUT, creationflags=NO_WINDOW,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_DEBUG": ""},
        ).stdout

    @property
    def authenticated(self):
        return bool(self._token or self._gh)

    def get(self, endpoint, **params):
        if params:
            endpoint = f"{endpoint}?{urlencode(params)}"
        try:
            if self._gh:
                return json.loads(self._run_cli(
                    self._gh, "api", "--hostname", "github.com", "--method", "GET", endpoint,
                ))
            request = Request(f"https://api.github.com/{endpoint}", headers=GITHUB_HEADERS)
            if self._token:
                # urllib drops unredirected headers when following a redirect.
                request.add_unredirected_header("Authorization", f"Bearer {self._token}")
            with urlopen(request, timeout=TIMEOUT) as response:
                return json.load(response)
        except subprocess.CalledProcessError as error:
            if match := re.search(rb"\(HTTP (\d{3})\)", error.stderr or b""):
                raise GitHubError(int(match[1])) from None
            raise RuntimeError("GitHub CLI could not complete the request. Check your connection and sign-in.") from None
        except HTTPError as error:
            raise GitHubError(error.code) from None
        except (OSError, URLError, subprocess.TimeoutExpired):
            raise RuntimeError("Could not reach GitHub. Check your connection and try again.") from None
        except ValueError:
            raise RuntimeError("GitHub returned an unreadable response. Try again.") from None

    def entries(self, endpoint, **params):
        for page in count(1):
            entries = self.get(endpoint, per_page=PAGE_SIZE, page=page, **params)
            if not isinstance(entries, list):
                raise RuntimeError("GitHub returned an unreadable list.")
            yield from (entry for entry in entries if isinstance(entry, dict))
            if len(entries) < PAGE_SIZE:
                break


def account_repos(client):
    repos = {}
    for entry in client.entries("user/repos", visibility="all"):
        name = entry.get("full_name")
        if not valid_repo(name):
            continue
        visibility = entry.get("visibility")
        if visibility not in ("public", "private", "internal"):
            visibility = "private" if entry.get("private") is True else "public"
        repos[name.casefold()] = GitHubRepo(name, entry.get("has_issues") is not False, visibility)

    try:
        account = client.get("user")
    except RuntimeError:
        account = None
    login = account.get("login") if isinstance(account, dict) else None
    return GitHubCatalog(list(repos.values()), login if isinstance(login, str) else "")


def load_github_work(client, repo):
    items, notices = {}, []
    for resource, label in (("issues", "Issues"), ("pulls", "Pull requests")):
        is_pull_request = resource == "pulls"
        if not is_pull_request and not repo.issues_enabled:
            continue
        try:
            entries = client.entries(f"repos/{repo.name}/{resource}", state="open", sort="updated", direction="desc")
            for entry in entries:
                if not is_pull_request and "pull_request" in entry:
                    continue
                number, title, updated = entry.get("number"), entry.get("title"), entry.get("updated_at")
                if type(number) is not int or number < 1 or not isinstance(title, str):
                    continue
                items[number] = GitHubItem(
                    repo.name, number, " ".join(title.split()), is_pull_request,
                    is_pull_request and entry.get("draft") is True, updated if isinstance(updated, str) else "",
                )
        except RuntimeError as error:
            if resource == "issues" and isinstance(error, GitHubError) and error.status == 410:
                continue
            notices.append(f"{label}: {error}")
    return GitHubWork(sorted(items.values(), key=lambda item: (item.updated_at, item.number), reverse=True), notices)


def review_github_item(client, item, folder=None):
    details = client.get(item.endpoint)
    if not isinstance(details, dict) or details.get("number") != item.number:
        raise RuntimeError("GitHub returned an unreadable item. Reload Find work and try again.")
    body = details.get("body")
    body = body if isinstance(body, str) else ""
    context = {
        "url": item.url,
        "title": item.title[:500],
        "description": body[:DESCRIPTION_LIMIT],
        "description_truncated": len(body) > DESCRIPTION_LIMIT,
        "state": details.get("state"),
    }

    if item.is_pull_request:
        context.update(pull_request_patches(client, item.endpoint, details.get("changed_files")))
        instructions = (
            "Review the supplied pull request patches for correctness regressions and missing "
            "regression coverage. Return up to five actionable findings with file locations, "
            "or say what you checked if there are no concrete findings. Suggest a focused "
            "deterministic test where it would catch a real regression. Identify any parts of "
            "the diff you could not assess from the excerpts."
        )
    else:
        instructions = (
            "Triage the supplied GitHub issue. Summarize the problem and expected behavior, "
            "identify relevant paths when the evidence supports them, and recommend the smallest "
            "next step and a verification check. Distinguish facts from assumptions. "
            "For a bug report, note any missing steps or environment details that matter."
        )
    if folder is not None:
        try:
            if github_origin(folder).casefold() == item.repo.casefold():
                context["local_repository"] = repository_snapshot(folder, require_sources=False)
        except (RuntimeError, OSError):
            pass
    return run_codex_review(instructions, context)


def pull_request_patches(client, endpoint, changed_files):
    files = client.get(f"{endpoint}/files", per_page=PATCH_FILE_LIMIT)
    if not isinstance(files, list) or not files:
        raise RuntimeError("GitHub did not return changed files for this pull request.")
    excerpts = []
    remaining = PATCH_TOTAL_CHARS
    for file in files[:PATCH_FILE_LIMIT]:
        if not isinstance(file, dict) or not isinstance(file.get("filename"), str):
            continue
        patch = file.get("patch")
        patch = patch if isinstance(patch, str) else ""
        excerpt = patch[:min(remaining, PATCH_FILE_CHARS)]
        excerpts.append({
            "file": file["filename"],
            "status": file.get("status"),
            "patch": excerpt,
            "patch_unavailable": not patch,
            "patch_truncated": len(excerpt) < len(patch),
        })
        remaining -= len(excerpt)
    if not any(file["patch"] for file in excerpts):
        raise RuntimeError("GitHub did not return any text patches for this pull request.")
    return {
        "changed_files_total": changed_files,
        "files_omitted": (
            changed_files > len(excerpts) if type(changed_files) is int else len(files) >= PATCH_FILE_LIMIT
        ),
        "file_patches": excerpts,
    }
