"""Where the hub keeps its files.

The app serves them behind an access check, so they live under the product's
protected uploads directory, which production mounts as a volume, in the
layout uvlhub used: <root>/user_<owner>/dataset_<id>/<format>/<path>.
hubfile owns this layout; dataset, featuremodel and the format writers ask
it instead of building the path themselves.
"""

import os

from splent_framework.utils.path_utils import protected_uploads_dir


def storage_root() -> str:
    return os.path.join(protected_uploads_dir(), "hubfile")


def dataset_dir(user_id: int, dataset_id: int) -> str:
    """One folder per format inside (uvl, glencoe, dimacs, splot)."""
    return os.path.join(storage_root(), f"user_{user_id}", f"dataset_{dataset_id}")
