---
name: back-up-folder
description: "Packs a folder into one dated file somewhere else, such as a USB drive, and keeps the newest seven. Use it every evening for the folders that matter."
license: Apache-2.0
metadata:
  author: ZorvakOS
  version: "1.0"
---

Each backup is a .tar.gz file with the date in its name. When it is made again on the same day, it replaces the one of
that day. Older ones than the newest seven are deleted, but only files that this skill made.

To get something back, open the file with the archive program and take out what you need.
