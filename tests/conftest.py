"""Tests always run against the fictional profile in profile.example/, never the real one."""
import os
from pathlib import Path

os.environ["JOB_PROFILE_DIR"] = str(Path(__file__).resolve().parent.parent / "profile.example")
os.environ.pop("COOP_BASES_DIR", None)
