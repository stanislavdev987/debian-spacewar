#!/usr/bin/python3 -IB
# SPDX-License-Identifier: MIT
"""Сверить установочный boot.img и содержимое трёх DEB до публикации."""
import runpy
import sys
from pathlib import Path

mod = runpy.run_path(str(Path(__file__).with_name('spacewar-boot')))
root, abi, dest = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
bundle = mod['Bundle'](root, abi)
manifest = bundle.pack()
bundle.manifest.write_bytes(manifest)
bundle.verify()
dest.write_bytes(manifest)
