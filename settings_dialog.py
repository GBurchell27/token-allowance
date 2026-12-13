import tkinter as tk
from pathlib import Path
from tkinter import ttk

from quota_settings import parse_time, save_settings


def open_quota_settings(widget):
    if widget.settings_dialog and widget.settings_dialog.winfo_exists():
        widget.settings_dialog.lift()
        return
    dialog = tk.Toplevel(widget.root)
    widget.settings_dialog = dialog
    dialog.title("Quota Meter Settings")
    dialog.transient(widget.root)
    dialog.resizable(False, False)
    form = ttk.Frame(dialog, padding=16)
    form.pack()
    fields = add_time_fields(form, widget.times)
    options = add_setting_toggles(form, widget)
    repo_path = add_repo_picker(form, dialog, widget)

    def save(run_review=False):
        if commit_settings(widget, dialog, fields, options, repo_path, run_review):
            dialog.destroy()
            if run_review:
                widget.start_repo_review()

    add_setting_actions(form, save)
    dialog.bind("<Return>", lambda event: save())
    dialog.bind("<Escape>", lambda event: dialog.destroy())
    dialog.grab_set()
    fields["grok"].focus_set()


def add_time_fields(form, times):
    ttk.Label(form, text="Local time (24-hour HH:MM). Leave blank for dates only.").grid(
        row=0, columnspan=2, sticky="w", pady=(0, 12))
    fields = {}
    for row, (service, name) in enumerate(
        (("grok", "Grok Bot · Tuesday"), ("cursor", "Grok Build · 22nd")), start=1
    ):
        ttk.Label(form, text=name).grid(row=row, column=0, sticky="w", pady=4)
        value = times.get(service)
        entry = ttk.Entry(form, width=9)
        entry.grid(row=row, column=1, sticky="e", padx=(12, 0), pady=4)
        entry.insert(0, value.strftime("%H:%M") if value else "")
        fields[service] = entry
    return fields


def add_setting_toggles(form, widget):
    options = {
        "shared_plan": tk.BooleanVar(value=widget.shared_grok_plan),
        "use_cursor_login": tk.BooleanVar(value=widget.use_cursor_login),
        "quota_alerts": tk.BooleanVar(value=widget.quota_alerts),
        "pinned": tk.BooleanVar(value=widget.always_on_top),
        "minimize_to_tray": tk.BooleanVar(value=widget.minimize_to_tray),
    }
    labels = (
        ("shared_plan", "Grok Bot and Grok Build share a weekly plan"),
        ("use_cursor_login", "Read usage with my Grok Build sign-in"),
        ("quota_alerts", "Show quota reminders"),
        ("pinned", "Always on top"),
        ("minimize_to_tray", "Minimize to system tray on close"),
    )
    for row, (key, text) in enumerate(labels, start=3):
        padding = (8, 0) if row == 3 else 0
        ttk.Checkbutton(form, text=text, variable=options[key]).grid(
            row=row, columnspan=2, sticky="w", pady=padding)
    return options


def add_repo_picker(form, dialog, widget):
    ttk.Label(form, text="Maintenance repo").grid(row=8, column=0, sticky="w", pady=(12, 4))
    repo_field = ttk.Frame(form)
    repo_field.grid(row=9, columnspan=2, sticky="ew")
    repo_path = tk.StringVar(value=str(widget.review_repo) if widget.review_repo else "")
    ttk.Entry(repo_field, textvariable=repo_path).pack(side="left", fill="x", expand=True)
    ttk.Button(repo_field, text="Browse…", command=lambda: browse_repo(dialog, repo_path)).pack(
        side="right", padx=(6, 0))
    return repo_path


def browse_repo(dialog, repo_path):
    from tkinter import filedialog

    folder = filedialog.askdirectory(parent=dialog, title="Choose a local Git repository")
    if folder:
        repo_path.set(folder)


def add_setting_actions(form, save):
    actions = ttk.Frame(form)
    actions.grid(row=10, columnspan=2, sticky="ew", pady=(12, 0))
    ttk.Button(actions, text="Review repo", command=lambda: save(True)).pack(side="left")
    ttk.Button(actions, text="Save", command=save).pack(side="right")


def commit_settings(widget, dialog, fields, options, repo_path, run_review):
    from tkinter import messagebox

    try:
        times = {service: parse_time(entry.get()) for service, entry in fields.items()}
    except ValueError:
        messagebox.showerror("Invalid reset time", "Enter a local time such as 18:30.", parent=dialog)
        return False
    repo = selected_repo(widget, dialog, repo_path.get(), run_review, messagebox)
    if repo is False:
        return False
    payload = {service: value.strftime("%H:%M") if value else "" for service, value in times.items()}
    payload.update(settings_payload(options, repo))
    if not store_settings(dialog, payload, messagebox):
        return False
    apply_widget_settings(widget, times, options, repo)
    return True


def selected_repo(widget, dialog, selected_path, run_review, messagebox):
    selected_path = selected_path.strip()
    saved_path = str(widget.review_repo) if widget.review_repo else ""
    repo = widget.review_repo if selected_path == saved_path else None
    if selected_path and repo is None:
        repo = resolve_repo(dialog, selected_path, messagebox)
        if repo is False:
            return False
    if run_review and repo is None:
        messagebox.showinfo("Choose a repo", "Choose a local Git repository to review.", parent=dialog)
        return False
    return repo


def resolve_repo(dialog, selected_path, messagebox):
    from repo_review import repository_root

    try:
        return repository_root(Path(selected_path).expanduser())
    except (RuntimeError, OSError, ValueError):
        messagebox.showerror("Repository unavailable",
                             "Choose a readable local Git repository.", parent=dialog)
        return False


def settings_payload(options, repo):
    return {
        "shared_grok_plan": options["shared_plan"].get(),
        "use_cursor_login": options["use_cursor_login"].get(),
        "quota_alerts": options["quota_alerts"].get(),
        "always_on_top": options["pinned"].get(),
        "minimize_to_tray": options["minimize_to_tray"].get(),
        "review_repo": str(repo) if repo else "",
    }


def store_settings(dialog, payload, messagebox):
    try:
        save_settings(payload)
    except OSError:
        messagebox.showerror("Settings unavailable", "Could not save your settings.", parent=dialog)
        return False
    return True


def apply_widget_settings(widget, times, options, repo):
    shared = options["shared_plan"].get()
    use_cursor = options["use_cursor_login"].get()
    grok_changed = widget.shared_grok_plan != shared or widget.use_cursor_login != use_cursor
    widget.times = times
    widget.shared_grok_plan = shared
    widget.use_cursor_login = use_cursor
    widget.quota_alerts = options["quota_alerts"].get()
    widget.always_on_top = options["pinned"].get()
    widget.minimize_to_tray = options["minimize_to_tray"].get()
    widget.root.attributes("-topmost", widget.always_on_top)
    if widget.details_dialog and widget.details_dialog.winfo_exists():
        widget.details_dialog.attributes("-topmost", widget.always_on_top)
    widget.review_repo = repo
    dismiss_alerts(widget)
    if grok_changed:
        widget.cursor_quotas = None
        widget.grok_quota = None
        widget.refresh_grok()


def dismiss_alerts(widget):
    if widget.quota_alerts or widget.pacing_notice is None:
        return
    if widget.pacing_notice.winfo_exists():
        widget.pacing_notice.destroy()
    widget.pacing_notice = None
