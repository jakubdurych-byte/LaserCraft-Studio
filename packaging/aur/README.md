# Arch Linux AUR Package (`lasercraft-studio-bin`)

This folder contains the Arch Linux AUR packaging files for **LaserCraft Studio**.

## Install Locally Right Now (Without Publishing to AUR)

Once the `v2.0.1` GitHub Release finishes building:

```bash
cd packaging/aur
makepkg -si
```

This installs `lasercraft-studio` system-wide into `/opt/lasercraft-studio`, adds `/usr/bin/lasercraft-studio`, desktop icons, and `.lcproj` file associations!

## Publish to the Official AUR (`yay -S lasercraft-studio-bin`)

1. Create an account on [aur.archlinux.org](https://aur.archlinux.org) and add your SSH public key.
2. Clone the empty AUR package repo:
   ```bash
   git clone ssh://aur@aur.archlinux.org/lasercraft-studio-bin.git /tmp/aur-lasercraft
   ```
3. Copy these files, update checksums, generate `.SRCINFO`, and push:
   ```bash
   cp PKGBUILD lasercraft-studio.desktop lasercraft-studio.xml /tmp/aur-lasercraft/
   cd /tmp/aur-lasercraft
   updpkgsums                  # fills in real sha256sums from the GitHub Release
   makepkg --printsrcinfo > .SRCINFO
   git add PKGBUILD .SRCINFO lasercraft-studio.desktop lasercraft-studio.xml
   git commit -m "Initial release: lasercraft-studio-bin 2.0.1"
   git push origin master
   ```
4. Now on **any Arch Linux PC**, install with:
   ```bash
   yay -S lasercraft-studio-bin
   ```
   And every future update is installed automatically via `yay -Syu`!
