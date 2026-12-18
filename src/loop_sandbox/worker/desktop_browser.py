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
        self.zone = os.getenv("TZ")
        self.context = self.create_context()
        self.window = Gtk.Window(title="Loop Sandbox Browser")
        self.window.connect("destroy", lambda *_: Gtk.main_quit())
        if desktop:
            self.window.set_default_size(1100, 700)
        else:
            self.window.set_decorated(False)
            self.window.set_default_size(1280, 800)
        self.tabs = {}
        self.book = Gtk.Notebook(scrollable=True, show_tabs=desktop, show_border=False)
        self.window.add(self.book)
        self.controls = None
        if desktop:
            from loop_sandbox.worker.browser_controls import BrowserControls

            self.context.set_favicon_database_directory(None)
            self.controls = BrowserControls(self)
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

    def sync_zone(self, zone):
        if not zone or zone == self.zone:
            return
        # WebKit fixes the time zone at context creation. Keep live views intact.
        self.context = WebKit2.WebContext(
            website_data_manager=self.context.get_website_data_manager(), time_zone_override=zone
        )
        if self.controls:
            self.context.set_favicon_database_directory(None)
        self.zone = zone

    @property
    def active(self):
        return self.book.get_nth_page(self.book.get_current_page())

    def add(self, parent=None):
        view = (
            WebKit2.WebView.new_with_related_view(parent)
            if parent
            else WebKit2.WebView.new_with_context(self.context)
        )
        if not any(Path("/dev/dri").glob("renderD*")):
            view.get_settings().set_hardware_acceleration_policy(
                WebKit2.HardwareAccelerationPolicy.NEVER
            )
        view.tab_id = str(uuid.uuid4())
        self.tabs[view.tab_id] = view
        label = self.controls.tab(view) if self.controls else None
        view.connect("create", lambda v, action: self.add(v))
        view.connect("close", self.remove)
        view.connect("permission-request", self.deny_permission)
        view.show()
        index = self.book.append_page(view, label)
        self.book.set_current_page(index)
        return view

    def deny_permission(self, view, request):
        request.deny()
        return True

    def remove(self, view):
        if view and self.tabs.pop(view.tab_id, None):
            self.book.remove_page(self.book.page_num(view))
            view.destroy()
            if not self.tabs and self.controls:
                self.controls.sync(None)


def serve(browser, output):
    # Blocking pipe reads stay off the GTK thread. The worker serializes requests.
    def dispatch(line):
        try:
            body = json.loads(line)
            browser.sync_zone(body.pop("time_zone", None))
            reply = {"result": perform(browser, body)}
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
