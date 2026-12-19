"""SynthABC launcher: <gpt env python> SynthABC/run.py [sheet.abc] [--audio recording ...]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from synthabc.app import main  # noqa: E402

sys.exit(main())
