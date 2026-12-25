---
name: computer-check
description: "Finds out how this computer is doing and what needs attention: space, memory, failed services, errors since the start, updates. Use it when something is slow or odd, or once a week."
license: Apache-2.0
metadata:
  author: ZorvakOS
  version: "1.0"
---

Look, and change nothing.

1. Take `overview` for disks, memory, load and services that failed.
2. For each failed service, read its last lines with `system_log`.
3. Read the errors since the start with `system_log`. Leave out those that appear on nearly every computer and mean
   nothing. Say what each remaining one means in one sentence.
4. Look with `process_list` at which programs use the most memory and processor time.
5. Look with `boot_status` whether an update waits for a restart.

Answer in at most ten lines: first whether anything needs attention, then each thing with what you would do about it.
Offer to do it, but do not do it yet.
