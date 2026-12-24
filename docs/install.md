# Installing ZorvakOS

> [!WARNING]
> There is no installer ready to use yet. The one on the releases page, `zorvakos-installer-7`, cannot open
> `.exe` programs and was never tested by installing it. In test installs of the same system, the login screen
> did not appear. Every installer after number 7 is published only when a test install has passed.
> ZorvakOS has not been tested on a real computer. Until that changes, use these steps only in a virtual
> machine or on a computer you can erase.

## Which version

| Graphics | Installer on the releases page | System image |
| --- | --- | --- |
| AMD or Intel | `zorvakos-installer-…` | `ghcr.io/h3xada/zorvakos:latest` |
| NVIDIA GTX 16, RTX 20 or newer | `zorvakos-nvidia-installer-…` (none published yet) | `ghcr.io/h3xada/zorvakos-nvidia:latest` |

## Get the installer

1. Open [Releases](https://github.com/H3xada/ZorvakOS/releases) and choose the newest installer for your
   graphics.
2. Download all of its files into one folder.
3. Open `join-iso.cmd` on Windows. It makes `ZorvakOS.iso` and checks it.

To make a new installer yourself, run the "Build installer" workflow under Actions in your own copy of the
repository.

## In a virtual machine

Give it UEFI, 8 GB of memory and a 64 GB disk, start it from `ZorvakOS.iso`, and share no folders with it.

## On a real computer, from a USB drive

Installing on the whole disk erases Windows and every file on it, so copy what you want to keep somewhere
else first.

1. Take a USB drive of 16 GB or more; everything on it is erased too. Open [Rufus](https://rufus.ie) on
   Windows, choose the drive and `ZorvakOS.iso`, press Start, and pick **DD image** when it asks.
2. Turn off Secure Boot in the computer's firmware settings. If Windows encrypts your disk, find your
   [recovery key](https://aka.ms/myrecoverykey) first, because Windows may ask for it afterwards.
3. Restart with the drive plugged in and open the computer's start menu (often F12, F9, F8 or Esc) to
   start from it.
4. Choose the disk to install on and make your account.

Installing with Secure Boot left on has not been tested. A blue screen should then appear at the first start:
choose **Enroll MOK**, **Continue**, **Yes** and type the password `universalblue`. It is the key that
Bazzite's kernel is signed with.

## From Windows, without a USB drive

A Windows program that installs ZorvakOS from the computer's own disk is being tested in virtual machines.
It is not ready to use.

## From Bazzite

The published system images have a fix for `.exe` programs that is still being tested. Install the KDE edition of Bazzite, then run one of these and restart:

```bash
sudo bootc switch ghcr.io/h3xada/zorvakos:latest          # AMD or Intel graphics
sudo bootc switch ghcr.io/h3xada/zorvakos-nvidia:latest   # NVIDIA GTX 16, RTX 20 or newer
```
