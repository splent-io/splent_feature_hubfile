"""Signals for splent_feature_hubfile.

hubfile-created is sent right after a Hubfile row is inserted, as in uvlhub:
the domain features (flamapy's conversions, factlabel's metrics) subscribe
and do their processing, and the hub never imports them.

hubfile-viewed and hubfile-downloaded are sent once per new visitor (the
cookie decides), for whoever counts them (statistics).
"""

from splent_framework.signals.signal_utils import define_signal

hubfile_created = define_signal("hubfile-created", "splent_feature_hubfile")
hubfile_viewed = define_signal("hubfile-viewed", "splent_feature_hubfile")
hubfile_downloaded = define_signal("hubfile-downloaded", "splent_feature_hubfile")
