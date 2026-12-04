"""Platform-independent core logic of the backend.

The modules in this package do not depend on the HTTP server; they are used by
``mediaverse.server`` and can be tested on their own:

* ``library``        – media library (SQLite), folder scan, tag reading
* ``discs``          – optical drive detection (CD, DVD, Blu-ray)
* ``cd`` / ``cdreader`` – audio CD table of contents, MusicBrainz, raw sector reading
* ``ripper``         – CD ripping to WAV, MP3, M4A, OGA and FLAC
* ``streams`` / ``epg`` – internet radio, TV station lists and programme guide
* ``online`` / ``online_search`` – video portals and media libraries via yt-dlp
* ``antenna``        – DAB+ (welle-cli) and DVB-T2 (USB tuner, HDHomeRun, Tvheadend)
"""
