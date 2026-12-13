import queue
import threading
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText


class ReviewCoordinator:
    def __init__(self, widget):
        self.widget = widget
        self.results = queue.Queue()
        self.active_title = None
        self.dialog = None
        self.text = None

    def start_repo_review(self):
        if self.widget.review_repo is None and self.active_title is None:
            self.widget.open_settings()
            return
        from repo_review import review_repository

        name = self.widget.review_repo.name if self.widget.review_repo else ""
        self.start(
            f"Codex repo review · {name}",
            "Reviewing tracked documentation and project setup files…",
            review_repository,
            self.widget.review_repo,
        )

    def start(self, title, loading, review, *args):
        if self.active_title is not None:
            if self.dialog and self.dialog.winfo_exists():
                self.dialog.deiconify()
                self.dialog.lift()
            else:
                self.open_report(self.active_title, "Codex is still working…")
            return
        self.active_title = title
        if self.widget.pacing_notice and self.widget.pacing_notice.winfo_exists():
            self.widget.pacing_notice.destroy()
        self.open_report(title, loading)
        threading.Thread(target=self.fetch, args=(title, review, args), daemon=True).start()

    def fetch(self, title, review, args):
        try:
            text = review(*args)
        except RuntimeError as error:
            text = str(error)
        except (OSError, ValueError):
            text = "Could not load the review context. Check the selected repo and try again."
        self.results.put((title, text))

    def open_report(self, title, text):
        if self.dialog and self.dialog.winfo_exists():
            self.dialog.destroy()
        dialog = tk.Toplevel(self.widget.root)
        self.dialog = dialog
        dialog.title(title)
        frame = ttk.Frame(dialog, padding=12)
        frame.pack(fill="both", expand=True)
        self.text = ScrolledText(frame, wrap="word", width=67, height=19, font=("Segoe UI", 10))
        self.text.pack(fill="both", expand=True)
        self.set_text(text)
        ttk.Button(frame, text="Close", command=dialog.destroy).pack(anchor="e", pady=(8, 0))
        dialog.bind("<Escape>", lambda _event: dialog.destroy())

    def set_text(self, text):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")

    def poll_result(self):
        try:
            title, text = self.results.get_nowait()
        except queue.Empty:
            return
        self.active_title = None
        if self.dialog and self.dialog.winfo_exists():
            self.set_text(text)
        else:
            self.open_report(title, text)
