"""The window. Plain ttk widgets in the system theme, or dark mode."""
from pathlib import Path
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, font, messagebox, simpledialog, ttk
import traceback
import webbrowser

from . import __version__, config, ops, providers, selfupdate
from .pack import CHANGELOG, Pack, PackError
from .providers import ProviderError
from .selfupdate import UpdateError

TITLE = "Bufkinator"
FILTERS = ("All mods", "Updates", "Held", "Client only", "Needs attention")
DARK = {
    "bg": "#1e1f22", "fg": "#e6e6e6", "muted": "#9a9ea8", "field": "#2b2d31",
    "button": "#2f3136", "button_active": "#3a3d42", "button_light": "#3d4046",
    "button_dark": "#232529", "border": "#44474e", "select": "#2f5d8a",
}
TEXT_OPTIONS = ("background", "foreground", "insertbackground", "selectbackground", "selectforeground")
MENU_OPTIONS = ("background", "foreground", "activebackground", "activeforeground", "disabledforeground")


def dark_titlebar(window, dark):
    """Ask Windows to draw the title bar dark too."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except (AttributeError, OSError, tk.TclError):
        pass


def apply_style(window, dark=False):
    """Set the theme up. Returns the display scaling, 1.0 at 100%."""
    line = font.nametofont("TkDefaultFont", window).metrics("linespace")
    style = ttk.Style(window)
    if not hasattr(window, "base_theme"):
        window.base_theme = style.theme_use()
    x11 = window.tk.call("tk", "windowingsystem") == "x11"
    if dark:
        c = DARK
        style.theme_use("clam")
        style.configure(
            ".", background=c["bg"], foreground=c["fg"], fieldbackground=c["field"], troughcolor=c["field"],
            bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"], selectbackground=c["select"],
            selectforeground="#ffffff", insertcolor=c["fg"],
        )
        style.map(".", foreground=[("disabled", c["muted"])])
        style.configure(
            "TButton", padding=2, background=c["button"], foreground=c["fg"], bordercolor=c["border"],
            lightcolor=c["button_light"], darkcolor=c["button_dark"],
        )
        style.map("TButton", background=[("disabled", c["bg"]), ("pressed", c["button_active"]), ("active", c["button_active"])],
                  foreground=[("disabled", c["muted"])])
        style.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"], insertcolor=c["fg"],
                        bordercolor=c["border"], lightcolor=c["field"], darkcolor=c["field"])
        style.map("TEntry", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["fg"])])
        style.configure("TCombobox", fieldbackground=c["field"], background=c["button"], foreground=c["fg"],
                        arrowcolor=c["fg"], bordercolor=c["border"], lightcolor=c["button_light"], darkcolor=c["button_dark"])
        style.map("TCombobox", fieldbackground=[("readonly", c["field"])], foreground=[("readonly", c["fg"])],
                  background=[("active", c["button_active"])], arrowcolor=[("disabled", c["muted"])])
        style.configure("Treeview", background=c["field"], fieldbackground=c["field"], foreground=c["fg"],
                        bordercolor=c["border"], lightcolor=c["field"], darkcolor=c["field"])
        style.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", "#ffffff")])
        style.configure("Treeview.Heading", background=c["button"], foreground=c["fg"], bordercolor=c["border"],
                        lightcolor=c["button_light"], darkcolor=c["button_dark"], relief="flat")
        style.map("Treeview.Heading", background=[("active", c["button_active"])])
        style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"], indicatorbackground=c["field"],
                        indicatorforeground=c["fg"], indicatorcolor=c["field"])
        style.map("TCheckbutton", background=[("active", c["bg"])],
                  indicatorbackground=[("selected", c["select"]), ("active", c["field"])])
        style.configure("TProgressbar", background=c["select"], troughcolor=c["field"], bordercolor=c["border"],
                        lightcolor=c["select"], darkcolor=c["select"])
        style.configure("TScrollbar", background=c["button"], troughcolor=c["bg"], bordercolor=c["border"],
                        arrowcolor=c["fg"], lightcolor=c["button_light"], darkcolor=c["button_dark"])
        style.map("TScrollbar", background=[("active", c["button_active"]), ("pressed", c["button_active"])])
        style.configure("TSeparator", background=c["border"])
        window.tk.call("option", "clear")
        window.configure(background=c["bg"])
        for option, value in (
            ("background", c["field"]), ("foreground", c["fg"]), ("insertbackground", c["fg"]),
            ("selectbackground", c["select"]), ("selectforeground", "#ffffff"),
        ):
            window.option_add(f"*Text.{option}", value)
            window.option_add(f"*TCombobox*Listbox.{option}", value)
        for option, value in (
            ("background", c["field"]), ("foreground", c["fg"]), ("activebackground", c["select"]),
            ("activeforeground", "#ffffff"), ("disabledforeground", c["muted"]),
        ):
            window.option_add(f"*Menu.{option}", value)
    else:
        style.theme_use(window.base_theme)
        window.tk.call("option", "clear")
        window.configure(background="#d9d9d9" if x11 else "SystemWindow")
        if x11:
            style.theme_use("clam")  # Linux has no system theme for Tk, and its default one looks dated
            style.configure("TButton", padding=2)  # its buttons are tall enough to push others off small screens
    style.configure("Treeview", rowheight=line + 5)
    return line / 15


def make_tree(parent, columns, height=10, selectmode="browse"):
    """A sortable table with a scrollbar. columns: (id, heading, width)."""
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(
        frame, columns=[column[0] for column in columns], show="headings", height=height, selectmode=selectmode
    )
    bar = ttk.Scrollbar(frame, command=tree.yview)
    tree.configure(yscrollcommand=bar.set)
    for name, heading, width in columns:
        tree.heading(name, text=heading, command=lambda name=name: sort_tree(tree, name))
        tree.column(name, width=width, minwidth=40)
    tree.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    tree.sorting = None  # (column, descending)
    return frame, tree


def sort_tree(tree, column, keep=False):
    if keep:
        if not tree.sorting:
            return
        column, descending = tree.sorting
    else:
        descending = tree.sorting == (column, False)
        tree.sorting = (column, descending)
    rows = sorted(tree.get_children(), key=lambda row: str(tree.set(row, column)).lower(), reverse=descending)
    for index, row in enumerate(rows):
        tree.move(row, "", index)


def make_text(parent, height):
    frame = ttk.Frame(parent)
    text = tk.Text(frame, height=height, wrap="word", state="disabled", font="TkDefaultFont", relief="sunken", borderwidth=1)
    bar = ttk.Scrollbar(frame, command=text.yview)
    text.configure(yscrollcommand=bar.set)
    text.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    return frame, text


def set_text(widget, value):
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", value)
    widget.configure(state="disabled")


def cancel_timers(window):
    """Tk complains on the terminal about timers that outlive their window."""
    for timer in window.tk.splitlist(window.tk.call("after", "info")):
        window.tk.call("after", "cancel", timer)


class App(tk.Tk):
    def __init__(self, folder=None, release=None, messages=()):
        super().__init__(className=TITLE)
        self.title(TITLE)
        self.api = providers.Api()
        self.pack_data = None
        self.status = {}  # slug -> ops.Status of the last update check
        self.busy = False
        self.cancel_event = threading.Event()
        self.events = queue.Queue()
        self.release = None  # a newer Bufkinator, if there is one
        self.restart = False  # it was installed: start it after this window closed
        self.dark = config.load().get("dark_mode") is True
        self._style()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(50, self._poll)
        for message in messages:
            self.log(message)
        self.found_release(release)
        if folder:
            self.open_pack(folder)
        else:
            self.after(100, self.browse)
        self._update_buttons()
        if not selfupdate.can_install():
            self._look_for_new_version()
        self.after(5000, selfupdate.clean_up)  # by then the version that was updated has quit
        self.bind("<Map>", lambda _: dark_titlebar(self, self.dark), add="+")

    # ------------------------------------------------------------ layout

    def _style(self):
        self.unit = apply_style(self, self.dark)
        width, height = min(self.px(1080), self.winfo_screenwidth()), min(self.px(680), self.winfo_screenheight() - self.px(80))
        self.geometry(f"{width}x{height}")
        self.minsize(self.px(760), self.px(480))
        dark_titlebar(self, self.dark)

    def px(self, value):
        return round(value * self.unit)

    def set_dark(self, dark):
        self.dark = dark
        self.unit = apply_style(self, dark)
        self._paint_tk(self)
        dark_titlebar(self, dark)
        try:
            config.save(dark_mode=dark)
        except OSError as error:
            self.log(f"! Could not save dark mode: {error}")

    def _paint_tk(self, widget):
        """Colour the plain Tk widgets (text boxes, menus) to match the ttk theme."""
        light_bg = "#d9d9d9" if self.tk.call("tk", "windowingsystem") == "x11" else "SystemWindow"
        for child in widget.winfo_children():
            if isinstance(child, tk.Toplevel):
                dark_titlebar(child, self.dark)
                child.configure(background=DARK["bg"] if self.dark else light_bg)
            if isinstance(child, tk.Text):
                self._paint_options(child, TEXT_OPTIONS)
            elif isinstance(child, tk.Menu):
                self._paint_options(child, MENU_OPTIONS)
            else:
                self._paint_tk(child)

    def _paint_options(self, widget, options):
        if self.tk.call("tk", "windowingsystem") == "x11":
            defaults = {
                "background": "#ffffff" if isinstance(widget, tk.Text) else "#d9d9d9",
                "foreground": "black", "insertbackground": "black", "selectbackground": "#4c4c4c",
                "selectforeground": "#ffffff", "activebackground": "#4c4c4c", "activeforeground": "#ffffff",
                "disabledforeground": "gray50",
            }
        else:
            defaults = {
                "background": "SystemWindow" if isinstance(widget, tk.Text) else "SystemMenu",
                "foreground": "SystemWindowText" if isinstance(widget, tk.Text) else "SystemMenuText",
                "insertbackground": "SystemWindowText", "selectbackground": "SystemHighlight",
                "selectforeground": "SystemHighlightText", "activebackground": "SystemHighlight",
                "activeforeground": "SystemHighlightText", "disabledforeground": "SystemDisabledText",
            }
        if self.dark:
            c = DARK
            values = {
                "background": c["field"], "foreground": c["fg"], "insertbackground": c["fg"],
                "selectbackground": c["select"], "selectforeground": "#ffffff",
                "activebackground": c["select"], "activeforeground": "#ffffff", "disabledforeground": c["muted"],
            }
            widget.configure(**{option: values[option] for option in options})
        else:
            widget.configure(**{option: defaults[option] for option in options})

    def _build(self):
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Modpack:").pack(side="left")
        self.folder = tk.StringVar()
        ttk.Entry(top, textvariable=self.folder, state="readonly").pack(side="left", fill="x", expand=True, padx=6)
        self.browse_button = ttk.Button(top, text="Browse...", command=self.browse)
        self.browse_button.pack(side="left")
        self.about_button = ttk.Button(top, text="About...", command=lambda: AboutDialog(self))
        self.about_button.pack(side="left", padx=(6, 0))

        bar = ttk.Frame(self, padding=(8, 0, 8, 4))
        bar.pack(fill="x")
        ttk.Label(bar, text="Filter:").pack(side="left")
        self.filter = tk.StringVar()
        self.filter.trace_add("write", lambda *_: self.fill())
        self.filter_entry = ttk.Entry(bar, textvariable=self.filter, width=30)
        self.filter_entry.pack(side="left", padx=(6, 12))
        ttk.Label(bar, text="Show:").pack(side="left")
        self.show = ttk.Combobox(bar, values=FILTERS, state="readonly", width=16)
        self.show.current(0)
        self.show.bind("<<ComboboxSelected>>", lambda _: self.fill())
        self.show.pack(side="left", padx=6)
        self.prereleases = tk.BooleanVar()
        ttk.Checkbutton(bar, text="Include pre-releases", variable=self.prereleases).pack(side="left", padx=12)

        bottom = ttk.Frame(self, padding=(8, 2, 8, 6))
        bottom.pack(side="bottom", fill="x")
        self.state_text = tk.StringVar()
        ttk.Label(bottom, textvariable=self.state_text).pack(side="left")
        self.cancel_button = ttk.Button(bottom, text="Cancel", command=self.cancel_event.set, state="disabled")
        self.cancel_button.pack(side="right")
        self.progress = ttk.Progressbar(bottom, length=self.px(220))
        self.progress.pack(side="right", padx=8)

        panes = ttk.PanedWindow(self, orient="vertical")
        panes.pack(fill="both", expand=True, padx=8)
        upper = ttk.Frame(panes)
        side = ttk.Frame(upper)
        side.pack(side="right", fill="y", padx=(8, 0))
        self.buttons = {}
        groups = (
            (("Check for updates", self.check_updates), ("Update selected", self.update_selected), ("Update all", self.update_all)),
            (("Add mod...", self.add_mod), ("Change version...", self.change_version), ("Remove...", self.remove)),
            (("Hold...", self.hold), ("Client only", self.toggle_side), ("Open web page", self.open_page)),
            (("Check pack", self.check_pack), ("Changelog", self.open_changelog),
             ("Packwiz refresh", self.packwiz_refresh), ("Reload", self.reload)),
        )
        for number, group in enumerate(groups):
            for index, (text, command) in enumerate(group):
                button = ttk.Button(side, text=text, command=command, width=20)
                button.pack(pady=(10 if number and not index else 0, 3))
                self.buttons[text] = button

        frame, self.tree = make_tree(upper, [
            ("mod", "Mod", self.px(190)), ("file", "Installed file", self.px(270)), ("latest", "Available", self.px(120)),
            ("source", "Source", self.px(75)), ("side", "Side", self.px(50)), ("license", "License", self.px(140)),
            ("note", "Status", self.px(150)),
        ], selectmode="extended")
        frame.pack(side="left", fill="both", expand=True)
        panes.add(upper, weight=4)
        frame, self.log_text = make_text(panes, 7)
        panes.add(frame, weight=1)

        self.menu = tk.Menu(self, tearoff=False)
        for text in ("Update selected", "Change version...", None, "Hold...", "Client only", "Remove...", None, "Open web page"):
            if text:
                self.menu.add_command(label=text.rstrip("."), command=self.buttons[text].invoke)
            else:
                self.menu.add_separator()
        self.tree.bind("<<TreeviewSelect>>", lambda _: self._update_buttons())
        self.tree.bind("<Double-1>", self._double_click)
        self.tree.bind("<Return>", lambda _: self.buttons["Change version..."].invoke())
        self.tree.bind("<Delete>", lambda _: self.buttons["Remove..."].invoke())
        mac = sys.platform == "darwin"
        if mac:  # its Delete key is called BackSpace, and older Tk calls its right button the second
            self.tree.bind("<BackSpace>", lambda _: self.buttons["Remove..."].invoke())
            self.tree.bind("<Button-2>", self._popup)
        control = "Command" if mac else "Control"
        self.tree.bind(f"<{control}-a>", lambda _: self.tree.selection_set(self.tree.get_children()))
        self.tree.bind("<Button-3>", self._popup)
        self.bind(f"<{control}-f>", lambda _: self.filter_entry.focus_set())
        self.bind("<F5>", lambda _: self.buttons["Reload"].invoke())
        self.bind("<FocusIn>", self._focused)

    def _focused(self, event):
        """Pick up changes made by git or an editor while the window was in the background."""
        if event.widget is self and self.pack_data and not self.busy and self.pack_data.changed_on_disk:
            self.reload()

    def _double_click(self, event):
        if self.tree.identify_row(event.y):
            self.buttons["Change version..."].invoke()

    def _popup(self, event):
        row = self.tree.identify_row(event.y)
        if row:
            if row not in self.tree.selection():
                self.tree.selection_set(row)
            self.update_idletasks()
            self._update_buttons()
            self.menu.tk_popup(event.x_root, event.y_root)

    # --------------------------------------------------- background work

    def log(self, message):
        """Safe to call from any thread."""
        self.events.put(("log", message))

    def _poll(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.log_text.configure(state="normal")
                self.log_text.insert("end", f"{time.strftime('%H:%M:%S')}  {value}\n")
                self.log_text.see("end")
                self.log_text.configure(state="disabled")
            elif kind == "progress":
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=value[1], value=value[0])
            else:
                # Not called from here: it may open a dialog, and this loop has to go on.
                self.after(0, value)
        self.after(50, self._poll)

    def destroy(self):
        cancel_timers(self)
        super().destroy()

    def report_callback_exception(self, kind, error, trace):
        """Tk prints these to a console the user may not have."""
        traceback.print_exception(kind, error, trace)
        messagebox.showerror(TITLE, f"{kind.__name__}: {error}", parent=self)

    def run(self, label, work, done=None, failed=None):
        """Run work() in a thread, then done(result) in the window's thread."""
        if self.busy:
            return
        self.busy = True
        self.cancel_event.clear()
        self.state_text.set(label + "...")
        self.progress.configure(mode="indeterminate")
        self.progress.start(15)
        self._update_buttons()

        def finish(callback, value):
            self.busy = False
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._update_count()
            self._update_buttons()
            if callback:
                callback(value)

        def show_error(error):
            self.log(f"! {label}: {error}")
            if failed:
                failed(error)
            else:
                messagebox.showerror(TITLE, str(error), parent=self.grab_current() or self)

        def thread():
            try:
                result = work()
            except ops.Cancelled:
                self.events.put(("call", lambda: finish(lambda _: self.log(f"{label}: cancelled"), None)))
            except (PackError, ProviderError, UpdateError, OSError) as error:
                self.events.put(("call", lambda error=error: finish(show_error, error)))
            except Exception as error:  # a bug: show it instead of hanging the window
                traceback.print_exc()
                text = f"{type(error).__name__}: {error}"
                self.events.put(("call", lambda: finish(show_error, text)))
            else:
                self.events.put(("call", lambda: finish(done, result)))

        threading.Thread(target=thread, daemon=True).start()

    def report(self, done, total):
        self.events.put(("progress", (done, total)))

    def change(self, label, work, done=None):
        """Like run(), for work that changes the pack: always shows the result."""
        def finished(result):
            self.fill()
            if done:
                done(result)

        def failed(error):
            self.fill()
            messagebox.showerror(TITLE, str(error), parent=self)

        self.run(label, work, finished, failed)

    def _look_for_new_version(self):
        """For copies that cannot update themselves: only tell that there is a new version."""
        def work():
            try:
                release = selfupdate.latest(self.api)
            except (ProviderError, KeyError, TypeError):
                return  # no network is no reason to bother anyone
            if release:
                self.log(f"Bufkinator {release.label} is available. {selfupdate.how_to_update()}")
                self.events.put(("call", lambda: self.found_release(release)))

        threading.Thread(target=work, daemon=True).start()

    def found_release(self, release):
        self.release = release
        self.about_button.configure(text="Update..." if release else "About...")

    def close(self):
        if self.busy and not messagebox.askyesno(TITLE, "Something is still running. Quit anyway?", default="no"):
            return
        self.destroy()

    # -------------------------------------------------------------- pack

    def browse(self):
        folder = filedialog.askdirectory(
            parent=self, title="Modpack folder (the one with pack.toml)", initialdir=self.folder.get() or None
        )
        if folder:
            self.open_pack(folder)

    def open_pack(self, folder):
        try:
            self.pack_data = Pack(folder, self.log)
        except (PackError, OSError) as error:
            messagebox.showerror(TITLE, str(error), parent=self)
            return
        self.status = {}
        self.folder.set(str(self.pack_data.root))
        info = self.pack_data.info
        self.title(f"{info.get('name', 'Modpack')} {info.get('version', '')} - {TITLE}")
        self.log(f"Opened {self.pack_data.root}")
        try:
            config.save(pack=str(self.pack_data.root))
        except OSError as error:
            self.log(f"! Could not remember the folder: {error}")
        self.fill()
        self._update_buttons()

    def reload(self):
        try:
            self.pack_data.reload()
        except (PackError, OSError) as error:
            messagebox.showerror(TITLE, str(error), parent=self)
            return
        self.fill()
        self.log("Reloaded")

    def note(self, mod):
        """The Status column."""
        status = self.status.get(mod.slug)
        parts = [mod.problem, mod.hold and f"held: {mod.hold}"]
        if status and status.state == "update" and not mod.hold:
            parts.append("update")
        elif status and status.state == "current" and not mod.hold:
            parts.append("up to date")
        elif status and status.text:
            parts.append(status.text)
        return "; ".join(filter(None, parts))

    def fill(self):
        """Rebuild the table, keeping the selection."""
        if not self.pack_data:
            return
        selected = {self.tree.set(row, "mod") for row in self.tree.selection()}
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        text, show = self.filter.get().strip().lower(), self.show.get()
        for mod in self.pack_data.mods:
            status = self.status.get(mod.slug)
            wanted = {
                "All mods": True,
                "Updates": bool(status and status.state == "update"),
                "Held": bool(mod.hold),
                "Client only": mod.side == "client",
                "Needs attention": bool(mod.problem or (status and status.state in ("manual", "error"))),
            }[show]
            if not wanted or not any(text in value.lower() for value in (mod.slug, mod.filename, mod.source, mod.ref)):
                continue
            latest = status.latest.label if status and status.latest else ""
            row = self.tree.insert(
                "", "end", values=(mod.slug, mod.filename, latest, mod.source, mod.side, mod.license, self.note(mod))
            )
            self.rows[row] = mod
            if mod.slug in selected:
                self.tree.selection_add(row)
        sort_tree(self.tree, None, keep=True)
        self._update_count()
        self._update_buttons()

    def _update_count(self):
        if self.pack_data and not self.busy:
            updates = sum(status.state == "update" for status in self.status.values())
            shown, total = len(self.tree.get_children()), len(self.pack_data.mods)
            text = f"{total} mods" if shown == total else f"{shown} of {total} mods"
            self.state_text.set(text + (f", {updates} updates" if updates else ""))

    def selected(self):
        return [self.rows[row] for row in self.tree.selection()]

    def _update_buttons(self):
        ready = self.pack_data is not None and not self.busy
        mods = self.selected() if ready else []
        one = len(mods) == 1
        needs = {
            "Update selected": bool(mods), "Remove...": bool(mods), "Client only": bool(mods),
            "Change version...": one, "Hold...": bool(mods) and not any(mod.raw for mod in mods),
            "Open web page": one and bool(mods[0].page),
        }
        for text, button in self.buttons.items():
            button.configure(state="normal" if ready and needs.get(text, True) else "disabled")
        self.browse_button.configure(state="disabled" if self.busy else "normal")
        self.cancel_button.configure(state="normal" if self.busy else "disabled")
        held = bool(mods) and all(mod.hold for mod in mods)
        client = bool(mods) and all(mod.side == "client" for mod in mods)
        self.buttons["Hold..."].configure(text="Release hold" if held else "Hold...")
        self.buttons["Client only"].configure(text="Make both sides" if client else "Make client only")
        for index in range(self.menu.index("end") + 1):
            if self.menu.type(index) == "command":
                name = ("Update selected", "Change version...", None, "Hold...", "Client only", "Remove...", None, "Open web page")[index]
                self.menu.entryconfigure(index, state=str(self.buttons[name]["state"]), label=self.buttons[name]["text"])

    # ----------------------------------------------------------- updates

    def _start_check(self, mods, done):
        prereleases = self.prereleases.get()
        self.run(
            "Checking for updates",
            lambda: ops.check_all(self.api, mods, prereleases, self.report, self.cancel_event.is_set), done,
        )

    def _checked(self, result):
        self.status.update(result)
        self.fill()
        errors = [(slug, status) for slug, status in sorted(result.items()) if status.state == "error"]
        for slug, status in errors:
            self.log(f"! {slug}: {status.text}")
        updates = sum(status.state == "update" for status in result.values())
        self.log(f"Checked {len(result)} mods: {updates} updates, {len(errors)} errors")

    def check_updates(self):
        self._start_check(list(self.pack_data.mods), self._checked)

    def update_selected(self):
        self._update(self.selected())

    def update_all(self):
        self._update(list(self.pack_data.mods))

    def _update(self, mods):
        """Check what has not been checked yet, show the list, then install."""
        unchecked = [mod for mod in mods if mod.slug not in self.status and not mod.hold]
        if unchecked:
            def then(result):
                self._checked(result)
                self._confirm_updates(mods)

            self._start_check(unchecked, then)
        else:
            self._confirm_updates(mods)

    def _confirm_updates(self, mods):
        picks = [
            (mod, self.status[mod.slug].latest, self.status[mod.slug]) for mod in mods
            if not mod.hold and mod.slug in self.status and self.status[mod.slug].state == "update"
        ]
        if not picks:
            messagebox.showinfo(TITLE, "No updates to install.", parent=self)
            return
        lines = [f"{mod.slug}:  {status.current.label}  ->  {version.label}" for mod, version, status in picks]
        held = [mod.slug for mod in mods if mod.hold]
        if held:
            lines += ["", "Held, not updated: " + ", ".join(held)]
        if ListDialog(self, "Update mods", f"Install {len(picks)} updates?", lines, "Update").result:
            self.install(picks)

    def install(self, picks, hold=None):
        """Install [(mod, version, Status or None)]. hold: a reason, "" to release, None to leave as is."""
        def now(version):
            return next(mod for mod in self.pack_data.mods if mod.filename == version.filename)

        def work():
            _, errors = ops.install_many(self.api, self.pack_data, picks, self.report, self.cancel_event.is_set)
            if hold is not None and not errors and now(picks[0][1]).hold != hold:
                self.pack_data.set_hold(now(picks[0][1]), hold)
            return errors

        def done(errors):
            for mod, version, status in picks:
                if mod.slug not in errors:
                    self.status.pop(mod.slug, None)
                    if status:
                        self.status[now(version).slug] = ops.evaluate(status.versions, version, self.prereleases.get())
            self.fill()
            self.log(f"Installed {len(picks) - len(errors)} of {len(picks)}")
            if errors:
                lines = [f"{slug}: {error}" for slug, error in sorted(errors.items())]
                ListDialog(self, "Not everything was installed", "These mods were left as they were:", lines, None)

        self.change("Installing", work, done)

    # ----------------------------------------------------- single actions

    def change_version(self):
        mod = self.selected()[0]
        if mod.raw:
            jar = filedialog.askopenfilename(parent=self, title=f"New JAR for {mod.slug}", filetypes=[("Mod JAR", "*.jar")])
            if jar:
                self.change("Replacing", lambda: self.pack_data.replace_raw(mod, jar))
        elif not mod.kind:
            url = simpledialog.askstring(
                TITLE, f"{mod.slug} is a direct download, so there is no version list.\nLink to the new JAR:",
                parent=self, initialvalue=mod.url,
            )
            if url:
                try:
                    self.install([(mod, ops.direct_version(url), None)])
                except PackError as error:
                    messagebox.showerror(TITLE, str(error), parent=self)
        else:
            VersionDialog(self, mod)

    def add_mod(self):
        AddDialog(self)

    def remove(self):
        mods = self.selected()
        lines = [f"{mod.slug}  ({mod.filename})" for mod in mods]
        lines += ["", "Configs and scripts of the mods are left alone."]
        if ListDialog(self, "Remove mods", f"Remove {len(mods)} mods from the pack?", lines, "Remove").result:
            self.change("Removing", lambda: ops.remove(self.pack_data, mods))

    def hold(self):
        mods = self.selected()
        reason = ""
        if not all(mod.hold for mod in mods):
            reason = simpledialog.askstring(TITLE, "Held mods are skipped by updates.\nReason:", parent=self)
            if reason is None:
                return
            reason = reason.strip() or "held"

        def work():
            for mod in mods:
                self.pack_data.set_hold(mod, reason)

        self.change("Saving", work)

    def toggle_side(self):
        mods = self.selected()
        side = "both" if all(mod.side == "client" for mod in mods) else "client"
        self.change("Saving", lambda: ops.set_side(self.pack_data, mods, side))

    def open_page(self):
        webbrowser.open(self.selected()[0].page)

    def open_changelog(self):
        path = self.pack_data.file(CHANGELOG)
        if path.is_file():
            if os.name == "nt":
                os.startfile(path)
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        else:
            messagebox.showinfo(TITLE, f"{CHANGELOG} is written after the first update.", parent=self)

    def check_pack(self):
        def done(problems):
            if not problems:
                messagebox.showinfo(TITLE, "No problems found.", parent=self)
                return
            fixable = sum(problem.fixable for problem in problems)
            lines = [("[can fix]  " if fixable and problem.fixable else "") + problem.text for problem in problems]
            for problem in problems:
                self.log(f"! {problem.text}")
            button = f"Fix {fixable}" if fixable else None
            if ListDialog(self, "Check pack", f"{len(problems)} problems found:", lines, button).result:
                self.change("Fixing", lambda: self.pack_data.check(fix=True), lambda _: self.log(f"Fixed {fixable} problems"))

        self.run("Checking the pack", self.pack_data.check, done)

    def packwiz_refresh(self):
        if messagebox.askokcancel(
            TITLE,
            "This runs a full `packwiz refresh`.\n\n"
            "It also records every config file the game has changed on this machine. Adding, updating and "
            "removing mods here does not need it: the index is already kept up to date for mods.",
            parent=self,
        ):
            self.change("Running packwiz refresh", self.pack_data.refresh)


