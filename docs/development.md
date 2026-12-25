# Working on ZorvakOS

```bash
cd agentd
python3 -m venv .venv
.venv/bin/pip install -c ../build_files/constraints.txt -e ".[pixels,test]"
.venv/bin/pytest
```

The files app is tested with the real Dolphin when its plugin is installed (`cmake -S files -B build`, then
`cmake --build build` and `sudo cmake --install build`) and `AGENTD_TEST_FILES=1` is set.
Some tests need root, a Btrfs folder in `AGENTD_TEST_BTRFS` and a cgroup v2 folder in
`AGENTD_TEST_CGROUP`; `.github/workflows/build.yml` sets both up.
Hidden desktops are tested for real when KWin, KWrite and an account of a person are there and
`AGENTD_TEST_SCREEN` names a Python that has `agentd[screen]`.

After a change in `skills/`, run `skills/make-list.py`, which writes the list that the skill store shows.

The system itself is defined in `Containerfile`, `build_files/build.sh` and `system_files/`, which started
from the [Universal Blue image template](https://github.com/ublue-os/image-template) (Apache-2.0).
