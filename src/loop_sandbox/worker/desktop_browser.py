"""Native GTK browser. Runs in Debian's Python with system GI bindings."""

import json
import os
import threading
import uuid
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import GLib, Gtk, WebKit2  # noqa: E402

from loop_sandbox.worker.webkit_actions import ActionError, perform  # noqa: E402


class DesktopBrowser:
    def __init__(self):
        desktop = os.getenv("ECHO_DESKTOP") == "1"
        self.context = self.create_context()
        self.window = Gtk.Window(title="Loop Sandbox Browser")
        self.window.connect("destroy", lambda *_: Gtk.main_quit())
        if desktop:
            self.window.set_default_size(1100, 700)
        else:
            self.window.set_decorated(False)
            self.window.set_default_size(1280, 800)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(layout)
        bar = Gtk.Box(spacing=4)
        layout.pack_start(bar, False, False, 2)
        self.tabs = {}
        self.book = Gtk.Notebook(scrollable=True, show_tabs=desktop, show_border=desktop)
        bar.set_no_show_all(not desktop)
        layout.pack_start(self.book, True, True, 0)
        self.address = Gtk.Entry(placeholder_text="Enter a web address")
        self.address.connect("activate", self.navigate)
        for label, method in (("Back", "go_back"), ("Forward", "go_forward"), ("Reload", "reload")):
            button = Gtk.Button(label=label)
            button.connect("clicked", self.history, method)
            bar.pack_start(button, False, False, 0)
        bar.pack_start(self.address, True, True, 0)
        for label, callback in (
            ("New tab", lambda _: self.add()),
            ("Close tab", lambda _: self.remove(self.active)),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", callback)
            bar.pack_start(button, False, False, 0)
        self.book.connect(
            "switch-page", lambda _, view, index: self.address.set_text(view.get_uri() or "")
        )
        self.add()
        if desktop:
            self.window.maximize()
        self.window.show_all()

    @staticmethod
    def create_context():
        if os.getenv("ECHO_WORKER") != "1":
            return WebKit2.WebContext.new_ephemeral()
        profile = Path.home() / ".echo" / "webkit"
        profile.mkdir(mode=0o700, parents=True, exist_ok=True)
        manager = WebKit2.WebsiteDataManager(
            base_data_directory=str(profile), base_cache_directory=str(profile / "cache")
        )
        context = WebKit2.WebContext.new_with_website_data_manager(manager)
        context.get_cookie_manager().set_persistent_storage(
            str(profile / "cookies.sqlite"), WebKit2.CookiePersistentStorage.SQLITE
        )
        return context

    @property
    def active(self):
        return self.book.get_nth_page(self.book.get_current_page())

    def history(self, button, method):
        if self.active:
            getattr(self.active, method)()

    def navigate(self, entry):
        uri = entry.get_text().strip()
        if uri and "://" not in uri:
            uri = "https://" + uri
        if uri.startswith(("http://", "https://")):
            (self.active or self.add()).load_uri(uri)

    def add(self, parent=None):
        view = (
            WebKit2.WebView.new_with_related_view(parent)
            if parent
            else WebKit2.WebView.new_with_context(self.context)
        )
        view.get_settings().set_hardware_acceleration_policy(
            WebKit2.HardwareAccelerationPolicy.NEVER
        )
        view.tab_id = uuid.uuid4().hex
        self.tabs[view.tab_id] = view
        label = Gtk.Label(label="New tab")
        view.connect(
            "notify::title", lambda v, _: label.set_text((v.get_title() or "New tab")[:28])
        )
        view.connect("notify::uri", self.sync_address)
        view.connect("create", lambda v, action: self.add(v))
        view.connect("close", self.remove)
        view.connect("permission-request", self.deny_permission)
        view.show()
        index = self.book.append_page(view, label)
        self.book.set_current_page(index)
        return view

    def sync_address(self, view, param):
        if view == self.active:
            self.address.set_text(view.get_uri() or "")

    def deny_permission(self, view, request):
        request.deny()
        return True

    def remove(self, view):
        if view and self.tabs.pop(view.tab_id, None):
            self.book.remove_page(self.book.page_num(view))
            view.destroy()
            if not self.tabs:
                self.address.set_text("")


def serve(browser, output):
    # Blocking pipe reads stay off the GTK thread. The worker serializes requests.
    def dispatch(line):
        try:
            reply = {"result": perform(browser, json.loads(line))}
        except ActionError as error:
            reply = {"error": str(error), "status": error.status}
        except Exception as error:
            reply = {"error": str(error)[:2000], "status": 502}
        print(json.dumps(reply), file=output, flush=True)
        return False

    with os.fdopen(os.dup(0), "rb") as requests:
        for line in requests:
            GLib.idle_add(dispatch, line)
    GLib.idle_add(Gtk.main_quit)


if __name__ == "__main__":
    output = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    browser = DesktopBrowser()
    threading.Thread(target=serve, args=(browser, output), daemon=True).start()
    Gtk.main()