# --------------------------------------------------------------- dialogs


class Dialog(tk.Toplevel):
    """A modal window centred on its parent."""

    def __init__(self, app, title):
        super().__init__(app)
        self.withdraw()
        self.app = app
        light_bg = "#d9d9d9" if self.tk.call("tk", "windowingsystem") == "x11" else "SystemWindow"
        self.configure(background=DARK["bg"] if app.dark else light_bg)
        self.title(title)
        self.transient(app)
        self.body = ttk.Frame(self, padding=10)
        self.body.pack(fill="both", expand=True)
        self.bind("<Escape>", lambda _: self.destroy())
        self.bind("<Map>", lambda _: dark_titlebar(self, self.app.dark), add="+")

    def show(self, width, height, wait=False):
        width, height = self.app.px(width), self.app.px(height)
        x = self.app.winfo_rootx() + (self.app.winfo_width() - width) // 2
        y = self.app.winfo_rooty() + (self.app.winfo_height() - height) // 2
        self.geometry(f"{width}x{height}+{max(x, 0)}+{max(y, 0)}")
        self.minsize(width * 3 // 4, height * 3 // 4)
        self.deiconify()
        dark_titlebar(self, self.app.dark)
        self.grab_set()
        if wait:
            self.wait_window()

    def run(self, label, work, done, failed=None):
        """App.run(), but ignore the result if this dialog was closed meanwhile."""
        def alive(callback):
            return lambda value: callback(value) if self.winfo_exists() else None

        def show_error(error):
            messagebox.showerror(TITLE, str(error), parent=self)

        self.app.run(label, work, alive(done), alive(failed or show_error))


class AboutDialog(Dialog):
    """This version of Bufkinator, and updating it."""

    def __init__(self, app):
        super().__init__(app, "About Bufkinator")
        ttk.Label(self.body, text=f"Bufkinator {__version__}").pack(anchor="w")
        self.status = ttk.Label(self.body, wraplength=app.px(400), justify="left")
        self.status.pack(anchor="w", pady=(4, 10))
        self.automatic = tk.BooleanVar(value=config.load().get("auto_update") is True and selfupdate.can_install())
        ttk.Checkbutton(
            self.body, text="Install updates automatically when Bufkinator starts", variable=self.automatic,
            command=self.save, state="normal" if selfupdate.can_install() else "disabled",
        ).pack(anchor="w")
        self.dark_mode = tk.BooleanVar(value=app.dark)
        ttk.Checkbutton(self.body, text="Dark mode", variable=self.dark_mode, command=self.toggle_dark).pack(anchor="w", pady=(6, 0))
        row = ttk.Frame(self.body)
        row.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(row, text="Close", command=self.destroy).pack(side="right")
        ttk.Button(row, text="Web page", command=lambda: webbrowser.open(selfupdate.PAGE)).pack(side="right", padx=6)
        self.button = ttk.Button(row)
        self.button.pack(side="right")
        self.refresh()
        self.show(440, 185)

    def refresh(self, checked=False):
        release = self.app.release
        text, button, command = "", "Check for updates", self.check
        if release:
            text = f"Version {release.label} is available."
            if selfupdate.can_install():
                button, command = "Update and restart", self.install
            else:
                text += " " + selfupdate.how_to_update()
        elif checked:
            text = "This is the newest version."
        self.status.configure(text=text)
        self.button.configure(text=button, command=command, state="disabled" if self.app.busy else "normal")

    def save(self):
        config.save(auto_update=self.automatic.get())

    def toggle_dark(self):
        self.app.set_dark(self.dark_mode.get())

    def start(self, text, label, work, done):
        def failed(error):
            self.refresh()
            messagebox.showerror(TITLE, str(error), parent=self)

        self.status.configure(text=text)
        self.button.configure(state="disabled")
        self.run(label, work, done, failed)

    def check(self):
        def done(release):
            self.app.found_release(release)
            self.refresh(checked=True)

        self.start("Checking...", "Checking for a new Bufkinator", lambda: selfupdate.latest(self.app.api), done)

    def install(self):
        app, release = self.app, self.app.release

        def done(_):
            app.restart = True
            app.destroy()

        self.start(f"Installing {release.label}...", "Updating Bufkinator", lambda: selfupdate.install(app.api, release), done)


class ListDialog(Dialog):
    """Lines of text with a button to go ahead. .result is True if it was pressed."""

    def __init__(self, app, title, heading, lines, button):
        super().__init__(app, title)
        self.result = False
        ttk.Label(self.body, text=heading).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(self.body)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        close = ttk.Button(row, text="Cancel" if button else "Close", command=self.destroy)
        close.pack(side="right")
        if button:
            ttk.Button(row, text=button, command=self.accept).pack(side="right", padx=6)
        frame, text = make_text(self.body, 10)
        frame.pack(fill="both", expand=True)
        set_text(text, "\n".join(lines))
        close.focus_set()
        self.show(620, 380, wait=True)

    def accept(self):
        self.result = True
        self.destroy()


class VersionList(ttk.Frame):
    """Table of versions with the release notes of the selected one below."""

    def __init__(self, dialog, height, on_select=lambda version: None):
        super().__init__(dialog.body)
        self.dialog, self.on_select, self.versions, self.rows, self.current = dialog, on_select, [], {}, None
        px = dialog.app.px
        frame, self.tree = make_tree(self, [
            ("version", "Version", px(170)), ("date", "Date", px(80)), ("type", "Type", px(70)), ("file", "File", px(320)),
        ], height)
        frame.pack(fill="both", expand=True)
        self.releases_only = tk.BooleanVar()
        ttk.Checkbutton(self, text="Releases only", variable=self.releases_only, command=self.fill).pack(anchor="w", pady=4)
        frame, self.notes = make_text(self, 7)
        frame.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._selected)

    def load(self, versions, current=None):
        self.versions, self.current = versions, current
        self.fill()

    def fill(self):
        self.tree.delete(*self.tree.get_children())
        self.rows = {}
        for version in self.versions:
            if self.releases_only.get() and version.channel != "release" and version is not self.current:
                continue
            label = version.label + ("  (installed)" if version is self.current else "")
            row = self.tree.insert("", "end", values=(label, version.date[:10], version.channel, version.filename))
            self.rows[row] = version
        wanted = self.current or providers.newest([v for v in self.rows.values() if v.channel == "release"]) or (
            next(iter(self.rows.values()), None)
        )
        for index, (row, version) in enumerate(self.rows.items()):
            if version is wanted:
                self.tree.selection_set(row)
                # Leave some newer versions in view above it.
                self.tree.yview_moveto(max(index - 4, 0) / len(self.rows))
        if not self.rows:
            set_text(self.notes, "")
            self.on_select(None)

    @property
    def version(self):
        chosen = self.tree.selection()
        return self.rows[chosen[0]] if chosen else None

    def _selected(self, _event):
        version = self.version
        if not version:
            return
        self.on_select(version)
        if version.notes is not None:
            set_text(self.notes, providers.notes(self.dialog.app.api, version) or "No release notes.")
            return
        set_text(self.notes, "Loading...")

        def load():  # small and frequent, so it does not go through App.run()
            try:
                text = providers.notes(self.dialog.app.api, version) or "No release notes."
            except ProviderError as error:
                text = f"Could not load the release notes: {error}"
            self.dialog.app.events.put(("call", lambda: show(text)))

        def show(text):
            if self.winfo_exists() and self.version is version:
                set_text(self.notes, text)

        threading.Thread(target=load, daemon=True).start()


