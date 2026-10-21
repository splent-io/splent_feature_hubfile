"""Where the hub keeps its files.

They live in their dataset's folder, whose layout the dataset feature owns
(splent_feature_dataset.storage): <root>/user_<owner>/dataset_<id>/<format>/<path>,
under the product's protected uploads directory. This module hands those
helpers on, so hubfile and the features above it (featuremodel, the format
writers) keep asking here, and the dependency runs one way, hubfile on
dataset.
"""

from splent_io.splent_feature_dataset.storage import dataset_dir, storage_root

__all__ = ["dataset_dir", "storage_root"]
