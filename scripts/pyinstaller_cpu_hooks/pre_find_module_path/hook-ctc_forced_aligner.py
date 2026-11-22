"""Resolve the aligner from the exact source prepared by the installer build."""

import os


def pre_find_module_path(hook_api):
    hook_api.search_dirs = [os.environ["BUZZ_CPU_PACKAGE_SOURCES"]]