class VersionDialog(Dialog):
    def __init__(self, app, mod):
        super().__init__(app, f"Change version - {mod.slug}")
        self.mod = mod
        ttk.Label(self.body, text=f"Installed: {mod.filename}").pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(self.body)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="right")
        self.button = ttk.Button(row, text="Install", command=self.install, state="disabled")
        self.button.pack(side="right", padx=6)
        self.keep = tk.BooleanVar(value=bool(mod.hold))
        ttk.Checkbutton(row, text="Hold at this version. Reason:", variable=self.keep).pack(side="left")
        self.reason = ttk.Entry(row, width=34)
        self.reason.insert(0, mod.hold)
        self.reason.pack(side="left", padx=6)
        self.list = VersionList(self, 10, self.selected)
        self.list.pack(fill="both", expand=True)
        self.show(740, 560)
        status = app.status.get(mod.slug)
        if status and status.versions:
            self.loaded((status.versions, status.current))
        else:
            self.run("Loading versions", lambda: ops.versions_of(app.api, mod), self.loaded, self.failed)

    def failed(self, error):
        messagebox.showerror(TITLE, str(error), parent=self)
        self.destroy()

    def loaded(self, result):
        self.list.load(*result)

    def selected(self, version):
        self.button.configure(
            state="normal" if version else "disabled",
            text="Reinstall" if version and version is self.list.current else "Install",
        )

    def install(self):
        version, hold = self.list.version, (self.reason.get().strip() or "held") if self.keep.get() else ""
        if version.restricted and not messagebox.askokcancel(
            TITLE, "The author disabled third-party downloads for this file. It can be installed, but "
            "exports will list it as a manual download.", parent=self,
        ):
            return
        status = ops.Status("", current=self.list.current, versions=self.list.versions)
        self.destroy()
        self.app.install([(self.mod, version, status)], hold)


