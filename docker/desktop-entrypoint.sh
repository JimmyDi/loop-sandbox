# Desktop-only services started after the shared virtual display is ready.
python -m loop_sandbox.worker.display_size
# Configure the XFCE panels before xfconfd reads the retained desktop profile.
python - <<'PYTHON'
from pathlib import Path
from xml.etree import ElementTree

config = Path.home() / ".config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml"
source = config if config.exists() else Path("/etc/xdg/xfce4/panel/default.xml")
if source.is_file():
    tree = ElementTree.parse(source)
    changed = False
    panel = "./property[@name='panels']/property[@name='panel-1']"
    plugins = tree.find(panel + "/property[@name='plugin-ids']")
    pager = "./property[@name='plugins']/property[@value='pager']"
    pagers = {node.get("name") for node in tree.findall(pager)}
    if plugins is not None:
        original = list(plugins)
        plugins[:] = [item for item in original if "plugin-" + item.get("value", "") not in pagers]
        changed = len(plugins) != len(original)
    dock = tree.find("./property[@name='panels']/property[@name='panel-2']")
    if dock is not None:
        # Let XFCE anchor the dock without reserving space or creating a hover strip.
        for name, kind, value in (
            ("position", "string", "p=10;x=0;y=0"),
            ("autohide-behavior", "uint", "0"),
            ("enable-struts", "bool", "false"),
        ):
            prop = dock.find(f"property[@name='{name}']")
            if prop is None:
                prop = ElementTree.SubElement(dock, "property", name=name, type=kind)
            if prop.get("value") != value:
                prop.set("value", value)
                changed = True
    if changed:
        config.parent.mkdir(parents=True, exist_ok=True)
        temporary = config.with_suffix(".tmp")
        tree.write(temporary, encoding="utf-8", xml_declaration=True)
        temporary.replace(config)
PYTHON
# Share the desktop session bus with the worker for clock updates.
DBUS_SESSION_BUS_ADDRESS=$(dbus-daemon --session --fork --print-address=1)
export DBUS_SESSION_BUS_ADDRESS
startxfce4 >/tmp/echo-desktop.log 2>&1 &
x11vnc -display :99 -xrandr -loop200 -localhost -nopw -forever -shared -rfbport 5900 >/tmp/echo-vnc.log 2>&1 &
websockify --web=/usr/share/novnc 6080 localhost:5900 >/tmp/echo-stream.log 2>&1 &
x11vnc -display :99 -xrandr -loop200 -localhost -nopw -forever -shared -viewonly -wait 40 -defer 30 -rfbport 5901 >/tmp/echo-vnc-ro.log 2>&1 &
websockify 6081 localhost:5901 >/tmp/echo-stream-ro.log 2>&1 &

# Ask the window manager to keep only the bottom dock below application windows.
# Bound the startup wait for profiles without a dock.
/usr/bin/python3 - <<'PYTHON'
import time

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk

display = Gdk.Display.get_default()
screen = display.get_default_screen()
for _ in range(30):
    height = screen.get_root_window().get_height()
    for window in screen.get_window_stack() or ():
        if window.get_type_hint() != Gdk.WindowTypeHint.DOCK:
            continue
        if window.get_origin().y + window.get_height() == height:
            window.set_keep_above(False)
            window.set_keep_below(True)
            display.sync()
            raise SystemExit
    time.sleep(0.1)
PYTHON
