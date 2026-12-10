import queue
import threading
import tkinter as tk
import webbrowser
from collections import Counter
from tkinter import ttk

from github_work import (
    GitHubClient, GitHubRepo, account_repos, github_origin, load_github_work, review_github_item,
)


class GitHubWorkDialog(tk.Toplevel):
    def __init__(self, meter):
        super().__init__(meter.root)
        self.meter = meter
        self.client = None
        self.repos = {}
        self.repo = None
        self.items = {}
        self.work_request = None
        self.pending_load = None
        self.connection_dialog = None
        self.title("Find work")
        self.transient(meter.root)
        self.minsize(720, 340)
        self.bind("<Escape>", lambda event: self.destroy())

        frame = ttk.Frame(self, padding=12)
        frame.pack(fill="both", expand=True)
        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 8))
        self.connection_status = ttk.Label(header, wraplength=480, justify="left")
        self.connection_status.pack(side="left", fill="x", expand=True)
        self.reload_button = ttk.Button(header, text="Reload", command=self.reload)
        self.reload_button.pack(side="right")
        self.connection_button = ttk.Button(header, text="Connect GitHub…", command=self.open_connection)
        self.connection_button.pack(side="right", padx=6)

        panes = ttk.Panedwindow(frame, orient="horizontal")
        panes.pack(fill="both", expand=True)
        sidebar = ttk.Frame(panes, padding=(0, 0, 8, 0))
        work = ttk.Frame(panes, padding=(8, 0, 0, 0))
        panes.add(sidebar, weight=1)
        panes.add(work, weight=2)

        ttk.Label(sidebar, text="Filter repositories").pack(anchor="w")
        self.search = tk.StringVar(self)
        ttk.Entry(sidebar, textvariable=self.search).pack(fill="x", pady=(3, 5))
        listing = ttk.Frame(sidebar)
        listing.pack(fill="both", expand=True)
        self.repo_list = ttk.Treeview(listing, show="tree", height=11, selectmode="browse")
        self.repo_list.column("#0", width=230, minwidth=120)
        self.add_scrolling_table(listing, self.repo_list)
        self.repo_list.bind("<<TreeviewSelect>>", self.select_repo)
        self.search.trace_add("write", self.render_repos)
        self.pin_button = ttk.Button(sidebar, text="Pin repo", state="disabled", command=self.toggle_pin)
        self.pin_button.pack(anchor="w", pady=(6, 0))

        self.repo_title = ttk.Label(work, text="Open issues and pull requests")
        self.repo_title.pack(anchor="w", pady=(0, 5))
        listing = ttk.Frame(work)
        listing.pack(fill="both", expand=True)
        self.work_list = ttk.Treeview(listing, columns=("type", "number", "title"), show="headings",
                                     height=12, selectmode="browse")
        for column, heading, width in (("type", "Type", 95), ("number", "#", 55), ("title", "Title", 340)):
            self.work_list.heading(column, text=heading)
            self.work_list.column(column, width=width, stretch=column == "title")
        self.add_scrolling_table(listing, self.work_list)
        self.work_list.bind("<<TreeviewSelect>>", self.update_actions)
        self.work_status = ttk.Label(work, wraplength=400, justify="left")
        self.work_status.pack(fill="x", pady=(6, 0))

        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=(8, 0))
        self.action_status = ttk.Label(frame)
        self.action_status.pack(fill="x", pady=(4, 0))
        meter.make_prompt_menu(controls, self.action_status).pack(side="left")
        self.run_button = ttk.Button(controls, text="Run with Codex", command=self.run_task)
        self.open_button = ttk.Button(controls, text="Open on GitHub", command=self.open_item)
        self.copy_button = ttk.Button(controls, text="Copy task prompt", command=self.copy_task)
        for button in (self.run_button, self.open_button, self.copy_button):
            button.pack(side="right", padx=(6, 0))
        self.reload()

    @staticmethod
    def add_scrolling_table(frame, table):
        scroll = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scroll.set)
        table.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def submit(self, fetch, done):
        results = queue.Queue()

        def worker():
            try:
                results.put((fetch(), None))
            except RuntimeError as error:
                results.put((None, str(error)))
            except (OSError, ValueError):
                results.put((None, "Could not load GitHub data. Try reloading."))

        def poll():
            if not self.winfo_exists():
                return
            try:
                result, error = results.get_nowait()
            except queue.Empty:
                self.meter.root.after(100, poll)
            else:
                done(result, error)

        threading.Thread(target=worker, daemon=True).start()
        self.meter.root.after(100, poll)

    def reload(self):
        previous = self.repo
        self.repo = None
        self.client = None
        self.repos.clear()
        self.render_repos()
        self.clear_work()
        self.repo_title.configure(text="Open issues and pull requests")
        self.work_status.configure(text="")
        self.connection_status.configure(text="Loading GitHub repositories…")
        self.reload_button.configure(state="disabled")
        self.connection_button.configure(state="disabled")
        session_token = self.meter.github_token
        folder = self.meter.review_repo

        def fetch():
            client = GitHubClient(session_token)
            local = None
            if folder:
                try:
                    local = github_origin(folder)
                except (RuntimeError, OSError):
                    pass
            if not client.authenticated:
                return client, local, None, "Connect GitHub to browse your account repositories."
            try:
                return client, local, account_repos(client), None
            except RuntimeError as error:
                return client, local, None, str(error)

        def loaded(result, error):
            self.reload_button.configure(state="normal")
            self.connection_button.configure(state="normal")
            if error:
                self.connection_status.configure(text=error)
                return
            self.client, local, catalog, notice = result
            self.connection_button.configure(text="GitHub connection…" if self.client.authenticated else "Connect GitHub…")
            self.repos = {repo.name.casefold(): repo for repo in catalog.repos} if catalog else {}
            if local:
                self.repos.setdefault(local.casefold(), GitHubRepo(local))
            self.connection_status.configure(text=notice or self.catalog_summary(catalog))
            visible = self.render_repos()
            initial = previous if previous in visible else next(iter(visible), None)
            if initial:
                self.repo_list.selection_set(initial)
                self.repo_list.focus(initial)
                self.repo_list.see(initial)
                self.select_repo()
            else:
                self.work_status.configure(text="Select a repository to see its open work.")

        self.submit(fetch, loaded)

    @staticmethod
    def catalog_summary(catalog):
        counts = Counter(repo.visibility for repo in catalog.repos)
        account = f"@{catalog.login}" if catalog.login else "GitHub"
        summary = f"{account} · Repos visible · {counts['public']} public · {counts['private']} private"
        if counts["internal"]:
            summary += f" · {counts['internal']} internal"
        return summary

    def render_repos(self, *_):
        self.repo_list.delete(*self.repo_list.get_children())
        query = self.search.get().strip().casefold()
        pinned = self.meter.github_pins
        ordered = sorted((name for name in self.repos if query in name), key=lambda name: (name not in pinned, name))
        for name in ordered:
            prefix = "★  " if name in pinned else ""
            self.repo_list.insert("", "end", iid=name, text=prefix + self.repos[name].name)
        if self.repo in ordered:
            self.repo_list.selection_set(self.repo)
        self.pin_button.configure(
            text="Unpin repo" if self.repo in pinned else "Pin repo",
            state="normal" if self.repo in ordered else "disabled",
        )
        return ordered

    def toggle_pin(self):
        if self.repo is None:
            return
        pins = self.meter.github_pins ^ {self.repo}
        try:
            self.meter.save_github_pins(pins)
        except OSError:
            self.action_status.configure(text="Could not save your pinned repositories.")
            return
        self.render_repos()
        self.repo_list.see(self.repo)
        self.action_status.configure(text="Repository pinned" if self.repo in pins else "Repository unpinned")

    def clear_work(self):
        if self.pending_load is not None:
            self.after_cancel(self.pending_load)
            self.pending_load = None
        self.work_request = None
        self.work_list.delete(*self.work_list.get_children())
        self.items.clear()
        self.update_actions()

    def destroy(self):
        if self.pending_load is not None:
            self.after_cancel(self.pending_load)
        super().destroy()

    def select_repo(self, _event=None):
        selection = self.repo_list.selection()
        if not selection or selection[0] == self.repo:
            return
        self.repo = selection[0]
        repo = self.repos[self.repo]
        self.pin_button.configure(state="normal", text="Unpin repo" if self.repo in self.meter.github_pins else "Pin repo")
        self.clear_work()
        self.repo_title.configure(text=repo.name)
        self.work_status.configure(text="Loading open issues and pull requests…")
        client = self.client
        request = self.work_request = object()

        def loaded(work, error):
            if request is not self.work_request:
                return
            if error:
                self.work_status.configure(text=error)
                return
            for item in work.items:
                key = str(item.number)
                self.items[key] = item
                self.work_list.insert("", "end", iid=key, values=(item.kind, f"#{item.number}", item.title))
            summary = f"{len(work.items)} open items" if work.items else "No open issues or pull requests."
            self.work_status.configure(text="\n".join(work.notices) if work.notices else summary)

        def fetch():
            self.pending_load = None
            self.submit(lambda: load_github_work(client, repo), loaded)

        self.pending_load = self.after(180, fetch)

    def selected_item(self):
        selection = self.work_list.selection()
        return self.items.get(selection[0]) if selection else None

    def update_actions(self, _event=None):
        item = self.selected_item()
        state = "normal" if item else "disabled"
        self.open_button.configure(state=state)
        self.copy_button.configure(state=state)
        self.run_button.configure(state=state)
        if item:
            self.copy_button.configure(text="Copy review prompt" if item.is_pull_request else "Copy fix prompt")
            self.run_button.configure(text="Review with Codex" if item.is_pull_request else "Triage with Codex")
        self.action_status.configure(text="")

    def copy_task(self):
        if item := self.selected_item():
            self.meter.copy_prompt(item.prompt(), self.action_status)

    def open_item(self):
        if item := self.selected_item():
            if not webbrowser.open_new_tab(item.url):
                self.action_status.configure(text="Could not open GitHub in your browser.")

    def run_task(self):
        if item := self.selected_item():
            title = f"Codex · {item.repo} · {item.kind} #{item.number}"
            step = "reviewing the pull request" if item.is_pull_request else "triaging the issue"
            self.meter.start_review(title, f"Loading GitHub context and {step}…",
                                    review_github_item, self.client, item, self.meter.review_repo)

    def open_connection(self):
        if self.connection_dialog and self.connection_dialog.winfo_exists():
            self.connection_dialog.lift()
            return
        dialog = self.connection_dialog = tk.Toplevel(self)
        dialog.title("GitHub connection")
        dialog.transient(self)
        dialog.resizable(False, False)
        form = ttk.Frame(dialog, padding=12)
        form.pack()
        ttk.Label(form, text="GitHub token for this session").pack(anchor="w")
        token = ttk.Entry(form, show="•")
        token.pack(fill="x", pady=(4, 6))
        ttk.Label(form, wraplength=420, justify="left", text=(
            "For private repositories, check Resource owner and Repository access in your token settings. "
            "Choose All repositories to include every repo you can access under that owner, or add individual repos. "
            "Keep Issues and Pull requests set to Read-only."
        )).pack(fill="x")
        ttk.Label(form, wraplength=420, justify="left", text=(
            "A fine-grained token covers one owner. For access across owners or a reusable sign-in, use "
            "gh auth login. The meter keeps a pasted token in memory until you quit."
        )).pack(fill="x", pady=(6, 0))

        def use_token(value):
            self.meter.github_token = value
            dialog.destroy()
            self.reload()

        buttons = ttk.Frame(form)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Token settings…", command=lambda: webbrowser.open_new_tab(
            "https://github.com/settings/personal-access-tokens",
        )).pack(side="left")
        ttk.Button(buttons, text="Create token…", command=lambda: webbrowser.open_new_tab(
            "https://github.com/settings/personal-access-tokens/new?name=AI+Quota+Meter&issues=read&pull_requests=read",
        )).pack(side="left", padx=(6, 0))
        if self.meter.github_token:
            ttk.Button(buttons, text="Clear session token", command=lambda: use_token("")).pack(side="left", padx=6)
        connect = ttk.Button(buttons, text="Connect", state="disabled", command=lambda: use_token(token.get().strip()))
        connect.pack(side="right")

        def update_connect(value):
            connect.configure(state="normal" if value.strip() else "disabled")
            return True

        token.configure(validate="key", validatecommand=(token.register(update_connect), "%P"))
        token.bind("<Return>", lambda event: connect.invoke())
        dialog.bind("<Escape>", lambda event: dialog.destroy())
        token.focus_set()
