# Installing ZorvakOS

> [!WARNING]
> The newest installers install and start in a virtual machine. Don't use
> `zorvakos-installer-7`: it was published before installers were tested by installing them.
> ZorvakOS has not been tested on a real computer. Until that changes, use these steps only in a virtual
> machine or on a computer you can erase.

## Which version

| Graphics | Installer on the releases page | System image |
| --- | --- | --- |
| AMD or Intel | `zorvakos-installer-…` | `ghcr.io/h3xada/zorvakos:latest` |
| NVIDIA GTX 16, RTX 20 or newer | `zorvakos-nvidia-installer-…` | `ghcr.io/h3xada/zorvakos-nvidia:latest` |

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

> [!NOTE]
> The download is not published yet: one last problem, with disks that Windows encrypts, is being fixed.

[ZorvakOS-Setup.exe](https://github.com/H3xada/ZorvakOS/releases/latest/download/ZorvakOS-Setup.exe) puts the
installer on the computer's own disk and starts it. **At the end, Windows and every file on that disk are gone.**
It has replaced Windows 11 in virtual machines, but has not been tried on a real computer.

You need 64-bit Windows 10 or 11 that starts with UEFI, 4 GB of memory (8 GB is better), a disk of 50 GB or
more with about 10 GB free, and a charger. The program checks this and says what is missing.

1. Copy the files you want to keep to another drive or online.
2. If Windows encrypts your disk, find your [recovery key](https://aka.ms/myrecoverykey) and write it down.
3. Open the program. It is not signed, so Windows may warn about it: choose **More info**, then **Run anyway**.
4. If it says that Secure Boot is on, press **Restart into firmware settings**, turn Secure Boot off there (often
   under Security or Boot), save, and open the program again in Windows.
5. Choose your graphics, and a name and password for ZorvakOS. The program downloads about 7 GB, and you can
   keep using the computer meanwhile.
6. Type `ERASE` and press **Erase and install**. The computer restarts and installs by itself in about 10 to 40
   minutes.

Until you type `ERASE`, nothing is erased and you can stop at any time. After that the installer checks its files
once more; if anything is wrong, it goes back to Windows and says why. If the power goes out while it installs, turn
the computer on again and it continues.

## From Bazzite

Install the KDE edition of Bazzite, then run one of these and restart:

```bash
sudo bootc switch ghcr.io/h3xada/zorvakos:latest          # AMD or Intel graphics
sudo bootc switch ghcr.io/h3xada/zorvakos-nvidia:latest   # NVIDIA GTX 16, RTX 20 or newer
```
