#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Static delivery contract for the signed APT -> DEB -> R3 A/B path."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def require(path, *needles):
    text = read(path)
    for needle in needles:
        assert needle in text, f"{needle!r} missing from {path}"


def main():
    # Hardware monitoring is a normal Debian package, not an image-only overlay.
    require("hw/install.sh", 'install -Dm755 spacewar-hardware "$root/usr/bin/spacewar-hardware"')
    require("ci/overlay", "bash hw/install.sh", "pkg hardware")
    require("desktop/install.sh", "spacewar-hardware-info.desktop")
    require("docs/APT-RU.md", "spacewar-hardware", "sudo apt full-upgrade",
            "signed APT", "FastbootD", "автоматически", "A/B")
    # Kernel/DTB/initramfs and the boot manager are versioned DEBs.
    require("kernel/package.sh", "pkg=linux-$kind-spacewar-$v")
    require("boot/package.sh", "spacewar-initramfs")
    require("packaging/boot/package.sh", "spacewar-boot-manager",
            "spacewar-r3-stage.timer", "90spacewar-stage-boot",
            "91spacewar-auto-enable-ab", "spacewar-auto-enable-ab.service")
    # DPkg::Post-Invoke is the only hook APT runs after dpkg: there is no
    # DPkg::Post-Invoke-Success. APT still holds its locks at that point, so the
    # hooks and postinst may only queue the service that waits for them.
    start = "systemctl start --no-block spacewar-auto-enable-ab.service"
    for hook in ("90spacewar-stage-boot", "91spacewar-auto-enable-ab"):
        require("packaging/boot/" + hook, "\nDPkg::Post-Invoke {\n", start)
    require("packaging/boot/spacewar-boot-manager.postinst", start)
    require("packaging/boot/spacewar-auto-enable-ab.service",
            "ExecStart=/usr/sbin/spacewar-boot enable-ab --wait=")
    require("packaging/boot/spacewar-r3-stage.service",
            "ConditionPathExists=/var/lib/spacewar-r3/enable-ab")
    require("packaging/boot/README.md", "подписанный APT", "FastbootD",
            "успешного входа")
    print("signed APT -> DEB -> automatic R3 A/B delivery contract: OK")


if __name__ == "__main__":
    main()
