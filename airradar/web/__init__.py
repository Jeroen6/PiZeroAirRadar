"""Settings page served by the radar itself: http://airradar.local/

server.py     WebServer and the request handler (routes only)
pages.py      the settings page and Wi-Fi pages, one function per section
widgets.py    form fields, toggles and button rows used by the sections
forms.py      reading and checking what the pages post
templates.py  loads templates/*.html, style.css and app.js (string.Template)
netinfo.py    IP and MAC address, mDNS settings URL
"""
from .netinfo import local_ip, mac_address, settings_url  # noqa: F401
from .pages import render_page, render_wifi  # noqa: F401
from .server import WebServer  # noqa: F401