class AddDialog(Dialog):
    CREDITS = (("name", "Name"), ("author", "Author"), ("url", "Page"), ("license", "License"), ("license_url", "License link"))

    def __init__(self, app):
        super().__init__(app, "Add mod")
        self.project = self.jar = None
        self.direct = False
        ttk.Label(self.body, text="Name to search for, a GitHub / Modrinth / CurseForge / direct link, or a local JAR:").pack(anchor="w")
        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(4, 6))
        self.query = ttk.Entry(row)
        self.query.pack(side="left", fill="x", expand=True)
        self.query.bind("<Return>", lambda _: self.find())
        ttk.Button(row, text="Find", command=self.find).pack(side="left", padx=6)
        ttk.Button(row, text="Local JAR...", command=self.browse).pack(side="left")

        frame, self.results = make_tree(self.body, [
            ("name", "Mod", app.px(200)), ("source", "Source", app.px(80)), ("summary", "Description", app.px(400)),
        ], 5)
        frame.pack(fill="both", expand=True)
        self.results.bind("<<TreeviewSelect>>", self.chosen)
        self.projects = {}

        row = ttk.Frame(self.body)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="right")
        self.button = ttk.Button(row, text="Add", command=self.add, state="disabled")
        self.button.pack(side="right", padx=6)
        self.message = ttk.Label(row)
        self.message.pack(side="left")

        form = ttk.Frame(self.body)
        form.pack(side="bottom", fill="x", pady=(6, 0))
        form.columnconfigure((1, 3), weight=1)
        self.fields = {}
        for index, (key, label) in enumerate((("slug", "Metadata slug"), *self.CREDITS)):
            line, column = divmod(index, 2)
            ttk.Label(form, text=label + ":").grid(row=line, column=column * 2, sticky="w", pady=2, padx=(12 * column, 4))
            self.fields[key] = ttk.Entry(form)
            self.fields[key].grid(row=line, column=column * 2 + 1, sticky="ew")
        self.client = tk.BooleanVar()
        ttk.Checkbutton(form, text="Client only", variable=self.client).grid(row=3, column=1, sticky="w", pady=2)

        self.list = VersionList(self, 6, lambda version: self.ready())
        self.list.pack(fill="both", expand=True, pady=(8, 0))
        self.show(780, 700)
        self.query.focus_set()

    def set_field(self, key, value):
        self.fields[key].delete(0, "end")
        self.fields[key].insert(0, value)

    def ready(self):
        good = self.jar or self.list.version
        self.button.configure(state="normal" if good else "disabled")

    def clear(self):
        self.project = self.jar = None
        self.direct = False
        self.message.configure(text="")
        self.results.delete(*self.results.get_children())
        self.projects = {}
        self.list.load([])
        for key in self.fields:
            self.set_field(key, "")
        self.client.set(False)

    # The three ways in: search or link, local JAR, and picking a result.

    def find(self):
        text = self.query.get().strip().strip("\"'")
        if not text or self.app.busy:
            return
        if text.lower().endswith(".jar") and Path(text).is_file():
            self.open_jar(text)
            return
        self.clear()
        api = self.app.api
        link = providers.parse_link(text)
        if link:
            kind, ref, version, filename = link
            self.run("Looking up", lambda: [providers.get_project(api, kind, ref)], lambda found: self.found(found, filename or version))
        elif text.lower().startswith(("https://", "http://")):
            try:
                version = ops.direct_version(text)
            except PackError as error:
                messagebox.showerror(TITLE, str(error), parent=self)
                return
            self.direct = True
            name = providers.file_brand(version.filename) or version.label
            self.fill_form(providers.slugify(name), {"name": name, "url": text})
            self.list.load([version])
        else:
            self.run("Searching", lambda: providers.search(api, text, self.app.log), self.found)

    def browse(self):
        jar = filedialog.askopenfilename(parent=self, title="Mod JAR", filetypes=[("Mod JAR", "*.jar")])
        if jar and not self.app.busy:
            self.query.delete(0, "end")
            self.query.insert(0, jar)
            self.open_jar(jar)

    def open_jar(self, jar):
        self.clear()

        def done(found):
            if found:
                self.found([found[0]], found[1].id)
                return
            self.jar = Path(jar)
            name = providers.file_brand(self.jar.name) or self.jar.stem
            self.fill_form("", {"name": name})
            self.message.configure(text="Not on Modrinth or CurseForge: will be added as a raw mod, without a download link.")
            self.ready()

        self.run("Looking for this JAR online", lambda: providers.identify_jar(self.app.api, jar, self.app.log), done)

    def found(self, projects, wanted=None):
        self.wanted = wanted
        for project in projects:
            row = self.results.insert("", "end", values=(project.name, project.kind, project.summary))
            self.projects[row] = project
        if len(projects) == 1:
            self.results.selection_set(self.results.get_children()[0])
        elif not projects:
            self.message.configure(text="Nothing found.")

    def chosen(self, _event):
        rows = self.results.selection()
        if not rows or self.app.busy or self.projects[rows[0]] is self.project:
            return
        project, api, pack = self.projects[rows[0]], self.app.api, self.app.pack_data
        self.project = project
        self.list.load([])

        def work():
            return providers.list_versions(api, project.kind, project.ref), providers.credit(api, project)

        def done(result):
            versions, credit = result
            self.fill_form(project.slug, credit)
            self.client.set(project.side == "client")
            self.list.load(versions)
            if self.wanted:
                for row, version in self.list.rows.items():
                    if self.wanted in (version.id, version.label, version.filename):
                        self.list.tree.selection_set(row)
                        self.list.tree.see(row)
                        break
            present = ops.installed(pack, project)
            if present:
                self.message.configure(text=f"Already in the pack: {present[0].slug} ({present[0].filename})")
            elif not versions:
                self.message.configure(text=f"No files for Forge {providers.MINECRAFT}.")
            else:
                self.message.configure(text="")
            # A result clicked while this one was loading is picked up here.
            self.chosen(None)

        def failed(error):
            self.project = None
            messagebox.showerror(TITLE, str(error), parent=self)

        self.run("Loading versions", work, done, failed)

    def fill_form(self, slug, credit):
        self.set_field("slug", slug)
        for key, _ in self.CREDITS:
            self.set_field(key, credit.get(key, ""))

    def add(self):
        app, api, pack = self.app, self.app.api, self.app.pack_data
        version, project, jar = self.list.version, self.project, self.jar
        slug, side = self.fields["slug"].get(), "client" if self.client.get() else "both"
        credit = {key: self.fields[key].get().strip() for key, _ in self.CREDITS}
        credit["name"] = credit["name"] or slug
        if jar:
            self.destroy()
            app.change("Adding", lambda: pack.add_raw(jar, side, credit))
            return
        present = project and ops.installed(pack, project)
        if present and not messagebox.askyesno(
            TITLE, f"This project is already in the pack as {present[0].slug}.\nAdd it a second time?", default="no", parent=self
        ):
            return

        def checked(missing):
            warnings = [f"Required, but not found in the pack: {name}" for name in missing]
            if version.restricted:
                warnings.append("The author disabled third-party downloads; exports will list it as a manual download.")
            if warnings and not messagebox.askokcancel(TITLE, "\n".join(warnings) + "\n\nAdd it anyway?", parent=self):
                return
            self.destroy()
            app.change("Adding", lambda: ops.add(api, pack, version, slug, side, credit, app.cancel_event.is_set))

        if project and version.dependencies:
            self.run("Checking dependencies", lambda: ops.missing_dependencies(api, pack, project, version), checked)
        else:
            checked([])


