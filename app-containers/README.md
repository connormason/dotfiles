[Project Root](../README.md) > **App Containers**

# App Containers

Configuration for sandboxed macOS apps whose files live inside an app container. The sandbox ignores a symlink that
leaves the container, so these files are copied in and out by
[`scripts/dotfiles/markedit_sync.py`](../scripts/dotfiles/README.md#markedit_syncpy) instead of being linked by stow.

## Contents

| Directory   | App      | Container path                                           | Tracked files                                                                      |
| ----------- | -------- | -------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `markedit/` | MarkEdit | `~/Library/Containers/app.cyan.markedit/Data/Documents/` | `settings.json`, `pandoc.yaml`, `statistics-rules.json`, `editor.css`, `editor.js` |

`extensions.json` (install state the app rewrites) and `scripts/` (downloaded extension bundles) are not tracked, so a
fresh machine reinstalls its extensions from inside MarkEdit.

## Workflow

```bash
python3 run.py markedit-push      # repo -> container; differing container files are backed up first
python3 run.py markedit-pull      # container -> repo after editing settings in the app; review with git diff
```

The `98-markedit` bootstrap stage runs the push. Restart MarkEdit after a push so it rereads the files.
