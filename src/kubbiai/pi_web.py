"""Static shared web client for managed Pi conversations."""

from importlib.resources import files

HTML = files("kubbiai").joinpath("static/pi.html").read_text()
CSS = files("kubbiai").joinpath("static/pi.css").read_text()
JS = files("kubbiai").joinpath("static/pi.js").read_text()
MARKED = files("kubbiai").joinpath("static/vendor/marked.umd.js").read_text()
MARKDOWN = files("kubbiai").joinpath("static/markdown.js").read_text()