class StartWindow(tk.Tk):
    """Shown before the main window: looks for a new Bufkinator and installs it.

    Asks first, unless automatic updates are on. Sets .restart if the new
    version has to be started, else .release and .messages for the main window.
    """

    PATIENCE = 6000  # ms to wait for GitHub before going on without it

    def __init__(self):
        super().__init__(className=TITLE)
        self.withdraw()
        self.title(TITLE)
        self.resizable(False, False)
        self.restart, self.release, self.messages = False, None, []
        self.installing, self.question = False, None
        self.results = queue.Queue()
        self.dark = config.load().get("dark_mode") is True
        self.unit = apply_style(self, self.dark)
        self.body = ttk.Frame(self, padding=round(14 * self.unit))
        self.body.pack(fill="both", expand=True)
        self.text = ttk.Label(self.body, text="Checking for updates...", width=52)
        self.text.pack(anchor="w")
        self.bind("<Map>", lambda _: dark_titlebar(self, self.dark), add="+")
        self.protocol("WM_DELETE_WINDOW", self.skip)
        self.after(700, self.appear)  # usually it is done before that
        self.patience = self.after(self.PATIENCE, self.destroy)
        self.start(lambda: selfupdate.latest(providers.Api(attempts=1, timeout=5)), self.checked)
        self.after(50, self.poll)

    def destroy(self):
        cancel_timers(self)
        super().destroy()

    def appear(self):
        self.update_idletasks()
        x = (self.winfo_screenwidth() - self.winfo_reqwidth()) // 2
        y = (self.winfo_screenheight() - self.winfo_reqheight()) // 3
        self.geometry(f"+{x}+{y}")
        self.deiconify()

    def start(self, work, done):
        def thread():
            try:
                self.results.put((done, work(), None))
            except Exception as error:  # whatever it is, Bufkinator still has to open
                self.results.put((done, None, error))

        threading.Thread(target=thread, daemon=True).start()

    def poll(self):
        try:
            done, result, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            done(result, error)
        if not self.closed():
            self.after(50, self.poll)

    def closed(self):
        try:
            return not self.winfo_exists()
        except tk.TclError:
            return True

    def skip(self):
        if not self.installing:
            self.destroy()

    def checked(self, release, error):
        if error or not release:
            self.destroy()
            return
        self.after_cancel(self.patience)
        self.release = release
        if config.load().get("auto_update") is True:
            self.install()
        else:
            self.ask()

    def ask(self):
        self.text.configure(text=f"Bufkinator {self.release.label} is available. You have {__version__}.")
        automatic = tk.BooleanVar(self)
        self.question = ttk.Frame(self.body)
        self.question.pack(fill="x")
        ttk.Checkbutton(self.question, text="Install updates automatically from now on", variable=automatic).pack(anchor="w", pady=10)
        ttk.Button(self.question, text="Not now", command=self.skip).pack(side="right")

        def update():
            if automatic.get():
                config.save(auto_update=True)
            self.install()

        button = ttk.Button(self.question, text="Update", command=update)
        button.pack(side="right", padx=6)
        self.bind("<Return>", lambda _: button.invoke())
        self.bind("<Escape>", lambda _: self.skip())
        self.appear()
        button.focus_force()

    def install(self):
        self.installing = True
        self.unbind("<Return>")
        if self.question:
            self.question.destroy()
        self.text.configure(text=f"Installing Bufkinator {self.release.label}...")
        bar = ttk.Progressbar(self.body, mode="indeterminate")
        bar.pack(fill="x", pady=(10, 0))
        bar.start(15)
        self.appear()
        self.start(lambda: selfupdate.install(providers.Api(), self.release), self.installed)

    def installed(self, _, error):
        if error:
            self.messages.append(f"! Found Bufkinator {self.release.label}, but could not install it: {error}")
        else:
            self.restart = True
        self.destroy()


def run(folder=None):
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled displays
        except (AttributeError, OSError):
            pass
    release, messages = None, []
    if previous := selfupdate.updated_from():
        # Do not look again: should an update not take, this would go round in circles.
        if previous == __version__:
            messages.append("! Bufkinator was updated, but still starts as the old version")
        else:
            messages.append(f"Found and installed Bufkinator {__version__} (was {previous})")
    elif selfupdate.can_install():
        window = StartWindow()
        window.mainloop()
        if window.restart:
            selfupdate.relaunch()
            return 0
        release, messages = window.release, window.messages
    app = App(folder, release, messages)
    app.mainloop()
    if app.restart:
        selfupdate.relaunch()
    return 0
