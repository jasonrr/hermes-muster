"""omp (oh-my-pi): pi's extension API, so pi's extension and adapter under omp's own program name. omp's default
approval mode is already yolo, so it never asks (measured 2026-11-29, omp 19.3)."""

import shlex

from .pi import DIALOG, EXTENSION, write  # noqa: F401 - part of the adapter contract (core.adapter)

NAME = "omp"


def command(model, hook_cmd, settings, tools=None, cwd=None):
    return ["omp", *(["--model", model] if model else []), "-e", str(EXTENSION)]


def env(hook_cmd):
    return [f"MUSTER_HOOK={shlex.join(hook_cmd)}", "MUSTER_AGENT=omp"]
