#!/usr/bin/env python3
import os
from glob import glob

from dotenv import load_dotenv

if not load_dotenv():
    print(".env not found!")
    quit()

path = os.getenv("WALLPAPER_PATH")

print(glob(r"*.jpg", root_dir=path))
