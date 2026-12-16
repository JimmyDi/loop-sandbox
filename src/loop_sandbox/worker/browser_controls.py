"""GTK controls for the interactive browser. Web views remain the notebook pages."""

from pathlib import Path
from urllib.parse import urlsplit

from gi.repository import Gdk, GdkPixbuf, Gtk, Pango

from loop_sandbox.worker.browser_style import apply_style


def icon(name):
    return Gtk.Image.new_from_icon_name(name + "-symbolic", Gtk.IconSize.MENU)


def button(name, hint, callback):
    widget = Gtk.Button(image=icon(name), tooltip_text=hint, focus_on_click=False)
    widget.get_accessible().set_name(hint)
    widget.connect("clicked", lambda _: callback())
    return widget


class BrowserControls:
    def __init__(self, browser):
        self.browser = browser
        Gtk.Settings.get_default().set_property("gtk-icon-theme-name", "Adwaita")
        self.provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            browser.window.get_screen(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.dark = self.is_dark(Gtk.Settings.get_default())
        header = Gtk.HeaderBar(
            title=browser.window.get_title(),
            show_close_button=True,
            decoration_layout=":minimize,maximize,close",
        )
        header.set_name("loop-header")
        browser.window.set_titlebar(header)
        brand = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        brand.set_name("loop-brand")
        artwork = Path("/usr/local/share/loop/loop-icon-24.png")
        if artwork.is_file():
            logo = GdkPixbuf.Pixbuf.new_from_file(str(artwork))
            browser.window.set_icon(logo)
            brand.add(Gtk.Image.new_from_pixbuf(logo))
        brand.add(Gtk.Label(label="Loop", valign=Gtk.Align.CENTER))
        header.pack_start(brand)
        self.back = button("go-previous", "Back", lambda: browser.active.go_back())
        self.forward = button("go-next", "Forward", lambda: browser.active.go_forward())
        self.reload = button("view-refresh", "Reload", self.refresh)
        for item in (self.back, self.forward, self.reload):
            header.pack_start(item)
        self.address = Gtk.Entry(placeholder_text="Enter a web address", hexpand=True)
        self.address.set_name("loop-address")
        self.address.connect("activate", self.navigate)
        self.address.connect("changed", lambda entry: self.connection(self.browser.active))
        header.set_custom_title(self.address)
        self.theme = button("weather-clear-night", "Dark mode", self.toggle_theme)
        header.pack_end(self.theme)
        header.pack_end(button("list-add", "New tab  (Ctrl+T)", self.new_tab))
        browser.book.set_name("loop-tabs")
        browser.book.connect("switch-page", lambda _, view, index: self.sync(view))
        browser.window.connect("key-press-event", self.shortcut)
        Gtk.Settings.get_default().connect("notify::gtk-theme-name", self.follow_theme)
        self.style()
        header.show_all()

    @staticmethod
    def is_dark(settings):
        return settings.get_property("gtk-theme-name").lower().endswith(
            "-dark"
        ) or settings.get_property("gtk-application-prefer-dark-theme")

    def follow_theme(self, settings, _property):
        self.dark = self.is_dark(settings)
        self.style()

    def style(self):
        apply_style(self.provider, self.dark)
        hint = "Light mode" if self.dark else "Dark mode"
        self.theme.set_image(icon("weather-clear" if self.dark else "weather-clear-night"))
        self.theme.set_tooltip_text(hint)
        self.theme.get_accessible().set_name(hint)

    def toggle_theme(self):
        self.dark = not self.dark
        self.style()

    def new_tab(self):
        self.browser.add()
        self.address.grab_focus()

    def refresh(self):
        view = self.browser.active
        if view:
            if view.is_loading():
                view.stop_loading()
            else:
                view.reload()

    def shortcut(self, window, event):
        if event.state & Gtk.accelerator_get_default_mod_mask() != Gdk.ModifierType.CONTROL_MASK:
            return False
        key = Gdk.keyval_name(event.keyval)
        if key == "l":
            self.address.grab_focus()
            self.address.select_region(0, -1)
        elif key == "t":
            self.new_tab()
        elif key == "w":
            self.browser.remove(self.browser.active)
        elif key == "r" and self.browser.active:
            self.browser.active.reload()
        else:
            return False
        return True

    def navigate(self, entry):
        uri = entry.get_text().strip()
        if uri and "://" not in uri:
            uri = "https://" + uri
        if uri.startswith(("http://", "https://")):
            view = self.browser.active or self.browser.add()
            view.grab_focus()
            view.load_uri(uri)

    def sync(self, view):
        uri = view.get_uri() if view else None
        self.address.set_text(uri or "")
        self.address.set_position(0)
        self.update(view)

    def update(self, view):
        loading = bool(view and view.is_loading())
        self.back.set_sensitive(bool(view and view.can_go_back()))
        self.forward.set_sensitive(bool(view and view.can_go_forward()))
        self.reload.set_sensitive(view is not None)
        self.reload.set_image(icon("process-stop" if loading else "view-refresh"))
        hint = "Stop loading" if loading else "Reload  (Ctrl+R)"
        self.reload.set_tooltip_text(hint)
        self.reload.get_accessible().set_name(hint)
        self.address.set_progress_fraction(view.get_estimated_load_progress() if loading else 0)
        self.connection(view)

    def connection(self, view):
        uri = self.address.get_text()
        secure = False
        if view and uri == view.get_uri() and uri.startswith("https://") and not view.is_loading():
            valid, _, errors = view.get_tls_info()
            secure = valid and not errors
        position = Gtk.EntryIconPosition.PRIMARY
        name = "channel-secure" if secure else "web-browser"
        self.address.set_icon_from_icon_name(position, name + "-symbolic")
        self.address.set_icon_tooltip_text(position, "HTTPS" if secure else "Web address")

    def tab(self, view):
        row = Gtk.Box(spacing=8)
        image = icon("web-browser")
        title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=20)
        row.pack_start(image, False, False, 0)
        row.pack_start(title, True, True, 0)
        close = button("window-close", "Close tab  (Ctrl+W)", lambda: self.browser.remove(view))
        row.pack_end(close, False, False, 0)

        def changed(page, spec):
            uri = page.get_uri() or ""
            text = page.get_title() or urlsplit(uri).hostname or "New tab"
            title.set_text(text)
            row.set_tooltip_text(text)
            if page == self.browser.active and spec.name == "uri":
                self.sync(page)

        def favicon(page, spec):
            surface = page.get_favicon()
            if surface:
                pixbuf = Gdk.pixbuf_get_from_surface(
                    surface, 0, 0, surface.get_width(), surface.get_height()
                )
                image.set_from_pixbuf(pixbuf.scale_simple(16, 16, GdkPixbuf.InterpType.BILINEAR))
            else:
                image.set_from_icon_name("web-browser-symbolic", Gtk.IconSize.MENU)

        def update(page, *args):
            if page == self.browser.active:
                self.update(page)

        title.set_text("New tab")
        view.connect("notify::title", changed)
        view.connect("notify::uri", changed)
        view.connect("notify::favicon", favicon)
        view.connect("notify::estimated-load-progress", update)
        view.connect("load-changed", update)
        row.show_all()
        return row
