# AI Operating Layer website

Run `python -m http.server 8000 --bind 127.0.0.1 --directory website` from the repository root and open `http://127.0.0.1:8000/`.

`index.html` is the public homepage. The English pages, embedded assets and dashboard snapshot came from `aiol-website-preview_dark.html`. The shared public site stylesheet and script are in `assets/`. The dashboard snapshot keeps the preview's existing dashboard links working. Edit the project dashboard through its own source in `visual-harness/`.

Edit the homepage download section in `index.html` and the platform pages and screenshots under `downloads/`. Public site navigation uses `assets/css/download-menu.css`. The platform pages display release availability until verified installer or store URLs are supplied.
