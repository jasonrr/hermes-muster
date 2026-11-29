# Muster has moved

Muster now lives in [jasonrr/forge](https://github.com/jasonrr/forge) under `engine/`, with this repository's full history. This repository is archived and takes no issues or pull requests.

- Hermes plugin: `hermes plugins install jasonrr/forge#engine --force`. The plugin is still named `muster`. Its settings, its data folder and its cron lines do not change. Do not run `hermes plugins remove muster` first: that deletes the settings.
- Standalone: `uv tool install --editable --force <forge checkout>/engine`.
- Manual: https://github.com/jasonrr/forge/tree/main/docs/muster
